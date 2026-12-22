"""Executor: runs the harness for one test case and hands the output to the grader.

For each test job the executor mints a run token and runs the harness with the task
on stdin, through a `sandbox.SandboxRunner`, waiting up to the problem's time limit.

Verdicts decided here: TLE (time limit), MLE (the container ran out of memory),
BUDGET (proxy refused for budget) and ERROR (no usable answer). Infrastructure faults
are retried as a new job up to `MAX_ATTEMPTS`, then recorded as SYSTEM_ERROR.
"""

import time
from dataclasses import dataclass
from typing import Any

from pydantic import TypeAdapter, ValidationError
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from orqen_core import runs, streams
from orqen_core.db import DbRole, tenant_tx
from orqen_core.logging import get_logger
from orqen_core.models import GradingMsg, SubmissionKind, SubmissionStatus, TestCaseMsg, Verdict
from orqen_core.runs import RunGrant
from orqen_core.settings import Settings
from orqen_harness.adapter import ToolSpec
from orqen_harness.protocol import Result, ResultStatus, Task
from orqen_harness.tools import ProblemTool, ToolConfigError, resolve
from orqen_workers import events, sandbox
from orqen_workers.consumer import Fields, Poison, queue_wait_ms

log = get_logger(__name__)

TOOLS = TypeAdapter(list[ProblemTool])

MAX_ATTEMPTS = 3
TOKEN_GRACE_S = 60


@dataclass(frozen=True)
class Outcome:
    """What one harness run produced: a result, or the verdict that replaces one."""

    result: Result | None
    verdict: Verdict | None = None
    error: str | None = None

    @property
    def infrastructure_fault(self) -> bool:
        return self.verdict is Verdict.SYSTEM_ERROR


def make_sandbox(settings: Settings) -> sandbox.SandboxRunner:
    if settings.executor_runtime == "subprocess":
        return sandbox.SubprocessSandbox(settings.proxy_url)
    return sandbox.DockerSandbox(
        sandbox.SandboxConfig(
            image=settings.sandbox_image,
            network=settings.sandbox_network,
            proxy_url=settings.sandbox_proxy_url,
        )
    )


async def run_task(
    runner: sandbox.SandboxRunner, task: Task, timeout_s: float, memory_mb: int
) -> Outcome:
    """Run the harness once for `task` and turn how it ended into an outcome."""
    done = await runner.run(
        sandbox.RunSpec(
            stdin=task.model_dump_json().encode(), timeout_s=timeout_s, memory_mb=memory_mb
        )
    )
    return outcome_of(done, timeout_s, memory_mb)


def outcome_of(done: sandbox.RunResult, timeout_s: float, memory_mb: int) -> Outcome:
    if done.fault:
        return Outcome(None, Verdict.SYSTEM_ERROR, done.fault)
    if done.killed == "timeout":
        return Outcome(None, Verdict.TLE, f"time limit of {timeout_s:g}s exceeded")
    if done.killed == "memory":
        return Outcome(None, Verdict.MLE, f"memory limit of {memory_mb} MB exceeded")
    return interpret(done.exit_code, done.stdout, done.stderr)


def _tail(err: bytes) -> str:
    lines = err.decode(errors="replace").strip().splitlines()
    return lines[-1][:300] if lines else ""


def interpret(returncode: int | None, out: bytes, err: bytes) -> Outcome:
    """The harness's exit and stdout, as an outcome. The same for every runner."""
    if returncode != 0:
        return Outcome(None, Verdict.SYSTEM_ERROR, f"harness exited {returncode}: {_tail(err)}")
    try:
        result = Result.model_validate_json(out)
    except ValidationError:
        return Outcome(None, Verdict.SYSTEM_ERROR, "harness wrote no valid result")
    match result.status:
        case ResultStatus.OK:
            return Outcome(result)
        case ResultStatus.BUDGET:
            return Outcome(result, Verdict.BUDGET, result.error)
        case ResultStatus.PROVIDER_ERROR:
            return Outcome(result, Verdict.SYSTEM_ERROR, result.error)
        case _:
            return Outcome(result, Verdict.ERROR, result.error)


def problem_tools(tools_spec: Any) -> list[ToolSpec]:
    """A problem's tools as the task carries them. A bad spec is the setter's error."""
    try:
        return resolve(TOOLS.validate_python(tools_spec))
    except ValidationError as exc:
        raise Poison(f"problem tools_spec is invalid: {exc.error_count()} errors") from exc
    except ToolConfigError as exc:
        raise Poison(f"problem tools_spec is invalid: {exc}") from exc


def pick_model(payload: dict[str, Any], allowed: list[str]) -> str:
    """The gateway refuses a model the problem doesn't allow; this guards older rows."""
    wanted = payload.get("model")
    return wanted if wanted in allowed else allowed[0]


