"""Runner for `kind="code"` submissions (`agent.py` defining `solve`).

`solve(task, llm, tools)` (or `solve(task)` for pure-code problems) runs inside the
sandbox container with `sys.stdout` redirected so user `print()` calls are captured in
a `program` step rather than corrupting the `Result` JSON written on stdout.

Because user code runs in the same Python process as the harness, steps recorded here
carry `self_reported=True`: the proxy still meters every real LLM call, while step logs
are informational and never trusted for grading.
"""

import asyncio
import contextlib
import inspect
import io
import json
import time
from collections.abc import Callable, Sequence
from typing import Any

from orqen_harness.adapter import (
    BudgetExceeded,
    Message,
    ModelAdapter,
    ModelParams,
    ProviderError,
    RequestRejected,
    ToolSpec,
    Turn,
    Usage,
)
from orqen_harness.loop import parse_output
from orqen_harness.protocol import Result, ResultStatus, StepKind, StepRecord, Task
from orqen_harness.tools import ToolError, invoke, single_input_field


class _MaxStepsExceeded(Exception):
    """Raised when `solve` exceeds `task.max_steps` LLM calls."""


def _normalize_messages(messages: str | Sequence[Message | dict[str, Any]]) -> list[Message]:
    if isinstance(messages, str):
        return [Message(role="user", content=messages)]
    out: list[Message] = []
    for item in messages:
        if isinstance(item, Message):
            out.append(item)
        elif isinstance(item, dict):
            out.append(Message.model_validate(item))
        else:
            raise TypeError(f"expected Message or dict, got {type(item).__name__}")
    return out


class _Tracker:
    def __init__(self, task: Task, adapter: ModelAdapter, loop: asyncio.AbstractEventLoop) -> None:
        self.task = task
        self.adapter = adapter
        self.loop = loop
        self.usage = Usage()
        self.llm_steps = 0
        self.trace: list[StepRecord] = []

    def add_step(
        self,
        kind: StepKind,
        *,
        ok: bool,
        latency_ms: int,
        detail: dict[str, Any],
        tool_name: str | None = None,
    ) -> None:
        self.trace.append(
            StepRecord(
                seq=len(self.trace) + 1,
                kind=kind,
                tool_name=tool_name,
                ok=ok,
                self_reported=True,
                latency_ms=latency_ms,
                detail=detail,
            )
        )


class HarnessLLM:
    """The `llm` client passed to `solve(task, llm, tools)`."""

    def __init__(self, tracker: _Tracker) -> None:
        self._tracker = tracker

    def _select_tools(self, tools: bool | Sequence[str] | None) -> list[ToolSpec]:
        if not tools:
            return []
        if tools is True:
            return list(self._tracker.task.tools)
        wanted = set(tools)
        return [t for t in self._tracker.task.tools if t.name in wanted]

    async def acomplete(
        self,
        messages: str | Sequence[Message | dict[str, Any]],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        system: str | None = None,
        tools: bool | Sequence[str] | None = None,
    ) -> Turn:
        t = self._tracker
        if t.llm_steps >= t.task.max_steps:
            raise _MaxStepsExceeded(f"exceeded max_steps ({t.task.max_steps})")
        t.llm_steps += 1
        params = ModelParams(
            model=model or t.task.model,
            temperature=t.task.temperature if temperature is None else temperature,
            max_tokens=t.task.max_tokens if max_tokens is None else max_tokens,
            system=system if system is not None else (t.task.system or None),
        )
        selected_tools = self._select_tools(tools)
        norm = _normalize_messages(messages)
        started = time.monotonic()
        try:
            turn = await t.adapter.complete(norm, selected_tools, params)
        except (BudgetExceeded, RequestRejected, ProviderError) as exc:
            t.add_step(
                "model_call",
                ok=False,
                latency_ms=int((time.monotonic() - started) * 1000),
                detail={"error": str(exc)[:300]},
            )
            raise
        t.usage = Usage(
            input_tokens=t.usage.input_tokens + turn.usage.input_tokens,
            output_tokens=t.usage.output_tokens + turn.usage.output_tokens,
        )
        t.add_step(
            "model_call",
            ok=True,
            latency_ms=int((time.monotonic() - started) * 1000),
            detail={
                "input_tokens": turn.usage.input_tokens,
                "output_tokens": turn.usage.output_tokens,
                "stop_reason": turn.stop_reason,
                "tool_calls": [c.name for c in turn.tool_calls],
            },
        )
        return turn

    async def achat(
        self,
        messages: str | Sequence[Message | dict[str, Any]],
        **params: Any,
    ) -> str:
        return (await self.acomplete(messages, **params)).text

    def complete(
        self,
        messages: str | Sequence[Message | dict[str, Any]],
        **params: Any,
    ) -> Turn:
        fut = asyncio.run_coroutine_threadsafe(
            self.acomplete(messages, **params), self._tracker.loop
        )
        return fut.result()

    def chat(
        self,
        messages: str | Sequence[Message | dict[str, Any]],
        **params: Any,
    ) -> str:
        return self.complete(messages, **params).text


