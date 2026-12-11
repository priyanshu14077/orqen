"""Watchdog: nothing stays stuck. Every `watchdog_interval_s` it sweeps each tenant:

1. Time out: a submission still in the pipeline past its deadline becomes TIMED_OUT,
   with a `completed` event, so the client stops waiting. The deadline assumes every
   test ran one after another: `started_at + total_tests * time_limit + GRACE`.
   Executors skip tests of a submission that isn't RUNNING, and the grader only moves
   RUNNING ones on, so nothing overwrites the verdict.
2. Admit: WAITING submissions, oldest first, move back to QUEUED while their user and
   tenant are under the in-flight caps, and go onto the submissions stream.
3. Re-enqueue: a submission QUEUED for `requeue_after_s` with no stream entry since its
   `queued_at` was lost between a commit and its XADD; it goes onto the stream again.

One watchdog sweeps at a time (a Redis lock), so two can't admit or re-enqueue the
same submission. Each step is idempotent: a crash halfway is finished by the next
sweep.
"""

import asyncio
import contextlib
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from orqen_core import keys, streams
from orqen_core.db import DbRole, tenant_tx
from orqen_core.logging import get_logger
from orqen_core.models import Mode, SubmissionMsg, SubmissionStatus
from orqen_workers import events
from orqen_workers.orchestrator import Caps, inflight, lock_tenant

log = get_logger(__name__)

GRACE_S = 120
# Stream entries to scan for a lost submission before assuming it is there.
SCAN_LIMIT = 2000


@dataclass(frozen=True)
class Sweep:
    timed_out: int = 0
    admitted: int = 0
    requeued: int = 0


def lane(mode: str) -> streams.Stream:
    return streams.SUBMISSIONS_PRIORITY if mode == Mode.RUN else streams.SUBMISSIONS


def message(tenant_id: UUID, row: Any) -> SubmissionMsg:
    return SubmissionMsg(
        tenant_id=tenant_id,
        trace_id=row.trace_id or "",
        submission_id=row.id,
        user_id=row.user_id,
        problem_id=row.problem_id,
        mode=Mode(row.mode),
    )


