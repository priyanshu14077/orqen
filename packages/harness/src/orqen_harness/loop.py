"""The agent loop: call the model, run the tools it asks for, repeat until it answers."""

import asyncio
import json
import re
import time
from typing import Any

from orqen_harness.adapter import (
    BudgetExceeded,
    Message,
    ModelAdapter,
    ModelParams,
    ProviderError,
    RequestRejected,
    ToolSpec,
    Usage,
)
from orqen_harness.protocol import Result, ResultStatus, StepKind, StepRecord, Task
from orqen_harness.tools import ToolError, invoke, timeout_for

FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


def parse_output(text: str) -> Any:
    """The answer as JSON when it is JSON, with or without a code fence; else the text."""
    stripped = text.strip()
    if m := FENCE.match(stripped):
        stripped = m.group(1)
    try:
        return json.loads(stripped)
    except ValueError:
        return text


async def _run_tool(
    spec: ToolSpec | None, name: str, raw_input: dict[str, Any]
) -> tuple[bool, str, dict[str, Any], int]:
    """Execute one tool call, returning `(ok, content, detail, latency_ms)`."""
    if spec is None:
        msg = f"error: {name} does not exist"
        return False, msg, {"input": raw_input, "error": msg}, 0
    started = time.monotonic()
    try:
        out = await asyncio.wait_for(
            asyncio.to_thread(invoke, spec, raw_input),
            timeout=timeout_for(spec.name),
        )
    except TimeoutError:
        latency_ms = int((time.monotonic() - started) * 1000)
        msg = f"error: {spec.name} timed out"
        return False, msg, {"input": raw_input, "error": msg}, latency_ms
    except ToolError as exc:
        latency_ms = int((time.monotonic() - started) * 1000)
        msg = f"error: {exc}"
        return False, msg, {"input": raw_input, "error": msg}, latency_ms
    latency_ms = int((time.monotonic() - started) * 1000)
    detail = {"input": raw_input, "output": out}
    return True, json.dumps(out, ensure_ascii=False), detail, latency_ms


async def run(task: Task, adapter: ModelAdapter) -> Result:
    messages = [Message(role="user", content=json.dumps(task.input, ensure_ascii=False))]
    params = ModelParams(
        model=task.model,
        temperature=task.temperature,
        max_tokens=task.max_tokens,
        system=task.system or None,
    )
    usage = Usage()
    spec_by_name = {t.name: t for t in task.tools}
    trace: list[StepRecord] = []

    def add_step(
        kind: StepKind,
        *,
        ok: bool,
        latency_ms: int,
        detail: dict[str, Any],
        tool_name: str | None = None,
    ) -> None:
        trace.append(
            StepRecord(
                seq=len(trace) + 1,
                kind=kind,
                tool_name=tool_name,
                ok=ok,
                self_reported=False,
                latency_ms=latency_ms,
                detail=detail,
            )
        )

    def stop(status: ResultStatus, steps: int, error: str) -> Result:
        return Result(status=status, steps=steps, usage=usage, error=error, trace=trace)

    for step in range(1, task.max_steps + 1):
        started = time.monotonic()
        try:
            turn = await adapter.complete(messages, task.tools, params)
        except BudgetExceeded as exc:
            add_step(
                "model_call",
                ok=False,
                latency_ms=int((time.monotonic() - started) * 1000),
                detail={"error": str(exc)[:300]},
            )
            return stop(ResultStatus.BUDGET, step - 1, str(exc))
        except RequestRejected as exc:
            add_step(
                "model_call",
                ok=False,
                latency_ms=int((time.monotonic() - started) * 1000),
                detail={"error": str(exc)[:300]},
            )
            return stop(ResultStatus.REJECTED, step - 1, str(exc))
        except ProviderError as exc:
            add_step(
                "model_call",
                ok=False,
                latency_ms=int((time.monotonic() - started) * 1000),
                detail={"error": str(exc)[:300]},
            )
            return stop(ResultStatus.PROVIDER_ERROR, step - 1, str(exc))
        model_ms = int((time.monotonic() - started) * 1000)
        usage = Usage(
            input_tokens=usage.input_tokens + turn.usage.input_tokens,
            output_tokens=usage.output_tokens + turn.usage.output_tokens,
        )
        add_step(
            "model_call",
            ok=True,
            latency_ms=model_ms,
            detail={
                "input_tokens": turn.usage.input_tokens,
                "output_tokens": turn.usage.output_tokens,
                "stop_reason": turn.stop_reason,
                "tool_calls": [c.name for c in turn.tool_calls],
            },
        )
        messages.append(Message(role="assistant", content=turn.text, tool_calls=turn.tool_calls))
        if not turn.tool_calls:
            return Result(
                status=ResultStatus.OK,
                output=parse_output(turn.text),
                text=turn.text,
                steps=step,
                usage=usage,
                trace=trace,
            )
        for call in turn.tool_calls:
            spec = spec_by_name.get(call.name)
            ok, content, step_detail, tool_ms = await _run_tool(spec, call.name, call.input)
            safe_name = call.name[:64] if call.name else "unknown"
            add_step(
                "tool_call", tool_name=safe_name, ok=ok, latency_ms=tool_ms, detail=step_detail
            )
            messages.append(Message(role="tool", tool_call_id=call.id, content=content))
    return stop(ResultStatus.MAX_STEPS, task.max_steps, "no final answer within max_steps")