class HarnessTools:
    """The `tools` client passed to `solve(task, llm, tools)`."""

    def __init__(self, tracker: _Tracker) -> None:
        self._tracker = tracker
        self._specs = {t.name: t for t in tracker.task.tools}

    def list(self) -> list[dict[str, Any]]:
        return [t.for_model() for t in self._tracker.task.tools]

    def call(self, name: str, **kwargs: Any) -> Any:
        spec = self._specs.get(name)
        if spec is None:
            raise ToolError(f"{name} is not available on this problem")
        started = time.monotonic()
        try:
            out = invoke(spec, kwargs)
        except ToolError as exc:
            self._tracker.add_step(
                "tool_call",
                tool_name=spec.name,
                ok=False,
                latency_ms=int((time.monotonic() - started) * 1000),
                detail={"input": kwargs, "error": str(exc)},
            )
            raise
        self._tracker.add_step(
            "tool_call",
            tool_name=spec.name,
            ok=True,
            latency_ms=int((time.monotonic() - started) * 1000),
            detail={"input": kwargs, "output": out},
        )
        return out

    def __getattr__(self, name: str) -> Callable[..., Any]:
        spec = self._specs.get(name)
        if spec is None:
            raise AttributeError(f"tool {name!r} is not available on this problem")

        def _caller(*args: Any, **kwargs: Any) -> Any:
            if args:
                if len(args) > 1 or kwargs:
                    raise ToolError(
                        f"{name} takes either one positional argument or keyword arguments"
                    )
                field = single_input_field(spec)
                if field is None:
                    raise ToolError(f"{name} requires keyword arguments")
                kwargs = {field: args[0]}
            return self.call(name, **kwargs)

        return _caller


def _accepts_one_arg(fn: Callable[..., Any]) -> bool:
    sig = inspect.signature(fn)
    params = [
        p
        for p in sig.parameters.values()
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig.parameters.values())
    return len(params) == 1 and not has_varargs


def _invoke_sync_solve(
    fn: Callable[..., Any],
    task_input: Any,
    llm: HarnessLLM,
    tools: HarnessTools,
    buf: io.StringIO,
) -> Any:
    with contextlib.redirect_stdout(buf):
        if _accepts_one_arg(fn):
            return fn(task_input)
        return fn(task_input, llm, tools)