class Watchdog:
    def __init__(self, engine: AsyncEngine, redis: Redis, caps: Caps, requeue_after_s: int) -> None:
        self.engine = engine
        self.redis = redis
        self.caps = caps
        self.requeue_after_s = requeue_after_s

    async def run(self, stop: asyncio.Event, interval_s: float) -> None:
        log.info("watchdog.started", interval_s=interval_s)
        while not stop.is_set():
            try:
                await self.sweep(lock_s=max(int(interval_s * 5), 10))
            except Exception:
                log.exception("watchdog.failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), interval_s)

    async def sweep(self, lock_s: int = 10) -> Sweep:
        if not await self.redis.set(keys.watchdog_lock(), "1", nx=True, ex=lock_s):
            return Sweep()
        try:
            total = Sweep()
            for tenant_id in await self._tenants():
                timed_out = await self._time_out(tenant_id)
                admitted = await self._admit(tenant_id)
                requeued = await self._requeue(tenant_id)
                total = Sweep(
                    total.timed_out + timed_out,
                    total.admitted + admitted,
                    total.requeued + requeued,
                )
            if total != Sweep():
                log.info("watchdog.swept", **total.__dict__)
            return total
        finally:
            await self.redis.delete(keys.watchdog_lock())

    async def _tenants(self) -> list[UUID]:
        """Every tenant id. The worker role sees only its own tenant, so this one read
        runs as the connection's owner; everything per tenant runs as the worker."""
        async with self.engine.connect() as c:
            rows = await c.execute(text("SELECT id FROM identity.tenants ORDER BY id"))
            return [r.id for r in rows]

    async def _time_out(self, tenant_id: UUID) -> int:
        async with tenant_tx(self.engine, tenant_id, DbRole.WORKER) as c:
            rows = (
                await c.execute(
                    text(
                        """
                        UPDATE judging.submissions s SET status = 'TIMED_OUT',
                            completed_at = now()
                        FROM authoring.problems p
                        WHERE p.id = s.problem_id
                          AND s.status IN ('EXPANDING', 'RUNNING', 'AGGREGATING')
                          AND s.started_at + make_interval(
                                secs => greatest(coalesce(s.total_tests, 1), 1)
                                         * p.time_limit_ms / 1000.0 + :grace)
                              < now()
                        RETURNING s.id, s.total_tests,
                            (SELECT count(*) FROM judging.test_results r
                             WHERE r.submission_id = s.id) AS done
                        """
                    ),
                    {"grace": GRACE_S},
                )
            ).all()
        for r in rows:
            await events.publish(
                self.redis,
                tenant_id,
                r.id,
                {
                    "type": "completed",
                    "status": SubmissionStatus.TIMED_OUT.value,
                    "score": None,
                    "passed": None,
                    "total": r.total_tests,
                    "tokens": None,
                    "detail": f"timed out with {r.done} of {r.total_tests or '?'} tests graded",
                },
                {"status": SubmissionStatus.TIMED_OUT.value},
            )
            log.warning("watchdog.timed_out", submission_id=str(r.id), graded=r.done)
        return len(rows)

    async def _admit(self, tenant_id: UUID) -> int:
        async with tenant_tx(self.engine, tenant_id, DbRole.WORKER) as c:
            waiting = (
                await c.execute(
                    text(
                        "SELECT id, user_id, problem_id, mode, trace_id"
                        " FROM judging.submissions WHERE status = 'WAITING'"
                        " ORDER BY created_at LIMIT :n"
                    ),
                    {"n": self.caps.per_tenant},
                )
            ).all()
            if not waiting:
                return 0
            await lock_tenant(c, tenant_id)
            admitted: list[Any] = []
            # Queued-but-not-started submissions will take slots too.
            queued_by: dict[UUID, int] = {}
            for row in waiting:
                mine, everyone = await inflight(c, row.user_id)
                mine += queued_by.get(row.user_id, 0)
                everyone += len(admitted)
                if everyone >= self.caps.per_tenant:
                    break
                if mine >= self.caps.per_user:
                    continue
                admitted.append(row)
                queued_by[row.user_id] = queued_by.get(row.user_id, 0) + 1
            if admitted:
                await c.execute(
                    text(
                        "UPDATE judging.submissions SET status = 'QUEUED', queued_at = now()"
                        " WHERE id = ANY(:ids) AND status = 'WAITING'"
                    ),
                    {"ids": [r.id for r in admitted]},
                )
        for row in admitted:
            await self.redis.xadd(lane(row.mode).name, message(tenant_id, row).to_fields())  # type: ignore[arg-type]
            await events.publish(
                self.redis,
                tenant_id,
                row.id,
                {"type": "status", "status": SubmissionStatus.QUEUED.value},
                {"status": SubmissionStatus.QUEUED.value},
            )
        return len(admitted)

    async def _requeue(self, tenant_id: UUID) -> int:
        async with tenant_tx(self.engine, tenant_id, DbRole.WORKER) as c:
            stale = (
                await c.execute(
                    text(
                        "SELECT id, user_id, problem_id, mode, trace_id, queued_at"
                        " FROM judging.submissions WHERE status = 'QUEUED'"
                        " AND queued_at < now() - make_interval(secs => :after)"
                        " ORDER BY queued_at LIMIT 100"
                    ),
                    {"after": self.requeue_after_s},
                )
            ).all()
        requeued = 0
        for row in stale:
            stream = lane(row.mode)
            if await self._in_stream(stream, row.id, row.queued_at):
                continue
            await self.redis.xadd(stream.name, message(tenant_id, row).to_fields())  # type: ignore[arg-type]
            log.warning("watchdog.requeued", submission_id=str(row.id), stream=stream.name)
            requeued += 1
        return requeued

    async def _in_stream(self, stream: streams.Stream, sub: UUID, since: datetime) -> bool:
        """Whether the stream holds an entry for `sub` added after `since`. Stream ids
        start with their creation time, so the scan starts there."""
        start = f"{int(since.timestamp() * 1000) - 1000}-0"
        needle = str(sub)
        entries = cast(list[Any], await self.redis.xrange(stream.name, min=start, count=SCAN_LIMIT))
        for _, fields in entries:
            data = fields.get(b"data") or fields.get("data") or b""
            if needle in (data.decode() if isinstance(data, bytes) else data):
                return True
        # A full page means more entries than we scanned: assume it is there.
        return len(entries) >= SCAN_LIMIT
