"""Contests: the grader keeping `competition.contest_standings` current, and the
`/v1/contests` routes reading them back as the caller's role.

Submissions are put straight into RUNNING with one test, then the real grader handles
that test's result, so aggregation and the standings rebuild run exactly as in the
pipeline. Each submission's `created_at` is set relative to the contest start, which
makes the penalty arithmetic exact. The gateway runs in-process with the token check
replaced by an `X-User` header; tests/integration/test_pipeline.py covers real tokens.
"""

import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

import httpx
import pytest
from fastapi import Request
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from orqen_core.models import GradingMsg, Verdict
from orqen_gateway.app import create_app
from orqen_gateway.auth import Principal
from orqen_gateway.deps import principal
from orqen_workers.grader import Grader
from scripts import seed
from scripts.catalog import CATALOG
from tests.conftest import RIVAL

pytestmark = pytest.mark.integration

ORQEN = seed.sid("tenant", seed.TENANT)
RIVAL_TENANT = seed.sid("tenant", RIVAL)
ALICE = seed.sid("user", "alice@orqen.test")
SPECS = {p.slug: p for p in CATALOG}
A, B = "contact-card", "ticket-triage"
EMAIL_DOMAIN = "contest.test"


def problem_id(slug: str, tenant: str = seed.TENANT) -> uuid.UUID:
    return seed.sid("problem", tenant, slug)


async def one(engine: AsyncEngine, sql: str, /, **params: Any) -> Any:
    async with engine.begin() as c:
        return (await c.execute(text(sql), params)).scalar_one()


async def make_contest(
    engine: AsyncEngine,
    starts: str,
    ends: str,
    slugs: tuple[str, ...] = (A, B),
    tenant: uuid.UUID = ORQEN,
    tenant_slug: str = seed.TENANT,
) -> uuid.UUID:
    """A published contest whose window is relative to now, e.g. '-2 hours'."""
    contest_id: uuid.UUID = await one(
        engine,
        "INSERT INTO competition.contests (tenant_id, slug, title, starts_at, ends_at,"
        " visibility, penalty_minutes) VALUES (:t, :slug, 'Test round',"
        " date_trunc('minute', now()) + CAST(:s AS interval),"
        " date_trunc('minute', now()) + CAST(:e AS interval), 'published', 20) RETURNING id",
        t=tenant,
        slug=f"test-{uuid.uuid4().hex[:8]}",
        s=starts,
        e=ends,
    )
    async with engine.begin() as c:
        for ordinal, slug in enumerate(slugs, start=1):
            await c.execute(
                text(
                    "INSERT INTO competition.contest_problems (tenant_id, contest_id,"
                    " problem_id, label, ordinal) VALUES (:t, :c, :p, :label, :o)"
                ),
                {
                    "t": tenant,
                    "c": contest_id,
                    "p": problem_id(slug, tenant_slug),
                    "label": chr(64 + ordinal),
                    "o": ordinal,
                },
            )
    return contest_id


async def make_user(engine: AsyncEngine, name: str) -> uuid.UUID:
    """A contestant on an active pro plan, so plan limits never get in the way."""
    user_id = uuid.uuid4()
    email = f"{name}-{user_id.hex[:6]}@{EMAIL_DOMAIN}"
    async with engine.begin() as c:
        await c.execute(
            text("INSERT INTO auth.users (id, email) VALUES (:u, :e)"), {"u": user_id, "e": email}
        )
        await c.execute(
            text("INSERT INTO identity.users (id, email) VALUES (:u, :e)"),
            {"u": user_id, "e": email},
        )
        await c.execute(
            text(
                "INSERT INTO identity.memberships (tenant_id, user_id, role)"
                " VALUES (:t, :u, 'contestant')"
            ),
            {"t": ORQEN, "u": user_id},
        )
        await c.execute(
            text(
                "INSERT INTO billing.subscriptions (tenant_id, user_id, plan_id, status,"
                " current_period_start, current_period_end)"
                " VALUES (:t, :u, 'pro', 'active', now() - interval '1 day',"
                " now() + interval '30 days')"
            ),
            {"t": ORQEN, "u": user_id},
        )
    return user_id


