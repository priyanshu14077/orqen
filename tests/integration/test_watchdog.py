"""The watchdog's three sweeps and the orchestrator's admission check, against the
test database and Redis. Submissions are put straight into the state under test."""

import json
from collections.abc import AsyncIterator
from typing import Any, cast
from uuid import UUID

import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from orqen_core import keys, streams
from orqen_core.models import Mode, SubmissionMsg
from orqen_workers.orchestrator import Caps, Orchestrator
from orqen_workers.watchdog import Watchdog
from scripts import seed

pytestmark = pytest.mark.integration

TENANT = seed.sid("tenant", seed.TENANT)
PROBLEM = seed.sid("problem", seed.TENANT, seed.PROBLEM_SLUG)
ALICE = seed.sid("user", "alice@orqen.test")
BOB = seed.sid("user", "bob@orqen.test")
CAPS = Caps(per_user=1, per_tenant=10)


@pytest.fixture
async def made(seeded: AsyncEngine) -> AsyncIterator[list[UUID]]:
    """Submissions a test creates, deleted afterwards so plan limits never trip."""
    ids: list[UUID] = []
    yield ids
    async with seeded.begin() as c:
        await c.execute(text("DELETE FROM judging.submissions WHERE id = ANY(:ids)"), {"ids": ids})


async def make(engine: AsyncEngine, made: list[UUID], user: UUID, status: str, **cols: Any) -> UUID:
    async with engine.begin() as c:
        sub: UUID = (
            await c.execute(
                text(
                    "INSERT INTO judging.submissions (tenant_id, user_id, problem_id, kind,"
                    " mode, payload) VALUES (:t, :u, :p, 'prompt', 'run', '{}') RETURNING id"
                ),
                {"t": TENANT, "u": user, "p": PROBLEM},
            )
        ).scalar_one()
        sets = ", ".join(f"{k} = {v}" for k, v in {"status": f"'{status}'", **cols}.items())
        await c.execute(text(f"UPDATE judging.submissions SET {sets} WHERE id = :id"), {"id": sub})
    made.append(sub)
    return sub


async def status(engine: AsyncEngine, sub: UUID) -> str:
    async with engine.connect() as c:
        found = await c.execute(
            text("SELECT status FROM judging.submissions WHERE id = :id"), {"id": sub}
        )
        return str(found.scalar_one())


async def in_stream(redis: Redis, sub: UUID, stream: streams.Stream) -> int:
    entries = cast(list[Any], await redis.xrange(stream.name))
    return sum(str(sub) in v[b"data"].decode() for _, v in entries)


def dog(engine: AsyncEngine, redis: Redis) -> Watchdog:
    return Watchdog(engine, redis, CAPS, requeue_after_s=30)


async def test_an_overdue_submission_times_out_and_says_so(
    seeded: AsyncEngine, redis: Redis, made: list[UUID]
) -> None:
    late = await make(
        seeded, made, ALICE, "RUNNING", started_at="now() - interval '1 day'", total_tests=3
    )
    fresh = await make(seeded, made, BOB, "RUNNING", started_at="now()", total_tests=3)
    swept = await dog(seeded, redis).sweep()
    assert swept.timed_out == 1
    assert await status(seeded, late) == "TIMED_OUT"
    assert await status(seeded, fresh) == "RUNNING"
    last = json.loads((await redis.lrange(keys.sub_events(TENANT, late), -1, -1))[0])
    assert (last["type"], last["status"]) == ("completed", "TIMED_OUT")


async def test_a_lost_queued_submission_is_requeued_once(
    seeded: AsyncEngine, redis: Redis, made: list[UUID]
) -> None:
    lost = await make(seeded, made, ALICE, "QUEUED", queued_at="now() - interval '10 minutes'")
    recent = await make(seeded, made, BOB, "QUEUED", queued_at="now()")
    w = dog(seeded, redis)
    assert (await w.sweep()).requeued == 1
    assert await in_stream(redis, lost, streams.SUBMISSIONS_PRIORITY) == 1
    assert await in_stream(redis, recent, streams.SUBMISSIONS_PRIORITY) == 0
    # The entry it added is found on the next sweep, so it isn't added twice.
    assert (await w.sweep()).requeued == 0
    assert await in_stream(redis, lost, streams.SUBMISSIONS_PRIORITY) == 1


async def test_waiting_submissions_are_admitted_up_to_the_caps(
    seeded: AsyncEngine, redis: Redis, made: list[UUID]
) -> None:
    busy = await make(seeded, made, ALICE, "RUNNING", started_at="now()", total_tests=3)
    alice_next = await make(seeded, made, ALICE, "WAITING")
    bob_next = await make(seeded, made, BOB, "WAITING")
    w = dog(seeded, redis)
    assert (await w.sweep()).admitted == 1
    assert await status(seeded, bob_next) == "QUEUED"
    assert await status(seeded, alice_next) == "WAITING"
    assert await in_stream(redis, bob_next, streams.SUBMISSIONS_PRIORITY) == 1

    async with seeded.begin() as c:
        await c.execute(
            text("UPDATE judging.submissions SET status = 'COMPLETED' WHERE id = :id"),
            {"id": busy},
        )
    assert (await w.sweep()).admitted == 1
    assert await status(seeded, alice_next) == "QUEUED"


async def test_only_one_watchdog_sweeps_at_a_time(seeded: AsyncEngine, redis: Redis) -> None:
    await redis.set(keys.watchdog_lock(), "1")
    lost_none = await dog(seeded, redis).sweep()
    assert lost_none.timed_out == lost_none.admitted == lost_none.requeued == 0
    assert await redis.get(keys.watchdog_lock()) == b"1"  # someone else's lock stays


async def test_the_orchestrator_holds_a_submission_over_the_users_cap(
    seeded: AsyncEngine, redis: Redis, made: list[UUID]
) -> None:
    await make(seeded, made, ALICE, "RUNNING", started_at="now()", total_tests=3)
    held = await make(seeded, made, ALICE, "QUEUED")
    free = await make(seeded, made, BOB, "QUEUED")
    orch = Orchestrator(seeded, redis, CAPS)
    for sub, user in ((held, ALICE), (free, BOB)):
        msg = SubmissionMsg(
            tenant_id=TENANT,
            trace_id="t",
            submission_id=sub,
            user_id=user,
            problem_id=PROBLEM,
            mode=Mode.RUN,
        )
        await orch.handle("0-1", msg.to_fields())
    assert await status(seeded, held) == "WAITING"
    assert await status(seeded, free) == "RUNNING"
    said = [json.loads(e) for e in await redis.lrange(keys.sub_events(TENANT, held), 0, -1)]
    assert said[-1] == said[-1] | {"type": "status", "status": "WAITING"}
    assert "starts when one finishes" in said[-2]["text"]
