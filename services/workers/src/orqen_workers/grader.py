"""Grader: scores one test output and, after the last one, the whole submission.

Two transactions per message, in this order:

1. Grade and `INSERT ... ON CONFLICT DO NOTHING`, then commit. A redelivered message
   inserts nothing.
2. Count the results and, if the count equals `total_tests`, move the submission from
   RUNNING to AGGREGATING. Only the grader whose UPDATE returns a row aggregates: it
   computes the weighted score (0 to 100), sets COMPLETED and updates the practice
   leaderboard or the contest standings in the same transaction.

The count runs after step 1 commits, so whichever grader commits the last result
sees every row. A crash between the steps is repaired by redelivery, because step 2
runs on every delivery, duplicates included.
"""

import json
from typing import Any
from uuid import UUID

from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from orqen_core import keys
from orqen_core.db import DbRole, tenant_tx
from orqen_core.grading import Grade, UnsupportedRule, grade
from orqen_core.logging import get_logger
from orqen_core.models import GradingMsg, SubmissionStatus, Verdict
from orqen_workers import events
from orqen_workers.consumer import Fields, Poison
from orqen_workers.executor import MAX_ATTEMPTS

log = get_logger(__name__)


STEP_KINDS = frozenset({"model_call", "tool_call", "program"})
# Keep detail well below Postgres's 16,384-byte `octet_length(detail::text)` check
# (jsonb::text adds spaces after colons/commas and sorts keys).
MAX_STEP_DETAIL_BYTES = 12_288


def _utf8_prefix(s: str, max_bytes: int) -> str:
    encoded = s.encode("utf-8")
    if len(encoded) <= max_bytes:
        return s
    return encoded[:max_bytes].decode("utf-8", errors="ignore") + "…"