def pick_temperature(payload: dict[str, Any], cap: float) -> float:
    wanted = payload.get("temperature")
    if not isinstance(wanted, int | float) or isinstance(wanted, bool):
        return 0.0
    return min(max(float(wanted), 0.0), cap)


class Executor:
    def __init__(self, engine: AsyncEngine, redis: Redis, runner: sandbox.SandboxRunner) -> None:
        self.engine = engine
        self.redis = redis
        self.runner = runner

    async def handle(self, msg_id: str, fields: Fields) -> None:
        msg = TestCaseMsg.from_fields(fields)
        waited = queue_wait_ms(msg_id)
        async with tenant_tx(self.engine, msg.tenant_id, DbRole.WORKER) as c:
            row = (
                await c.execute(
                    text(
                        """
                        SELECT s.status, s.user_id, s.kind, s.payload, p.models_allowed,
                               p.max_steps, p.token_budget_per_test, p.time_limit_ms,
                               p.max_temperature, p.max_output_tokens, p.tools_spec,
                               p.mem_limit_mb, tc.input,
                               tc.ordinal, tc.is_sample,
                               EXISTS (SELECT FROM judging.test_results r
                                       WHERE r.submission_id = s.id
                                         AND r.test_case_id = tc.id) AS done
                        FROM judging.submissions s
                        JOIN authoring.problems p ON p.id = s.problem_id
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
        if row.done or row.status != SubmissionStatus.RUNNING:
            return

        tools = problem_tools(row.tools_spec)
        max_temperature = float(row.max_temperature)
        grant = RunGrant(
            tenant_id=msg.tenant_id,
            user_id=row.user_id,
            submission_id=msg.submission_id,
            test_case_id=msg.test_case_id,
            models=tuple(row.models_allowed),
            budget_tokens=row.token_budget_per_test,
            max_temperature=max_temperature,
            max_output_tokens=row.max_output_tokens,
        )
        timeout_s = row.time_limit_ms / 1000
        token = await runs.mint(self.redis, grant, ttl_s=int(timeout_s) + TOKEN_GRACE_S)
        kind = SubmissionKind(row.kind)
        task = Task(
            proxy_url=self.runner.proxy_url,
            run_token=token,
            model=pick_model(row.payload, row.models_allowed),
            kind="code" if kind is SubmissionKind.CODE else "prompt",
            system=row.payload.get("prompt", "") if kind is SubmissionKind.PROMPT else "",
            code=row.payload.get("code") if kind is SubmissionKind.CODE else None,
            input=row.input,
            max_steps=row.max_steps,
            max_tokens=row.max_output_tokens,
            temperature=pick_temperature(row.payload, max_temperature),
            tools=tools,
        )
        started = time.monotonic()
        try:
            outcome = await run_task(self.runner, task, timeout_s, row.mem_limit_mb)
        finally:
            await runs.revoke(self.redis, token)
        latency_ms = int((time.monotonic() - started) * 1000)

        if outcome.infrastructure_fault and msg.attempt < MAX_ATTEMPTS:
            retry = msg.model_copy(update={"attempt": msg.attempt + 1})
            await self.redis.xadd(streams.TESTCASES.name, retry.to_fields())  # type: ignore[arg-type]
            # One log row per attempt: the client shows the failed try, then the re-run.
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
                    "verdict": Verdict.SYSTEM_ERROR.value,
                    "score": None,
                    "tokens": 0,
                    "steps": 0,
                    "latency_ms": latency_ms,
                    "detail": f"{outcome.error or 'infrastructure fault'} · re-queued",
                },
            )
            log.warning(
                "executor.retry",
                submission_id=str(msg.submission_id),
                test_case_id=str(msg.test_case_id),
                attempt=retry.attempt,
                error=outcome.error,
            )
            return

        result = outcome.result
        graded = GradingMsg(
            tenant_id=msg.tenant_id,
            trace_id=msg.trace_id,
            submission_id=msg.submission_id,
            test_case_id=msg.test_case_id,
            attempt=msg.attempt,
            output=result.output if result else None,
            exec_verdict=outcome.verdict,
            error=outcome.error,
            latency_ms=latency_ms,
            queue_wait_ms=waited,
            tokens=(result.usage.input_tokens + result.usage.output_tokens) if result else 0,
            steps=result.steps if result else 0,
            trace=[s.model_dump() for s in result.trace] if result else [],
        )
        await self.redis.xadd(streams.GRADING.name, graded.to_fields())  # type: ignore[arg-type]
        log.info(
            "executor.ran",
            submission_id=str(msg.submission_id),
            test_case_id=str(msg.test_case_id),
            verdict=outcome.verdict,
            latency_ms=latency_ms,
            trace_id=msg.trace_id,
        )
