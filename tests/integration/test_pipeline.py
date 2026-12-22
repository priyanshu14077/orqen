"""The whole pipeline, end to end, as separate processes talking over the network.

The `stack` fixture starts a JWKS server standing in for Supabase Auth, the proxy
with the fake provider, the gateway, and the orchestrator, executor and grader
workers, all against the test Postgres and Redis. Tests act as signed-in users with
tokens signed by a local key, so nothing here calls Supabase or a model provider.

Each test signs up its own users (`...@e2e.test`), because the trial allows one
submission. The module deletes them when it ends.
"""

import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import jwt
import pytest
import pytest_asyncio
from cryptography.hazmat.primitives.asymmetric import ec
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from orqen_core import runs, streams
from scripts import seed
from scripts.catalog import CATALOG, MODEL

from ..conftest import ROOT, TestSettings

pytestmark = pytest.mark.integration

PROBLEM = seed.sid("problem", seed.TENANT, seed.PROBLEM_SLUG)
TENANT = seed.sid("tenant", seed.TENANT)
PROMPT = "Extract vendor, date, total and currency as JSON."
KID = "e2e-key"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def wait_http(url: str, proc: subprocess.Popen[bytes], timeout_s: float = 20) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"{proc.args!r} exited with {proc.returncode}")
        try:
            if httpx.get(url, timeout=1).status_code < 500:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.1)
    raise TimeoutError(url)


@dataclass
class Stack:
    env: dict[str, str]
    logs: Path
    gateway_url: str
    issuer: str
    private_key: ec.EllipticCurvePrivateKey
    procs: dict[str, subprocess.Popen[bytes]] = field(default_factory=dict)

    def start(self, name: str, *args: str) -> subprocess.Popen[bytes]:
        log = (self.logs / f"{name}.log").open("ab")
        proc = subprocess.Popen(
            [sys.executable, *args], cwd=ROOT, env=self.env, stdout=log, stderr=log
        )
        self.procs[name] = proc
        return proc

    def worker(self, name: str) -> subprocess.Popen[bytes]:
        return self.start(name, "-m", "orqen_workers.cli", name)

    def kill(self, name: str) -> None:
        proc = self.procs.pop(name)
        proc.send_signal(signal.SIGKILL)
        proc.wait()

    def stop(self) -> None:
        for proc in self.procs.values():
            proc.terminate()
        for proc in self.procs.values():
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()

    def token(self, user_id: uuid.UUID, email: str, **claims: Any) -> str:
        body = {
            "sub": str(user_id),
            "email": email,
            "aud": "authenticated",
            "iss": self.issuer,
            "exp": int(time.time()) + 3600,
            "role": "authenticated",
        } | claims
        return jwt.encode(body, self.private_key, algorithm="ES256", headers={"kid": KID})