@pytest.fixture(scope="module")
async def cleanup(seeded: AsyncEngine) -> AsyncIterator[None]:
    yield
    who = f"SELECT id FROM identity.users WHERE email LIKE '%@{EMAIL_DOMAIN}'"
    tests = "SELECT id FROM competition.contests WHERE slug LIKE 'test-%'"
    async with seeded.begin() as c:
        await c.execute(text(f"DELETE FROM competition.contest_standings WHERE user_id IN ({who})"))
        for table in ("judging.submissions", "billing.subscriptions", "identity.memberships"):
            await c.execute(text(f"DELETE FROM {table} WHERE user_id IN ({who})"))
        await c.execute(text(f"DELETE FROM judging.submissions WHERE contest_id IN ({tests})"))
        await c.execute(text(f"DELETE FROM competition.contests WHERE id IN ({tests})"))
        await c.execute(text(f"DELETE FROM identity.users WHERE id IN ({who})"))
        await c.execute(text(f"DELETE FROM auth.users WHERE email LIKE '%@{EMAIL_DOMAIN}'"))


async def judge(
    engine: AsyncEngine,
    redis: Redis,
    contest_id: uuid.UUID,
    user_id: uuid.UUID,
    slug: str,
    minute: float,
    accepted: bool,
    *,
    mode: str = "submit",
    redeliver: bool = False,
) -> uuid.UUID:
    """A submit made `minute` minutes after the contest start, graded on one test."""
    spec = SPECS[slug]
    async with engine.begin() as c:
        sub: uuid.UUID = (
            await c.execute(
                text(
                    "INSERT INTO judging.submissions (tenant_id, user_id, problem_id, contest_id,"
                    " kind, mode, payload) VALUES (:t, :u, :p, :c, 'prompt', :mode, '{}')"
                    " RETURNING id"
                ),
                {"t": ORQEN, "u": user_id, "p": problem_id(slug), "c": contest_id, "mode": mode},
            )
        ).scalar_one()
        await c.execute(
            text(
                "UPDATE judging.submissions s SET status = 'RUNNING', total_tests = 1,"
                " created_at = c.starts_at + make_interval(secs => :secs)"
                " FROM competition.contests c WHERE c.id = s.contest_id AND s.id = :s"
            ),
            {"s": sub, "secs": minute * 60},
        )
    msg = GradingMsg(
        tenant_id=ORQEN,
        trace_id="contest-test",
        submission_id=sub,
        test_case_id=seed.sid("test_case", seed.TENANT, slug, "1"),
        attempt=1,
        output=spec.cases[0].expected if accepted else None,
        exec_verdict=None if accepted else Verdict.FAIL,
        latency_ms=5,
    )
    grader = Grader(engine, redis)
    await grader.handle("0-1", msg.to_fields())
    if redeliver:
        await grader.handle("0-1", msg.to_fields())
    return sub


async def standing(
    engine: AsyncEngine, contest_id: uuid.UUID, user_id: uuid.UUID, slug: str
) -> Any:
    async with engine.connect() as c:
        return (
            await c.execute(
                text(
                    "SELECT st.submits, st.rejected_before_accept, st.best_score,"
                    " st.accepted_submission_id,"
                    " CAST(extract(epoch FROM st.accepted_at - c.starts_at) / 60 AS float)"
                    " AS minute"
                    " FROM competition.contest_standings st"
                    " JOIN competition.contests c ON c.id = st.contest_id"
                    " WHERE st.contest_id = :c AND st.user_id = :u AND st.problem_id = :p"
                ),
                {"c": contest_id, "u": user_id, "p": problem_id(slug)},
            )
        ).first()


# The grader ---------------------------------------------------------------------------


