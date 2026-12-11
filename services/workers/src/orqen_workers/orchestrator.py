"""Orchestrator: turns one submission into one job per test case.

A `run` submission gets the sample tests, a `submit` gets all of them. The status moves
QUEUED → EXPANDING → RUNNING (with `total_tests`), each step published as an event,
and the test jobs are added after RUNNING commits, because executors skip tests of a
submission that isn't RUNNING. A redelivered submission that is still RUNNING adds its jobs again;
executors skip tests that already have a result, and the grader drops duplicates.

Admission: a QUEUED submission whose user or tenant already has the most submissions
in flight (`inflight_per_user`, `inflight_per_tenant`) moves to WAITING instead, and
the watchdog queues it again once a slot frees. The check holds a per-tenant advisory
lock, so two orchestrators can't both admit past the cap.
"""

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from orqen_core import keys, streams
from orqen_core.db import DbRole, tenant_tx
from orqen_core.logging import get_logger
from orqen_core.models import SubmissionMsg, SubmissionStatus, TestCaseMsg
from orqen_workers import events
from orqen_workers.consumer import Fields, Poison

log = get_logger(__name__)

LIVE = (SubmissionStatus.QUEUED, SubmissionStatus.EXPANDING, SubmissionStatus.RUNNING)


# Admitted to the pipeline: what the in-flight caps count.
INFLIGHT = ("EXPANDING", "RUNNING", "AGGREGATING")


@dataclass(frozen=True)
class Caps:
    per_user: int
    per_tenant: int


async def lock_tenant(c: AsyncConnection, tenant_id: UUID) -> None:
    """Serialize admission decisions within one tenant until the transaction ends."""
    await c.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:t, 7))"), {"t": str(tenant_id)}
    )


async def inflight(c: AsyncConnection, user_id: UUID) -> tuple[int, int]:
    """(the user's, the tenant's) admitted submissions. RLS scopes it to the tenant."""
    row = (
        await c.execute(
            text(
                "SELECT count(*) FILTER (WHERE user_id = :u) AS mine, count(*) AS all"
                " FROM judging.submissions WHERE status = ANY(:live)"
            ),
            {"u": user_id, "live": list(INFLIGHT)},
        )
    ).one()
    return int(row.mine), int(row.all)


class Orchestrator:
    def __init__(self, engine: AsyncEngine, redis: Redis, caps: Caps) -> None:
        self.engine = engine
        self.redis = redis
        self.caps = caps

    async def handle(self, msg_id: str, fields: Fields) -> None:
        msg = SubmissionMsg.from_fields(fields)
        sub = msg.submission_id
        async with tenant_tx(self.engine, msg.tenant_id, DbRole.WORKER) as c:
            row = (
                await c.execute(
                    text(
                        """
                        SELECT s.status, s.mode, s.problem_id, s.user_id,
                               p.time_limit_ms, p.mem_limit_mb,
                               p.token_budget_per_test, p.max_steps
                        FROM judging.submissions s
                        JOIN authoring.problems p ON p.id = s.problem_id
                        WHERE s.id = :id FOR UPDATE OF s
                        """
                    ),
                    {"id": sub},
                )
            ).first()
            if row is None:
                raise Poison(f"submission {sub} not found")
            if row.status not in LIVE:
                return
            held_by = None
            if row.status == SubmissionStatus.QUEUED:
                held_by = await self._admit(c, msg.tenant_id, sub, row.user_id)
            tests = [] if held_by else await self._tests(c, row)
            if row.status == SubmissionStatus.QUEUED and not held_by:
                await c.execute(
                    text(
                        "UPDATE judging.submissions SET status = 'EXPANDING',"
                        " started_at = now() WHERE id = :id"
                    ),
                    {"id": sub},
                )
        if held_by:
            await self._say(msg, {"type": "meta", "text": f"wait    {held_by}"})
            await self._say(msg, {"type": "status", "status": "WAITING"}, {"status": "WAITING"})
            log.info("orchestrator.waiting", submission_id=str(sub), trace_id=msg.trace_id)
            return
        if row.status == SubmissionStatus.QUEUED:
            await self._say(msg, {"type": "status", "status": "EXPANDING"}, {"status": "EXPANDING"})

        samples = sum(1 for t in tests if t.is_sample)
        status = SubmissionStatus.RUNNING if tests else SubmissionStatus.FAILED
        async with tenant_tx(self.engine, msg.tenant_id, DbRole.WORKER) as c:
            await c.execute(
                text(
                    "UPDATE judging.submissions SET status = :st, total_tests = :n,"
                    " completed_at = CASE WHEN :failed THEN now() END"
                    " WHERE id = :id AND status IN ('EXPANDING', 'RUNNING')"
                ),
                {"st": status.value, "n": len(tests), "failed": not tests, "id": sub},
            )
        await self._say(
            msg,
            {
                "type": "meta",
                "text": f"expand  {len(tests)} tests ({samples} sample,"
                f" {len(tests) - samples} hidden)",
            },
        )
        await self._say(
            msg,
            {
                "type": "meta",
                "text": f"expand  limits {row.time_limit_ms / 1000:g} s · {row.mem_limit_mb} MB"
                f" · {row.token_budget_per_test:,} tok · {row.max_steps} steps",
            },
        )
        for test in tests:
            job = TestCaseMsg(
                tenant_id=msg.tenant_id,
                trace_id=msg.trace_id,
                submission_id=sub,
                test_case_id=test.id,
            )
            await self.redis.xadd(streams.TESTCASES.name, job.to_fields())  # type: ignore[arg-type]
        await self.redis.set(
            keys.sub_remaining(msg.tenant_id, sub), len(tests), ex=keys.TTL_SUBMISSION_STATE_S
        )
        await self._say(
            msg,
            {"type": "status", "status": status.value, "total": len(tests)},
            {"status": status.value, "done": 0, "total": len(tests)},
        )
        log.info(
            "orchestrator.expanded", submission_id=str(sub), tests=len(tests), trace_id=msg.trace_id
        )

    async def _admit(
        self, c: AsyncConnection, tenant_id: UUID, sub: UUID, user_id: UUID
    ) -> str | None:
        """None when the submission may start; otherwise hold it as WAITING and say why."""
        await lock_tenant(c, tenant_id)
        mine, everyone = await inflight(c, user_id)
        if mine >= self.caps.per_user:
            why = f"you have {mine} submissions running; this one starts when one finishes"
        elif everyone >= self.caps.per_tenant:
            why = f"{everyone} submissions are running; this one starts when a slot frees"
        else:
            return None
        await c.execute(
            text("UPDATE judging.submissions SET status = 'WAITING' WHERE id = :id"), {"id": sub}
        )
        return why

    @staticmethod
    async def _tests(c: AsyncConnection, row: Any) -> list[Any]:
        found = await c.execute(
            text(
                "SELECT id, is_sample FROM authoring.test_cases WHERE problem_id = :p"
                " AND (is_sample OR :all) ORDER BY ordinal"
            ),
            {"p": row.problem_id, "all": row.mode == "submit"},
        )
        return list(found.all())

    async def _say(
        self,
        msg: SubmissionMsg,
        event: dict[str, Any],
        snapshot: dict[str, str | int | float] | None = None,
    ) -> None:
        await events.publish(self.redis, msg.tenant_id, msg.submission_id, event, snapshot)