@pytest.fixture(scope="module")
def stack(
    seeded: AsyncEngine,
    cleanup: None,
    test_settings: TestSettings,
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[Stack]:
    root = tmp_path_factory.mktemp("stack")
    logs = root / "logs"
    logs.mkdir()

    # Supabase stand-in: a static JWKS at the path the gateway derives from the URL.
    key = ec.generate_private_key(ec.SECP256R1())
    jwk = jwt.algorithms.ECAlgorithm.to_jwk(key.public_key(), as_dict=True)
    jwks_dir = root / "auth" / "auth" / "v1" / ".well-known"
    jwks_dir.mkdir(parents=True)
    (jwks_dir / "jwks.json").write_text(
        json.dumps({"keys": [jwk | {"kid": KID, "alg": "ES256", "use": "sig"}]})
    )

    jwks_port, proxy_port, gateway_port = free_port(), free_port(), free_port()
    supabase_url = f"http://127.0.0.1:{jwks_port}"
    env = {
        **os.environ,
        "ORQEN_DATABASE_URL": test_settings.test_database_url,
        "ORQEN_REDIS_URL": test_settings.test_redis_url,
        "ORQEN_SUPABASE_URL": supabase_url,
        "ORQEN_PROXY_URL": f"http://127.0.0.1:{proxy_port}",
        "ORQEN_PROVIDER": "fake",
        # The pipeline tests cover the stages, not the sandbox; tests/sandbox/ does that.
        "ORQEN_EXECUTOR_RUNTIME": "subprocess",
        "ORQEN_CLAIM_IDLE_MS": "1500",
        "ORQEN_LOG_JSON": "true",
    }
    s = Stack(env, logs, f"http://127.0.0.1:{gateway_port}", f"{supabase_url}/auth/v1", key)

    async def reset_redis() -> None:
        redis = Redis.from_url(test_settings.test_redis_url)
        await redis.flushdb()
        await streams.ensure_groups(redis)
        await redis.aclose()

    asyncio.run(reset_redis())
    try:
        jwks = s.start(
            "jwks", "-m", "http.server", str(jwks_port), "-b", "127.0.0.1", "-d", str(root / "auth")
        )
        wait_http(f"{supabase_url}/auth/v1/.well-known/jwks.json", jwks)
        uvicorn = ("-m", "uvicorn", "--host", "127.0.0.1", "--port")
        proxy = s.start("proxy", *uvicorn, str(proxy_port), "orqen_proxy.app:app")
        gateway = s.start("gateway", *uvicorn, str(gateway_port), "orqen_gateway.app:app")
        wait_http(f"http://127.0.0.1:{proxy_port}/healthz", proxy)
        wait_http(f"{s.gateway_url}/healthz", gateway)
        for name in ("orchestrator", "executor", "grader", "watchdog"):
            s.worker(name)
        yield s
    finally:
        s.stop()
        for f in sorted(logs.iterdir()):
            print(f"--- {f.name}\n{f.read_text()[-3000:]}")


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def cleanup(seeded: AsyncEngine) -> AsyncIterator[None]:
    """Runs after `stack` stops, so no worker writes behind it."""
    yield
    who = "SELECT id FROM identity.users WHERE email LIKE '%@e2e.test'"
    async with seeded.begin() as c:
        for table in (
            "ops.llm_usage",
            "competition.practice_bests",
            "competition.contest_standings",
            "judging.submissions",
            "billing.subscriptions",
            "identity.memberships",
        ):
            await c.execute(text(f"DELETE FROM {table} WHERE user_id IN ({who})"))
        await c.execute(text(f"DELETE FROM identity.users WHERE id IN ({who})"))
        await c.execute(text("DELETE FROM auth.users WHERE email LIKE '%@e2e.test'"))
        # The rule tests save versions on seeded problems; put the seed's back.
        await c.execute(text("DELETE FROM authoring.eval_rules WHERE version > 1"))
        await c.execute(
            text(
                "UPDATE authoring.eval_rules SET status = 'active',"
                " calibration_agreement = NULL, calibrated_at = NULL WHERE version = 1"
            )
        )


@dataclass
class User:
    id: uuid.UUID
    headers: dict[str, str]


async def sign_up(stack: Stack, engine: AsyncEngine, client: httpx.AsyncClient) -> User:
    """Create the Supabase side of a user, then the Orqen side through /v1/me."""
    user_id = uuid.uuid4()
    email = f"{user_id.hex[:12]}@e2e.test"
    async with engine.begin() as c:
        await c.execute(
            text("INSERT INTO auth.users (id, email) VALUES (:id, :email)"),
            {"id": user_id, "email": email},
        )
    headers = {"Authorization": f"Bearer {stack.token(user_id, email)}"}
    resp = await client.post("/v1/me", headers=headers)
    assert resp.status_code == 200, resp.text
    return User(user_id, headers)


async def submit(
    client: httpx.AsyncClient, user: User, mode: str = "submit", prompt: str = PROMPT
) -> httpx.Response:
    return await client.post(
        "/v1/submissions",
        headers=user.headers,
        json={"problem_id": str(PROBLEM), "mode": mode, "prompt": prompt},
    )


async def finished(
    client: httpx.AsyncClient, user: User, submission_id: str, timeout_s: float = 45
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        body: dict[str, Any] = (
            await client.get(f"/v1/submissions/{submission_id}", headers=user.headers)
        ).json()
        if body["status"] in ("COMPLETED", "FAILED", "TIMED_OUT"):
            return body
        await asyncio.sleep(0.2)
    raise TimeoutError(f"submission {submission_id} still {body['status']}")


@pytest_asyncio.fixture(loop_scope="session")
async def client(stack: Stack) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(base_url=stack.gateway_url, timeout=10) as c:
        yield c


def final_tests(snapshot: dict[str, Any]) -> dict[int, dict[str, Any]]:
    """The last event for each test: a retried test has earlier SYSTEM_ERROR rows."""
    finals: dict[int, dict[str, Any]] = {}
    for event in sorted(snapshot["events"], key=lambda e: e["seq"]):
        if event["type"] == "test":
            finals[event["test"]] = event
    return finals


async def scalar(engine: AsyncEngine, sql: str, **params: Any) -> Any:
    async with engine.connect() as c:
        return (await c.execute(text(sql), params)).scalar()


# Auth ---------------------------------------------------------------------------------


async def test_requests_without_a_valid_token_are_refused(
    stack: Stack, client: httpx.AsyncClient
) -> None:
    assert (await client.post("/v1/me")).status_code == 401
    expired = stack.token(uuid.uuid4(), "x@e2e.test", exp=int(time.time()) - 60)
    resp = await client.post("/v1/me", headers={"Authorization": f"Bearer {expired}"})
    assert resp.status_code == 401
    assert "expired" in resp.json()["detail"].lower()


async def test_first_sign_in_creates_the_account_once(
    stack: Stack, seeded: AsyncEngine, client: httpx.AsyncClient
) -> None:
    user = await sign_up(stack, seeded, client)
    again = (await client.post("/v1/me", headers=user.headers)).json()
    assert again["role"] == "contestant"
    assert again["plan_id"] == "free_trial"
    assert again["subscription_status"] == "trialing"
    subs = await scalar(
        seeded, "SELECT count(*) FROM billing.subscriptions WHERE user_id = :u", u=user.id
    )
    assert subs == 1


async def test_submitting_before_sign_up_is_refused(
    stack: Stack, client: httpx.AsyncClient
) -> None:
    token = stack.token(uuid.uuid4(), "ghost@e2e.test")
    resp = await submit(client, User(uuid.uuid4(), {"Authorization": f"Bearer {token}"}))
    assert resp.status_code == 403


# The happy path ---------------------------------------------------------------------


async def test_a_submission_runs_every_hop_and_lands_on_the_leaderboard(
    stack: Stack, seeded: AsyncEngine, client: httpx.AsyncClient, test_settings: TestSettings
) -> None:
    user = await sign_up(stack, seeded, client)
    redis = Redis.from_url(test_settings.test_redis_url)
    pubsub = redis.pubsub()
    await pubsub.psubscribe(f"t:{TENANT}:sub:*")
    try:
        resp = await submit(client, user)
        assert resp.status_code == 202, resp.text
        sid = resp.json()["submission_id"]
        body = await finished(client, user, sid)

        # Everything was published by now; drain it. A None can be a skipped
        # subscribe confirmation, so stop on the completed event or the deadline.
        seen: list[dict[str, Any]] = []
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not any(e["type"] == "completed" for e in seen):
            msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.2)
            if msg and (event := json.loads(msg["data"]))["submission_id"] == sid:
                seen.append(event)
    finally:
        await pubsub.aclose()  # type: ignore[no-untyped-call]
        await redis.aclose()

    assert body["status"] == "COMPLETED"
    assert body["score"] == 100.0
    tests = final_tests(body)
    assert body["total_tests"] == len(seed.TESTS) == len(tests)
    assert {t["verdict"] for t in tests.values()} == {"PASS"}
    assert all(t["steps"] == 1 and t["tokens"] > 0 for t in tests.values())
    statuses = [e["status"] for e in body["events"] if e["type"] == "status"]
    assert statuses == ["EXPANDING", "RUNNING"]

    best = await scalar(
        seeded,
        "SELECT best_score FROM competition.practice_bests WHERE user_id = :u AND problem_id = :p",
        u=user.id,
        p=PROBLEM,
    )
    assert best == 100
    calls = await scalar(
        seeded,
        "SELECT count(*) FROM ops.llm_usage WHERE submission_id = :s AND cost_usd > 0",
        s=sid,
    )
    assert calls == len(seed.TESTS)
    assert await scalar(
        seeded,
        "SELECT cost_usd > 0 AND total_tokens > 0 FROM judging.submissions WHERE id = :s",
        s=sid,
    )

    # Events can arrive out of order across workers; `seq` is what lets a client sort them.
    seqs = [e["seq"] for e in seen]
    assert len(set(seqs)) == len(seqs)
    kinds = [e["type"] for e in seen]
    assert kinds.count("test") == len(seed.TESTS)
    assert kinds.count("completed") == 1


async def test_wrong_answers_score_only_the_gates_they_pass(
    stack: Stack, seeded: AsyncEngine, client: httpx.AsyncClient
) -> None:
    user = await sign_up(stack, seeded, client)
    resp = await submit(client, user, mode="run", prompt=f"{PROMPT} #fake:wrong")
    body = await finished(client, user, resp.json()["submission_id"])
    samples = sum(1 for _, _, is_sample in seed.TESTS if is_sample)
    tests = final_tests(body)
    assert len(tests) == samples
    assert {t["verdict"] for t in tests.values()} == {"FAIL"}
    assert {t["detail"] for t in tests.values()} == {"failed json_fields, numeric_tolerance"}
    assert body["score"] == pytest.approx(33.3)  # each test: 1 of 3 gates, stored as 0.333


async def test_provider_outages_are_retried_then_recorded(
    stack: Stack, seeded: AsyncEngine, client: httpx.AsyncClient
) -> None:
    user = await sign_up(stack, seeded, client)
    resp = await submit(client, user, mode="run", prompt=f"{PROMPT} #fake:error")
    body = await finished(client, user, resp.json()["submission_id"])
    assert {t["verdict"] for t in final_tests(body).values()} == {"SYSTEM_ERROR"}
    retries = [e for e in body["events"] if e["type"] == "test" and e["attempt"] < 3]
    assert len(retries) == 2 * len(final_tests(body))  # attempts 1 and 2, each its own row
    attempts = await scalar(
        seeded,
        "SELECT min(attempts) FROM judging.test_results WHERE submission_id = :s",
        s=body["submission_id"],
    )
    assert attempts == 3


# Plan limits over HTTP ---------------------------------------------------------------


async def test_plan_limits_come_back_as_402_and_429(
    stack: Stack, seeded: AsyncEngine, client: httpx.AsyncClient
) -> None:
    user = await sign_up(stack, seeded, client)
    for _ in range(10):
        assert (await submit(client, user, mode="run")).status_code == 202
    limited = await submit(client, user, mode="run")
    assert limited.status_code == 429
    assert "10 per hour" in limited.json()["detail"]

    assert (await submit(client, user)).status_code == 202
    assert (await submit(client, user)).status_code == 402


async def test_a_submission_must_name_a_model_and_temperature_the_problem_allows(
    stack: Stack, seeded: AsyncEngine, client: httpx.AsyncClient
) -> None:
    user = await sign_up(stack, seeded, client)

    async def post(**extra: Any) -> httpx.Response:
        body = {"problem_id": str(PROBLEM), "mode": "run", "prompt": PROMPT} | extra
        return await client.post("/v1/submissions", json=body, headers=user.headers)

    wrong_model = await post(model="gpt-4o")
    assert wrong_model.status_code == 422
    assert "not allowed" in wrong_model.json()["detail"]
    assert (await post(temperature=1.5)).status_code == 422
    assert (await post(problem_id=str(uuid.uuid4()))).status_code == 404
    async with seeded.begin() as c:
        await c.execute(
            text("UPDATE authoring.problems SET max_temperature = 0.3 WHERE id = :p"),
            {"p": PROBLEM},
        )
    try:
        capped = await post(temperature=0.5)
        assert capped.status_code == 422
        assert "capped at 0.3" in capped.json()["detail"]
        assert (await post(temperature=0.2, model=MODEL)).status_code == 202
    finally:
        async with seeded.begin() as c:
            await c.execute(
                text("UPDATE authoring.problems SET max_temperature = 1 WHERE id = :p"),
                {"p": PROBLEM},
            )


async def test_the_proxy_enforces_the_run_tokens_temperature_cap(
    stack: Stack, seeded: AsyncEngine, test_settings: TestSettings
) -> None:
    redis = Redis.from_url(test_settings.test_redis_url)
    try:
        token = await runs.mint(
            redis,
            runs.RunGrant(
                tenant_id=TENANT,
                user_id=seed.sid("user", "alice@orqen.test"),
                submission_id=uuid.uuid4(),
                test_case_id=seed.sid("test_case", seed.TENANT, seed.PROBLEM_SLUG, "1"),
                models=(MODEL,),
                budget_tokens=1000,
                max_temperature=0.2,
            ),
            ttl_s=60,
        )
    finally:
        await redis.aclose()
    body = {"model": MODEL, "max_tokens": 100, "messages": [{"role": "user", "content": "{}"}]}
    async with httpx.AsyncClient(base_url=stack.env["ORQEN_PROXY_URL"]) as proxy:
        hot = await proxy.post(
            "/v1/messages", json=body | {"temperature": 0.7}, headers={"x-api-key": token}
        )
        assert hot.status_code == 400
        assert "cap of 0.2" in hot.json()["error"]["message"]
        ok = await proxy.post(
            "/v1/messages", json=body | {"temperature": 0.1}, headers={"x-api-key": token}
        )
        assert ok.status_code == 200, ok.text


async def test_an_idempotency_key_returns_the_first_submission(
    stack: Stack, seeded: AsyncEngine, client: httpx.AsyncClient
) -> None:
    user = await sign_up(stack, seeded, client)
    body = {"problem_id": str(PROBLEM), "mode": "run", "prompt": PROMPT}
    headers = user.headers | {"Idempotency-Key": "retry-1"}
    first = await client.post("/v1/submissions", headers=headers, json=body)
    second = await client.post("/v1/submissions", headers=headers, json=body)
    assert (first.status_code, second.status_code) == (202, 200)
    assert first.json()["submission_id"] == second.json()["submission_id"]


# Crash recovery ---------------------------------------------------------------------


async def test_a_killed_executor_loses_no_work(
    stack: Stack, seeded: AsyncEngine, client: httpx.AsyncClient
) -> None:
    user = await sign_up(stack, seeded, client)
    resp = await submit(client, user, prompt=f"{PROMPT} #fake:slow=1")
    sid = resp.json()["submission_id"]

    # Wait until the executor has results in flight, then kill it without warning.
    deadline = time.monotonic() + 20
    while not await scalar(
        seeded, "SELECT count(*) FROM judging.test_results WHERE submission_id = :s", s=sid
    ):
        assert time.monotonic() < deadline, "no result arrived"
        await asyncio.sleep(0.1)
    stack.kill("executor")
    stack.worker("executor")

    body = await finished(client, user, sid, timeout_s=60)
    assert body["status"] == "COMPLETED"
    assert len(final_tests(body)) == len(seed.TESTS)
    assert body["score"] == 100.0
    reclaimed = (stack.logs / "executor.log").read_text().count("consumer.reclaimed")
    assert reclaimed > 0


# Reads and the live stream ------------------------------------------------------------


async def test_the_problem_set_shows_samples_but_never_hidden_tests(
    stack: Stack, seeded: AsyncEngine, client: httpx.AsyncClient
) -> None:
    user = await sign_up(stack, seeded, client)
    listed = (await client.get("/v1/problems", headers=user.headers)).json()
    assert sorted(p["slug"] for p in listed) == sorted(p.slug for p in CATALOG)
    problem = (await client.get(f"/v1/problems/{PROBLEM}", headers=user.headers)).json()
    samples = sum(1 for _, _, is_sample in seed.TESTS if is_sample)
    assert [s["ordinal"] for s in problem["samples"]] == list(range(1, samples + 1))
    assert problem["limits"]["models"] == [MODEL]
    assert problem["my_best"] is None


async def test_problems_filter_by_category_and_difficulty(
    stack: Stack, seeded: AsyncEngine, client: httpx.AsyncClient
) -> None:
    user = await sign_up(stack, seeded, client)

    async def slugs(**params: str) -> list[str]:
        resp = await client.get("/v1/problems", params=params, headers=user.headers)
        assert resp.status_code == 200, resp.text
        return sorted(p["slug"] for p in resp.json())

    assert await slugs(category="safety") == sorted(
        p.slug for p in CATALOG if p.category == "safety"
    )
    assert await slugs(category="safety", difficulty="hard") == ["injection-shield"]
    assert await slugs(category="code") == ["rate-window"]
    assert await slugs(category="generation") == []
    bad = await client.get("/v1/problems", params={"difficulty": "brutal"}, headers=user.headers)
    assert bad.status_code == 422


async def test_categories_count_their_problems_in_order(
    stack: Stack, seeded: AsyncEngine, client: httpx.AsyncClient
) -> None:
    user = await sign_up(stack, seeded, client)
    cats = (await client.get("/v1/categories", headers=user.headers)).json()
    assert [c["slug"] for c in cats][:3] == ["extraction", "classification", "transformation"]
    counts = {c["slug"]: c["problems"] for c in cats}
    assert counts["code"] == 1 and counts["tool-use"] == 1 and counts["generation"] == 0
    assert counts["extraction"] == 2
    assert {c["slug"]: c["grading"] for c in cats}["generation"] == "judge"


async def test_the_event_stream_replays_then_follows_until_completed(
    stack: Stack, seeded: AsyncEngine, client: httpx.AsyncClient
) -> None:
    user = await sign_up(stack, seeded, client)
    sid = (await submit(client, user, mode="run", prompt=f"{PROMPT} #fake:slow=0.3")).json()[
        "submission_id"
    ]
    seen: list[dict[str, Any]] = []
    async with client.stream(
        "GET", f"/v1/submissions/{sid}/events", headers=user.headers, timeout=30
    ) as resp:
        assert resp.headers["content-type"].startswith("text/event-stream")
        async for line in resp.aiter_lines():
            if line.startswith("data: "):
                seen.append(json.loads(line[6:]))
    seqs = [e["seq"] for e in seen]
    assert seqs == sorted(set(seqs))
    assert seen[-1]["type"] == "completed"
    assert [e["type"] for e in seen].count("test") == 3

    # Resuming after the last seq replays nothing and ends at once: the run is over.
    async with client.stream(
        "GET",
        f"/v1/submissions/{sid}/events",
        headers=user.headers | {"Last-Event-ID": str(seqs[-1])},
    ) as resp:
        assert [line async for line in resp.aiter_lines() if line.startswith("data: ")] == []


async def test_another_users_submission_is_invisible(
    stack: Stack, seeded: AsyncEngine, client: httpx.AsyncClient
) -> None:
    owner, stranger = await sign_up(stack, seeded, client), await sign_up(stack, seeded, client)
    sid = (await submit(client, owner, mode="run")).json()["submission_id"]
    assert (await client.get(f"/v1/submissions/{sid}", headers=stranger.headers)).status_code == 404
    events = await client.get(f"/v1/submissions/{sid}/events", headers=stranger.headers)
    assert events.status_code == 404


async def test_the_public_arena_shows_handles_and_never_emails(
    stack: Stack, seeded: AsyncEngine, client: httpx.AsyncClient
) -> None:
    user = await sign_up(stack, seeded, client)
    await finished(client, user, (await submit(client, user)).json()["submission_id"])

    resp = await client.get("/v1/public/arena")  # no Authorization header
    assert resp.status_code == 200, resp.text
    assert resp.headers["cache-control"] == "public, max-age=30"
    body = resp.json()
    assert sorted(p["slug"] for p in body["problems"]) == sorted(p.slug for p in CATALOG)
    assert all(p["category"] and p["difficulty"] for p in body["problems"])
    assert body["ranked_agents"] >= 1
    assert body["leaders"] and body["leaders"][0]["rank"] == 1
    assert "@" not in resp.text


# Eval-rule versions ------------------------------------------------------------------

OWNER = seed.sid("user", seed.OWNER)


def owner_headers(stack: Stack) -> dict[str, str]:
    return {"Authorization": f"Bearer {stack.token(OWNER, seed.OWNER)}"}


async def test_contestants_cannot_see_or_change_rules(
    stack: Stack, seeded: AsyncEngine, client: httpx.AsyncClient
) -> None:
    user = await sign_up(stack, seeded, client)
    assert (
        await client.get(f"/v1/problems/{PROBLEM}/rules", headers=user.headers)
    ).status_code == 403
    saved = await client.post(
        f"/v1/problems/{PROBLEM}/rules",
        json={"spec": seed.EVAL_RULE_V1},
        headers=user.headers,
    )
    assert saved.status_code == 403


async def test_a_rule_is_saved_calibrated_then_activated(
    stack: Stack, seeded: AsyncEngine, client: httpx.AsyncClient
) -> None:
    h = owner_headers(stack)
    base = f"/v1/problems/{PROBLEM}/rules"
    listed = (await client.get(base, headers=h)).json()
    assert [v["status"] for v in listed["versions"]][-1] == "active"
    active_before = next(v["version"] for v in listed["versions"] if v["status"] == "active")

    # A rule that only checks for the keys passes garbage: calibration catches it.
    lax = {
        "grading": {
            "gates": [
                {
                    "type": "json_schema",
                    "schema": {
                        "type": "object",
                        "required": ["vendor", "date", "total", "currency"],
                    },
                }
            ],
            "judge": None,
        }
    }
    saved = await client.post(base, json={"spec": lax, "note": "keys only"}, headers=h)
    assert saved.status_code == 201, saved.text
    lax_v = saved.json()["version"]
    assert saved.json()["status"] == "draft" and saved.json()["author"]
    blocked = await client.post(f"{base}/{lax_v}/activate", headers=h)
    assert blocked.status_code == 409 and "calibrate" in blocked.json()["detail"]
    cal = (await client.post(f"{base}/{lax_v}/calibrate", headers=h)).json()
    assert not cal["passed"] and cal["confusion"]["pf"] > 0
    assert any(m["answer"] == "all-wrong" for m in cal["misses"])
    assert (await client.post(f"{base}/{lax_v}/activate", headers=h)).status_code == 409

    # The seed rule, saved again, calibrates cleanly and replaces the active version.
    strict = await client.post(
        base, json={"spec": seed.EVAL_RULE_V1, "note": "same gates"}, headers=h
    )
    v = strict.json()["version"]
    cal = (await client.post(f"{base}/{v}/calibrate", headers=h)).json()
    assert cal["passed"] and cal["agreement"] == 1.0 and cal["misses"] == []
    page = await client.post(f"{base}/{v}/activate", headers=h)
    assert page.status_code == 200, page.text
    statuses = {x["version"]: x["status"] for x in page.json()["versions"]}
    assert statuses[v] == "active" and statuses[active_before] == "retired"

    # New submissions are judged under the new version.
    user = await sign_up(stack, seeded, client)
    sid = (await submit(client, user, mode="run")).json()["submission_id"]
    async with seeded.connect() as c:
        pinned = (
            await c.execute(
                text(
                    "SELECT r.version FROM judging.submissions s"
                    " JOIN authoring.eval_rules r ON r.id = s.eval_rule_id WHERE s.id = :s"
                ),
                {"s": sid},
            )
        ).scalar_one()
    assert pinned == v


async def test_a_rule_the_grader_cannot_run_is_refused(
    stack: Stack, seeded: AsyncEngine, client: httpx.AsyncClient
) -> None:
    h = owner_headers(stack)
    base = f"/v1/problems/{PROBLEM}/rules"
    judge = {"grading": {"gates": [{"type": "json_schema", "schema": {}}], "judge": {"model": "x"}}}
    assert (await client.post(base, json={"spec": judge}, headers=h)).status_code == 422
    regex = {"grading": {"gates": [{"type": "regex", "pattern": "x"}]}}
    assert (await client.post(base, json={"spec": regex}, headers=h)).status_code == 422
    no_fields = {"grading": {"gates": [{"type": "json_fields"}]}}
    assert (await client.post(base, json={"spec": no_fields}, headers=h)).status_code == 422


# Contests ------------------------------------------------------------------------------


async def test_a_contest_submit_lands_on_the_contest_standings(
    stack: Stack, seeded: AsyncEngine, client: httpx.AsyncClient
) -> None:
    user = await sign_up(stack, seeded, client)
    contest = str(seed.sid("contest", seed.TENANT, seed.CONTEST_SLUG))
    detail = (await client.get(f"/v1/contests/{contest}", headers=user.headers)).json()
    problem = detail["problems"][0]
    assert (problem["label"], detail["phase"]) == ("A", "running")

    body = {"problem_id": problem["problem_id"], "mode": "submit", "prompt": PROMPT}
    # While the contest runs, its problems take contest submits only.
    practice = await client.post("/v1/submissions", headers=user.headers, json=body)
    assert practice.status_code == 404
    resp = await client.post(
        "/v1/submissions", headers=user.headers, json=body | {"contest_id": contest}
    )
    assert resp.status_code == 202, resp.text
    done = await finished(client, user, resp.json()["submission_id"])
    assert (done["status"], done["score"]) == ("COMPLETED", 100.0)

    board = (await client.get(f"/v1/contests/{contest}/standings", headers=user.headers)).json()
    [mine] = [r for r in board["rows"] if r["you"]]
    assert mine["solved"] == 1
    assert mine["cells"][0]["accepted"] is True
    assert mine["cells"][0]["submits"] == 1
    assert mine["penalty"] == mine["cells"][0]["accepted_minute"] >= 0
    assert "@" not in json.dumps(board)


# Tools, agent code and test steps ------------------------------------------------------


async def test_a_code_submission_runs_tools_and_stores_sample_steps_only(
    stack: Stack, seeded: AsyncEngine, client: httpx.AsyncClient
) -> None:
    user = await sign_up(stack, seeded, client)
    sku_quoter = str(seed.sid("problem", seed.TENANT, "sku-quoter"))
    prob = (await client.get(f"/v1/problems/{sku_quoter}", headers=user.headers)).json()
    assert [t["name"] for t in prob["tools"]] == ["lookup", "calculator"]
    assert "18.5" not in json.dumps(prob["tools"])

    agent_code = """
def solve(task, llm, tools):
    print("quoting", task["sku"])
    item = tools.lookup(task["sku"])["value"]
    sub = tools.calculator(
        f"{item['unit_price']} * {task['qty']} * (1 - {task['discount_pct']} / 100)"
    )["result"]
    sub_r = round(sub, 2)
    tax = round(tools.calculator(f"{sub_r} * {item['tax_rate']}")["result"], 2)
    total = round(sub_r + tax, 2)
    return {"sku": task["sku"], "subtotal": sub_r, "tax": tax, "total": total}
"""
    resp = await client.post(
        "/v1/submissions",
        headers=user.headers,
        json={"problem_id": sku_quoter, "mode": "submit", "kind": "code", "code": agent_code},
    )
    assert resp.status_code == 202, resp.text
    sid = resp.json()["submission_id"]
    done = await finished(client, user, sid)
    assert (done["status"], done["score"], done["kind"]) == ("COMPLETED", 100.0, "code")

    steps_resp = await client.get(f"/v1/submissions/{sid}/steps", headers=user.headers)
    assert steps_resp.status_code == 200, steps_resp.text
    steps = steps_resp.json()
    # sku-quoter has 2 sample tests (ordinals 1, 2) and 2 hidden tests (ordinals 3, 4).
    assert {s["test"] for s in steps} == {1, 2}
    assert any(s["kind"] == "tool_call" and s["tool_name"] == "lookup" and s["ok"] for s in steps)
    assert any(
        s["kind"] == "tool_call" and s["tool_name"] == "calculator" and s["ok"] for s in steps
    )
    assert any(s["kind"] == "program" and "quoting" in s["detail"].get("stdout", "") for s in steps)

    async with seeded.connect() as c:
        total_steps = (
            await c.execute(
                text(
                    "SELECT count(DISTINCT test_case_id) FROM judging.test_steps"
                    " WHERE submission_id = :s"
                ),
                {"s": sid},
            )
        ).scalar_one()
    assert total_steps == 4


async def test_a_code_submission_validates_syntax_kinds_and_runtime_errors(
    stack: Stack, seeded: AsyncEngine, client: httpx.AsyncClient
) -> None:
    user = await sign_up(stack, seeded, client)
    rate_window = str(seed.sid("problem", seed.TENANT, "rate-window"))

    bad_kind = await client.post(
        "/v1/submissions",
        headers=user.headers,
        json={"problem_id": rate_window, "mode": "run", "kind": "prompt", "prompt": "hi"},
    )
    assert bad_kind.status_code == 422

    bad_syntax = await client.post(
        "/v1/submissions",
        headers=user.headers,
        json={"problem_id": rate_window, "mode": "run", "kind": "code", "code": "def solve(:"},
    )
    assert bad_syntax.status_code == 422

    crash = await client.post(
        "/v1/submissions",
        headers=user.headers,
        json={
            "problem_id": rate_window,
            "mode": "run",
            "kind": "code",
            "code": "def solve(task, llm, tools):\n    raise ValueError('bad math')\n",
        },
    )
    assert crash.status_code == 202, crash.text
    sid = crash.json()["submission_id"]
    done = await finished(client, user, sid)
    assert (done["status"], done["score"]) == ("COMPLETED", 0.0)
    assert all(e["verdict"] == "ERROR" for e in done["events"] if e.get("type") == "test")
    steps = (await client.get(f"/v1/submissions/{sid}/steps", headers=user.headers)).json()
    assert any(
        s["kind"] == "program" and not s["ok"] and "bad math" in s["detail"].get("error", "")
        for s in steps
    )

    # Even after Redis events expire, GET /v1/submissions/{id} rebuilds tests + completed.
    from orqen_core import keys

    redis = Redis.from_url(stack.env["ORQEN_REDIS_URL"])
    try:
        await redis.delete(keys.sub_events(TENANT, uuid.UUID(sid)))
    finally:
        await redis.aclose()
    rebuilt = (await client.get(f"/v1/submissions/{sid}", headers=user.headers)).json()
    assert rebuilt["events"][-1]["type"] == "completed"
    assert rebuilt["events"][-1]["score"] == 0.0


# M2: Anthropic backend, provider rate limit and billing credit spend -------------------


async def test_proxy_deducts_usage_periods_and_refuses_with_402_when_exhausted(
    stack: Stack, seeded: AsyncEngine, client: httpx.AsyncClient
) -> None:
    user = await sign_up(stack, seeded, client)
    sid = (await submit(client, user, mode="run")).json()["submission_id"]
    done = await finished(client, user, sid)
    assert done["status"] == "COMPLETED"

    async with seeded.connect() as c:
        row = (
            await c.execute(
                text(
                    "SELECT spent_usd, tokens, credit_usd FROM billing.usage_periods"
                    " WHERE user_id = :u"
                ),
                {"u": user.id},
            )
        ).one()
        usage_total = (
            await c.execute(
                text(
                    "SELECT coalesce(sum(cost_usd), 0),"
                    " coalesce(sum(input_tokens + output_tokens), 0)"
                    " FROM ops.llm_usage WHERE user_id = :u"
                ),
                {"u": user.id},
            )
        ).one()
    assert float(row.spent_usd) > 0
    assert float(row.spent_usd) == pytest.approx(float(usage_total[0]))
    assert int(row.tokens) == int(usage_total[1])

    # Exhaust the user's period credit; the next sample run must hit 402 -> BUDGET.
    async with seeded.begin() as c:
        await c.execute(
            text("UPDATE billing.usage_periods SET spent_usd = credit_usd WHERE user_id = :u"),
            {"u": user.id},
        )
    sid2 = (await submit(client, user, mode="run")).json()["submission_id"]
    done2 = await finished(client, user, sid2)
    assert (done2["status"], done2["score"]) == ("COMPLETED", 0.0)
    assert all(e["verdict"] == "BUDGET" for e in done2["events"] if e.get("type") == "test")


async def test_provider_rate_limiter_enforces_rpm_against_redis(
    test_settings: TestSettings,
) -> None:
    from orqen_proxy.ratelimit import ProviderRateLimiter

    redis = Redis.from_url(test_settings.test_redis_url)
    try:
        provider_name = f"test-rl-{uuid.uuid4().hex[:8]}"
        limiter = ProviderRateLimiter(redis, provider_name, rpm=2)
        assert await limiter.allow() is True
        assert await limiter.allow() is True
        assert await limiter.allow() is False
    finally:
        await redis.aclose()


async def test_anthropic_proxy_end_to_end_with_stub_upstream(
    stack: Stack,
    seeded: AsyncEngine,
    client: httpx.AsyncClient,
    test_settings: TestSettings,
    tmp_path: Path,
) -> None:
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    user = await sign_up(stack, seeded, client)
    received: list[tuple[dict[str, str], dict[str, Any]]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length))
            received.append(({k.lower(): v for k, v in self.headers.items()}, body))
            payload = json.dumps(
                {
                    "id": "msg_stub_1",
                    "type": "message",
                    "role": "assistant",
                    "model": body["model"],
                    "content": [{"type": "text", "text": '{"ok": true}'}],
                    "stop_reason": "end_turn",
                    "usage": {"input_tokens": 1000, "output_tokens": 500},
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    stub_port = server.server_address[1]
    proxy_port = free_port()
    log_file = (tmp_path / "anthropic-proxy.log").open("ab")
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "uvicorn",
        "--host",
        "127.0.0.1",
        "--port",
        str(proxy_port),
        "orqen_proxy.app:app",
        cwd=ROOT,
        env={
            **stack.env,
            "ORQEN_PROVIDER": "anthropic",
            "ORQEN_ANTHROPIC_API_KEY": "sk-ant-stub-key",
            "ORQEN_ANTHROPIC_BASE_URL": f"http://127.0.0.1:{stub_port}",
            "ORQEN_PROVIDER_RPM": "10",
        },
        stdout=log_file,
        stderr=log_file,
    )
    redis = Redis.from_url(test_settings.test_redis_url)
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{proxy_port}") as proxy:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if proc.returncode is not None:
                    raise RuntimeError(f"proxy exited with {proc.returncode}")
                try:
                    if (await proxy.get("/healthz", timeout=1)).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.1)
            else:
                raise TimeoutError("anthropic proxy healthz")
            sub_id = uuid.uuid4()
            tc_id = seed.sid("test_case", seed.TENANT, seed.PROBLEM_SLUG, "1")
            token = await runs.mint(
                redis,
                runs.RunGrant(
                    tenant_id=TENANT,
                    user_id=user.id,
                    submission_id=sub_id,
                    test_case_id=tc_id,
                    models=("claude-sonnet-4-5",),
                    budget_tokens=4000,
                    max_output_tokens=300,
                ),
                ttl_s=60,
            )
            resp = await proxy.post(
                "/v1/messages",
                headers={"x-api-key": token},
                json={
                    "model": "claude-sonnet-4-5",
                    "max_tokens": 999,
                    "messages": [{"role": "user", "content": "hello"}],
                },
            )
        assert resp.status_code == 200, resp.text
        assert resp.json()["content"][0]["text"] == '{"ok": true}'
        assert len(received) == 1
        hdrs, sent_body = received[0]
        assert hdrs["x-api-key"] == "sk-ant-stub-key"
        assert sent_body["max_tokens"] == 300

        async with seeded.connect() as c:
            cost = (
                await c.execute(
                    text("SELECT cost_usd FROM ops.llm_usage WHERE submission_id = :s"),
                    {"s": sub_id},
                )
            ).scalar_one()
            period = (
                await c.execute(
                    text("SELECT spent_usd, tokens FROM billing.usage_periods WHERE user_id = :u"),
                    {"u": user.id},
                )
            ).one()
        # claude-sonnet-4-5: 1000 * $3/MTok + 500 * $15/MTok = $0.003 + $0.0075 = $0.0105
        assert float(cost) == pytest.approx(0.0105)
        assert float(period.spent_usd) == pytest.approx(0.0105)
        assert int(period.tokens) == 1500
    finally:
        proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), timeout=5)
        except TimeoutError:
            proc.kill()
        server.shutdown()
        server.server_close()
        await redis.aclose()
        log_file.close()