async def test_rejects_before_the_first_accept_count_and_later_submits_do_not(
    seeded: AsyncEngine, cleanup: None, redis: Redis
) -> None:
    contest = await make_contest(seeded, "-3 hours", "3 hours")
    user = await make_user(seeded, "ann")
    await judge(seeded, redis, contest, user, A, 5, accepted=False)
    first = await standing(seeded, contest, user, A)
    assert (first.submits, first.rejected_before_accept, first.best_score) == (1, 1, 0)
    assert first.accepted_submission_id is None

    accept = await judge(seeded, redis, contest, user, A, 30.5, accepted=True)
    # After the accept: neither a reject nor another accept moves the accept or penalty.
    await judge(seeded, redis, contest, user, A, 40, accepted=False)
    await judge(seeded, redis, contest, user, A, 45, accepted=True)
    row = await standing(seeded, contest, user, A)
    assert (row.submits, row.rejected_before_accept, row.best_score) == (4, 1, 100)
    assert row.accepted_submission_id == accept
    assert row.minute == pytest.approx(30.5)


async def test_an_earlier_reject_that_finishes_late_still_counts(
    seeded: AsyncEngine, cleanup: None, redis: Redis
) -> None:
    """Standings follow submission time, not grading order."""
    contest = await make_contest(seeded, "-3 hours", "3 hours")
    user = await make_user(seeded, "bea")
    accept = await judge(seeded, redis, contest, user, A, 20, accepted=True)
    await judge(seeded, redis, contest, user, A, 10, accepted=False)
    earlier = await judge(seeded, redis, contest, user, A, 15, accepted=True)
    row = await standing(seeded, contest, user, A)
    assert (row.submits, row.rejected_before_accept) == (3, 1)
    assert row.accepted_submission_id == earlier != accept
    assert row.minute == 15


async def test_a_redelivered_result_counts_once(
    seeded: AsyncEngine, cleanup: None, redis: Redis
) -> None:
    contest = await make_contest(seeded, "-3 hours", "3 hours")
    user = await make_user(seeded, "cal")
    await judge(seeded, redis, contest, user, B, 3, accepted=False, redeliver=True)
    row = await standing(seeded, contest, user, B)
    assert (row.submits, row.rejected_before_accept) == (1, 1)


async def test_sample_runs_and_submits_after_the_end_leave_standings_alone(
    seeded: AsyncEngine, cleanup: None, redis: Redis
) -> None:
    contest = await make_contest(seeded, "-3 hours", "-1 hour")  # 120 minutes, ended
    user = await make_user(seeded, "dov")
    await judge(seeded, redis, contest, user, A, 10, accepted=False, mode="run")
    assert await standing(seeded, contest, user, A) is None

    await judge(seeded, redis, contest, user, A, 60, accepted=False)
    await judge(seeded, redis, contest, user, A, 121, accepted=True)  # after ends_at
    row = await standing(seeded, contest, user, A)
    assert (row.submits, row.rejected_before_accept, row.best_score) == (1, 1, 0)
    assert row.accepted_submission_id is None


# The routes ----------------------------------------------------------------------------


@pytest.fixture
async def client(seeded: AsyncEngine) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    app.state.engine = seeded
    app.state.tenant_id = ORQEN

    async def as_header(request: Request) -> Principal:
        return Principal(user_id=uuid.UUID(request.headers["X-User"]), email=None)

    app.dependency_overrides[principal] = as_header
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://gw") as c:
        yield c


def as_user(user_id: uuid.UUID) -> dict[str, str]:
    return {"X-User": str(user_id)}