def cap_detail(detail: Any, limit_bytes: int = MAX_STEP_DETAIL_BYTES) -> str:
    """Serialize `detail` as JSON, shrinking or truncating so `detail::text <= 16 KB`."""
    obj: dict[str, Any] = detail if isinstance(detail, dict) else {"value": detail}
    raw = json.dumps(obj, ensure_ascii=False)
    if len(raw.encode("utf-8")) <= limit_bytes:
        return raw

    shrunk = {
        k: (_utf8_prefix(v, 512) if isinstance(v, str) and len(v.encode("utf-8")) > 512 else v)
        for k, v in obj.items()
    }
    raw_shrunk = json.dumps(shrunk, ensure_ascii=False)
    if len(raw_shrunk.encode("utf-8")) <= limit_bytes:
        return raw_shrunk

    preview = _utf8_prefix(raw, max(limit_bytes - 256, 256))
    fallback = json.dumps({"truncated": True, "preview": preview}, ensure_ascii=False)
    while len(fallback.encode("utf-8")) > limit_bytes and preview:
        preview = preview[: len(preview) // 2]
        fallback = json.dumps({"truncated": True, "preview": preview}, ensure_ascii=False)
    return fallback


async def _insert_steps(c: AsyncConnection, msg: GradingMsg) -> None:
    if not msg.trace:
        return
    rows: list[dict[str, Any]] = []
    for i, step in enumerate(msg.trace, start=1):
        kind = step.get("kind")
        if kind not in STEP_KINDS:
            continue
        raw_name = step.get("tool_name")
        if kind == "tool_call":
            tool_name = str(raw_name).strip()[:64] if raw_name else "unknown"
            if not tool_name:
                tool_name = "unknown"
        else:
            tool_name = None
        rows.append(
            {
                "s": msg.submission_id,
                "tc": msg.test_case_id,
                "t": msg.tenant_id,
                "attempt": msg.attempt,
                "seq": i,
                "kind": kind,
                "tool_name": tool_name,
                "ok": bool(step.get("ok", False)),
                "self_reported": bool(step.get("self_reported", False)),
                "latency_ms": max(int(step.get("latency_ms", 0) or 0), 0),
                "detail": cap_detail(step.get("detail") or {}),
            }
        )
    if not rows:
        return
    await c.execute(
        text(
            """
            INSERT INTO judging.test_steps (submission_id, test_case_id, tenant_id,
                attempt, seq, kind, tool_name, ok, self_reported, latency_ms, detail)
            VALUES (:s, :tc, :t, :attempt, :seq, :kind, :tool_name, :ok,
                :self_reported, :latency_ms, CAST(:detail AS jsonb))
            ON CONFLICT (submission_id, test_case_id, attempt, seq) DO NOTHING
            """
        ),
        rows,
    )


def detail(result: Grade, error: str | None) -> str:
    """A one-line, judge-authored note for the log. Never quotes the output, because
    hidden-test outputs are secret."""
    if error:
        return error[:200]
    failed = [name.split(":", 1)[1] for name, ok in result.criteria.items() if not ok]
    return f"failed {', '.join(failed)}" if failed else ""


def score_output(spec: dict[str, Any], msg: GradingMsg, expected: Any) -> tuple[Grade, str | None]:
    if msg.exec_verdict is not None:
        return Grade(msg.exec_verdict, 0.0, {}), msg.error
    try:
        return grade(spec, msg.output, expected), None
    except UnsupportedRule as exc:
        return Grade(Verdict.SYSTEM_ERROR, 0.0, {}), f"unsupported eval rule: {exc}"


class Grader:
    def __init__(self, engine: AsyncEngine, redis: Redis) -> None:
        self.engine = engine
        self.redis = redis

    async def handle(self, msg_id: str, fields: Fields) -> None:
        msg = GradingMsg.from_fields(fields)
        async with tenant_tx(self.engine, msg.tenant_id, DbRole.WORKER) as c:
            row = (
                await c.execute(
                    text(
                        """
                        SELECT r.spec, tc.expected, tc.ordinal, tc.is_sample
                        FROM judging.submissions s
                        JOIN authoring.eval_rules r ON r.id = s.eval_rule_id
                        JOIN authoring.test_cases tc
                          ON tc.id = :tc AND tc.problem_id = s.problem_id
                        WHERE s.id = :s
                        """
                    ),
                    {"s": msg.submission_id, "tc": msg.test_case_id},
                )
            ).first()
            if row is None:
                raise Poison(f"test {msg.test_case_id} of {msg.submission_id} not found")
            result, error = score_output(row.spec, msg, row.expected)
            inserted = (
                await c.execute(
                    text(
                        """
                        INSERT INTO judging.test_results (submission_id, test_case_id,
                            tenant_id, verdict, score, output, criterion_scores, error_msg,
                            latency_ms, queue_wait_ms, tokens, steps, attempts)
                        VALUES (:s, :tc, :t, :verdict, :score, CAST(:output AS jsonb),
                            CAST(:criteria AS jsonb), :error, :latency, :wait, :tokens,
                            :steps, :attempt)
                        ON CONFLICT (submission_id, test_case_id) DO NOTHING
                        RETURNING verdict
                        """
                    ),
                    {
                        "s": msg.submission_id,
                        "tc": msg.test_case_id,
                        "t": msg.tenant_id,
                        "verdict": result.verdict.value,
                        "score": result.score,
                        "output": json.dumps(msg.output),
                        "criteria": json.dumps(result.criteria),
                        "error": error,
                        "latency": msg.latency_ms,
                        "wait": msg.queue_wait_ms,
                        "tokens": msg.tokens,
                        "steps": msg.steps,
                        "attempt": msg.attempt,
                    },
                )
            ).first()
            await _insert_steps(c, msg)

        if inserted:
            remaining = await self.redis.decr(keys.sub_remaining(msg.tenant_id, msg.submission_id))
            await events.publish(
                self.redis,
                msg.tenant_id,
                msg.submission_id,
                {
                    "type": "test",
                    "test": row.ordinal,
                    "test_case_id": str(msg.test_case_id),
                    "kind": "sample" if row.is_sample else "hidden",
                    "attempt": msg.attempt,
                    "max_attempts": MAX_ATTEMPTS,
                    "verdict": result.verdict.value,
                    "score": result.score,
                    "tokens": msg.tokens,
                    "steps": msg.steps,
                    "latency_ms": msg.latency_ms,
                    "detail": detail(result, error),
                },
                {"remaining": max(int(remaining), 0)},
            )

        async with tenant_tx(self.engine, msg.tenant_id, DbRole.WORKER) as c:
            final = await self._aggregate(c, msg)
        if final is not None:
            await events.publish(
                self.redis,
                msg.tenant_id,
                msg.submission_id,
                {"type": "completed", "status": SubmissionStatus.COMPLETED.value, **final},
                {"status": SubmissionStatus.COMPLETED.value, "score": str(final["score"])},
            )
            log.info(
                "grader.completed",
                submission_id=str(msg.submission_id),
                score=final["score"],
                trace_id=msg.trace_id,
            )

    async def _aggregate(self, c: AsyncConnection, msg: GradingMsg) -> dict[str, Any] | None:
        """Claim and finish the submission if every result is in. None if not this grader."""
        claimed = (
            await c.execute(
                text(
                    """
                    UPDATE judging.submissions s SET status = 'AGGREGATING'
                    WHERE s.id = :s AND s.status = 'RUNNING'
                      AND s.total_tests = (SELECT count(*) FROM judging.test_results r
                                           WHERE r.submission_id = s.id)
                    RETURNING s.tenant_id, s.user_id, s.problem_id, s.mode, s.contest_id,
                              s.ranked
                    """
                ),
                {"s": msg.submission_id},
            )
        ).first()
        if claimed is None:
            return None
        totals = (
            await c.execute(
                text(
                    """
                    SELECT round(100 * sum(tc.weight * coalesce(r.score, 0))
                                 / sum(tc.weight), 3) AS score,
                           coalesce(sum(r.tokens), 0) AS tokens,
                           count(*) FILTER (WHERE r.verdict = 'PASS') AS passed,
                           count(*) AS total,
                           (SELECT coalesce(sum(u.cost_usd), 0) FROM ops.llm_usage u
                            WHERE u.submission_id = :s) AS cost
                    FROM judging.test_results r
                    JOIN authoring.test_cases tc ON tc.id = r.test_case_id
                    WHERE r.submission_id = :s
                    """
                ),
                {"s": msg.submission_id},
            )
        ).one()
        await c.execute(
            text(
                "UPDATE judging.submissions SET status = 'COMPLETED', score = :score,"
                " total_tokens = :tokens, cost_usd = :cost, completed_at = now()"
                " WHERE id = :s"
            ),
            {
                "s": msg.submission_id,
                "score": totals.score,
                "tokens": totals.tokens,
                "cost": totals.cost,
            },
        )
        if claimed.mode == "submit" and claimed.ranked and claimed.contest_id is not None:
            await rebuild_standing(
                c, claimed.tenant_id, claimed.contest_id, claimed.user_id, claimed.problem_id
            )
        elif claimed.mode == "submit" and claimed.ranked:
            await c.execute(
                text(
                    """
                    INSERT INTO competition.practice_bests
                        (tenant_id, problem_id, user_id, best_score, submission_id, reached_at)
                    VALUES (:t, :p, :u, :score, :s, now())
                    ON CONFLICT (problem_id, user_id) DO UPDATE
                    SET best_score = EXCLUDED.best_score,
                        submission_id = EXCLUDED.submission_id,
                        reached_at = EXCLUDED.reached_at
                    WHERE competition.practice_bests.best_score < EXCLUDED.best_score
                    """
                ),
                {
                    "t": claimed.tenant_id,
                    "p": claimed.problem_id,
                    "u": claimed.user_id,
                    "score": totals.score,
                    "s": msg.submission_id,
                },
            )
        return {
            "score": float(totals.score),
            "passed": totals.passed,
            "total": totals.total,
            "tokens": totals.tokens,
        }


# One contest standings row, rebuilt from the user's completed submits to that problem.
# Every value is derived from `judging.submissions`, so the result doesn't depend on the
# order submissions finish in: an earlier reject that finishes after a later accept still
# counts against it. A submit counts when it was made between starts_at and ends_at, so
# anything sent after the contest ends leaves the standings as they were.
STANDING_SQL = """
WITH subs AS (
    SELECT s.id, s.created_at, s.score, s.score >= 100 * p.pass_mark AS accepted
    FROM judging.submissions s
    JOIN authoring.problems p ON p.id = s.problem_id
    JOIN competition.contests c ON c.id = s.contest_id
    WHERE s.contest_id = :c AND s.user_id = :u AND s.problem_id = :p
      AND s.mode = 'submit' AND s.ranked AND s.status = 'COMPLETED'
      AND s.created_at >= c.starts_at AND s.created_at < c.ends_at
),
first_accept AS (
    SELECT id, created_at FROM subs WHERE accepted ORDER BY created_at, id LIMIT 1
)
INSERT INTO competition.contest_standings AS st (tenant_id, contest_id, problem_id, user_id,
    submits, rejected_before_accept, best_score, accepted_at, accepted_submission_id,
    updated_at)
SELECT :t, :c, :p, :u,
       count(*),
       count(*) FILTER (WHERE NOT subs.accepted AND subs.created_at
                        < coalesce((SELECT created_at FROM first_accept), 'infinity')),
       max(subs.score),
       (SELECT created_at FROM first_accept),
       (SELECT id FROM first_accept),
       now()
FROM subs
HAVING count(*) > 0
ON CONFLICT (contest_id, user_id, problem_id) DO UPDATE
SET submits = EXCLUDED.submits,
    rejected_before_accept = EXCLUDED.rejected_before_accept,
    best_score = EXCLUDED.best_score,
    accepted_at = EXCLUDED.accepted_at,
    accepted_submission_id = EXCLUDED.accepted_submission_id,
    updated_at = EXCLUDED.updated_at
"""


async def rebuild_standing(
    c: AsyncConnection, tenant_id: UUID, contest_id: UUID, user_id: UUID, problem_id: UUID
) -> None:
    """Recompute one user's standing on one contest problem.

    The aggregation step runs once per submission, because only one grader wins the
    RUNNING to AGGREGATING claim, so a redelivered message never gets here twice. Two
    submissions by the same user to the same problem can still finish at the same time
    in different graders. Each would rebuild without seeing the other's uncommitted
    COMPLETED row, and the later commit would drop the earlier one. The advisory lock
    makes the second grader wait for the first to commit; its rebuild then starts a new
    snapshot (read committed) and sees both.

    `accepted_at` is when the accepted submission was made, not when grading finished,
    so time spent in the judging queue never adds to a contestant's penalty.
    """
    key = f"orqen.standing:{contest_id}:{user_id}:{problem_id}"
    await c.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": key})
    await c.execute(
        text(STANDING_SQL), {"t": tenant_id, "c": contest_id, "u": user_id, "p": problem_id}
    )