async def run_code(task: Task, adapter: ModelAdapter) -> Result:
    """Compile and run `task.code` defining `solve(task, llm, tools)`."""
    if not task.code or not task.code.strip():
        return Result(status=ResultStatus.ERROR, error="agent.py is empty")

    loop = asyncio.get_running_loop()
    tracker = _Tracker(task, adapter, loop)
    llm = HarnessLLM(tracker)
    tools = HarnessTools(tracker)
    buf = io.StringIO()
    started = time.monotonic()

    def _steps_count() -> int:
        return tracker.llm_steps if tracker.llm_steps > 0 else (1 if tracker.trace else 0)

    def _program_step(*, ok: bool, detail: dict[str, Any]) -> None:
        stdout_tail = buf.getvalue()[-2000:]
        if stdout_tail:
            detail["stdout"] = stdout_tail
        tracker.add_step(
            "program",
            ok=ok,
            latency_ms=int((time.monotonic() - started) * 1000),
            detail=detail,
        )

    ns: dict[str, Any] = {"__name__": "agent"}
    try:
        compiled = compile(task.code, "agent.py", "exec")
        with contextlib.redirect_stdout(buf):
            exec(compiled, ns)
    except Exception as exc:
        _program_step(ok=False, detail={"error": f"{type(exc).__name__}: {exc}"[:500]})
        return Result(
            status=ResultStatus.ERROR,
            steps=_steps_count(),
            usage=tracker.usage,
            error=f"{type(exc).__name__}: {exc}"[:300],
            trace=tracker.trace,
        )

    fn = ns.get("solve")
    if not callable(fn):
        _program_step(ok=False, detail={"error": "agent.py must define solve(task, llm, tools)"})
        return Result(
            status=ResultStatus.ERROR,
            steps=_steps_count(),
            usage=tracker.usage,
            error="agent.py must define solve(task, llm, tools)",
            trace=tracker.trace,
        )

    try:
        if inspect.iscoroutinefunction(fn):
            with contextlib.redirect_stdout(buf):
                if _accepts_one_arg(fn):
                    raw = await fn(task.input)
                else:
                    raw = await fn(task.input, llm, tools)
        else:
            raw = await asyncio.to_thread(_invoke_sync_solve, fn, task.input, llm, tools, buf)
    except BudgetExceeded as exc:
        _program_step(ok=False, detail={"error": str(exc)[:300]})
        return Result(
            status=ResultStatus.BUDGET,
            steps=_steps_count(),
            usage=tracker.usage,
            error=str(exc),
            trace=tracker.trace,
        )
    except RequestRejected as exc:
        _program_step(ok=False, detail={"error": str(exc)[:300]})
        return Result(
            status=ResultStatus.REJECTED,
            steps=_steps_count(),
            usage=tracker.usage,
            error=str(exc),
            trace=tracker.trace,
        )
    except ProviderError as exc:
        _program_step(ok=False, detail={"error": str(exc)[:300]})
        return Result(
            status=ResultStatus.PROVIDER_ERROR,
            steps=_steps_count(),
            usage=tracker.usage,
            error=str(exc),
            trace=tracker.trace,
        )
    except _MaxStepsExceeded as exc:
        _program_step(ok=False, detail={"error": str(exc)[:300]})
        return Result(
            status=ResultStatus.MAX_STEPS,
            steps=_steps_count(),
            usage=tracker.usage,
            error=str(exc),
            trace=tracker.trace,
        )
    except Exception as exc:
        _program_step(ok=False, detail={"error": f"{type(exc).__name__}: {exc}"[:500]})
        return Result(
            status=ResultStatus.ERROR,
            steps=_steps_count(),
            usage=tracker.usage,
            error=f"{type(exc).__name__}: {exc}"[:300],
            trace=tracker.trace,
        )

    output = parse_output(raw) if isinstance(raw, str) else raw
    try:
        json.dumps(output, allow_nan=False)
    except (TypeError, ValueError) as exc:
        _program_step(ok=False, detail={"error": f"non-JSON return value: {exc}"[:300]})
        return Result(
            status=ResultStatus.ERROR,
            steps=_steps_count(),
            usage=tracker.usage,
            error="solve() returned a non-JSON-serializable value",
            trace=tracker.trace,
        )

    _program_step(ok=True, detail={})
    text_out = raw if isinstance(raw, str) else json.dumps(output, ensure_ascii=False)
    return Result(
        status=ResultStatus.OK,
        output=output,
        text=text_out,
        steps=_steps_count(),
        usage=tracker.usage,
        trace=tracker.trace,
    )