async def test_standings_rank_by_solved_then_penalty_by_handle(
    seeded: AsyncEngine, cleanup: None, redis: Redis, client: httpx.AsyncClient
) -> None:
    contest = await make_contest(seeded, "-3 hours", "3 hours")
    xan, yul, zoe = [await make_user(seeded, n) for n in ("xan", "yul", "zoe")]
    # xan: A at 30 after two rejects -> 30 + 2 * 20 = 70; B rejected once, costs nothing.
    for minute, ok in ((5, False), (8, False), (30, True)):
        await judge(seeded, redis, contest, xan, A, minute, ok)
    await judge(seeded, redis, contest, xan, B, 3, False)
    # yul: A at 50 and B at 60 -> two solved, 110.  zoe: A at 20 -> 20.
    await judge(seeded, redis, contest, yul, A, 50, True)
    await judge(seeded, redis, contest, yul, B, 60, True)
    await judge(seeded, redis, contest, zoe, A, 20, True)

    resp = await client.get(f"/v1/contests/{contest}/standings", headers=as_user(zoe))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "@" not in resp.text  # handles only, never emails
    assert body["phase"] == "running"
    assert body["penalty_minutes"] == 20
    assert datetime.fromisoformat(body["server_now"]) > datetime.fromisoformat(body["starts_at"])
    assert [p["label"] for p in body["problems"]] == ["A", "B"]
    handles = await handles_of(seeded, xan, yul, zoe)
    assert [
        (r["rank"], r["handle"], r["solved"], r["penalty"], r["you"]) for r in body["rows"]
    ] == [
        (1, handles[yul], 2, 110, False),
        (2, handles[zoe], 1, 20, True),
        (3, handles[xan], 1, 70, False),
    ]
    xan_a, xan_b = body["rows"][2]["cells"]
    assert xan_a == {
        "label": "A",
        "best_score": 100.0,
        "submits": 3,
        "rejected": 2,
        "accepted": True,
        "accepted_minute": 30,
    }
    assert xan_b == {
        "label": "B",
        "best_score": 0.0,
        "submits": 1,
        "rejected": 1,
        "accepted": False,
        "accepted_minute": None,
    }


async def handles_of(engine: AsyncEngine, *users: uuid.UUID) -> dict[uuid.UUID, str]:
    async with engine.connect() as c:
        rows = await c.execute(
            text("SELECT id, handle FROM identity.users WHERE id = ANY(:ids)"), {"ids": list(users)}
        )
        return {r.id: r.handle for r in rows}


async def test_contests_list_and_detail_follow_row_level_security(
    seeded: AsyncEngine, cleanup: None, client: httpx.AsyncClient
) -> None:
    running = await make_contest(seeded, "-1 hour", "2 hours")
    upcoming = await make_contest(seeded, "1 hour", "3 hours", slugs=(A,))
    rival = await make_contest(
        seeded,
        "-1 hour",
        "2 hours",
        slugs=(seed.PROBLEM_SLUG,),
        tenant=RIVAL_TENANT,
        tenant_slug=RIVAL,
    )

    listed = (await client.get("/v1/contests", headers=as_user(ALICE))).json()
    by_id = {c["contest_id"]: c for c in listed}
    assert str(rival) not in by_id
    weekly = by_id[str(seed.sid("contest", seed.TENANT, seed.CONTEST_SLUG))]
    assert (weekly["slug"], weekly["phase"], weekly["problems"]) == (
        seed.CONTEST_SLUG,
        "running",
        len(seed.CONTEST_PROBLEMS),
    )
    assert (by_id[str(running)]["phase"], by_id[str(running)]["problems"]) == ("running", 2)
    # An upcoming contest is listed, but its problems stay hidden until it starts.
    assert (by_id[str(upcoming)]["phase"], by_id[str(upcoming)]["problems"]) == ("upcoming", 0)

    detail = (await client.get(f"/v1/contests/{running}", headers=as_user(ALICE))).json()
    assert [
        (p["label"], p["ordinal"], p["problem_id"], p["title"]) for p in detail["problems"]
    ] == [
        ("A", 1, str(problem_id(A)), SPECS[A].title),
        ("B", 2, str(problem_id(B)), SPECS[B].title),
    ]
    assert detail["penalty_minutes"] == 20
    soon = (await client.get(f"/v1/contests/{upcoming}", headers=as_user(ALICE))).json()
    assert (soon["phase"], soon["problems"]) == ("upcoming", [])

    for path in (f"/v1/contests/{rival}", f"/v1/contests/{rival}/standings"):
        assert (await client.get(path, headers=as_user(ALICE))).status_code == 404
    unknown = await client.get(f"/v1/contests/{uuid.uuid4()}", headers=as_user(ALICE))
    assert unknown.status_code == 404


async def test_the_demo_contest_leaves_the_starter_problem_in_practice(seeded: AsyncEngine) -> None:
    starter = problem_id(seed.PROBLEM_SLUG)
    listed = await one(
        seeded,
        "SELECT count(*) FROM competition.contest_problems WHERE problem_id = :p",
        p=starter,
    )
    assert listed == 0
    assert await one(seeded, "SELECT authoring.problem_is_listed(:p)", p=starter)
