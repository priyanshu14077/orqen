"""Unit tests for `run_code` (`kind="code"`) and tool invocation in `loop.run`."""

import asyncio
import json
from typing import Any

import pytest

from orqen_harness.adapter import (
    BudgetExceeded,
    Message,
    ModelParams,
    ProviderError,
    ToolCall,
    ToolSpec,
    Turn,
    Usage,
)
from orqen_harness.code_runner import run_code
from orqen_harness.loop import run
from orqen_harness.protocol import ResultStatus, Task
from orqen_harness.tools import ProblemTool, ToolError, resolve


class Scripted:
    def __init__(self, *turns: Turn | Exception) -> None:
        self.turns = list(turns)
        self.seen: list[list[Message]] = []

    async def complete(
        self, messages: list[Message], tools: list[ToolSpec], params: ModelParams
    ) -> Turn:
        self.seen.append(list(messages))
        nxt = self.turns.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


def say(text: str, *calls: ToolCall) -> Turn:
    return Turn(
        text=text,
        tool_calls=list(calls),
        stop_reason="tool_use" if calls else "end_turn",
        usage=Usage(input_tokens=10, output_tokens=5),
    )


def problem_tools() -> list[ToolSpec]:
    return resolve(
        [
            ProblemTool(name="calculator"),
            ProblemTool(name="lookup", config={"table": {"SKU-1": {"price": 12.5}}}),
        ]
    )


# ------------------------------------------------------------------- loop.run + tools


async def test_loop_runs_registered_tools_and_records_steps() -> None:
    tools = problem_tools()
    model = Scripted(
        say(
            "",
            ToolCall(id="c1", name="lookup", input={"key": "sku-1"}),
            ToolCall(id="c2", name="calculator", input={"expression": "12.5 * 3"}),
        ),
        say('{"total": 37.5}'),
    )
    t = Task(
        proxy_url="http://proxy",
        run_token="orq_run_x",
        model="claude-haiku-4-5",
        system="compute",
        input={"sku": "SKU-1", "qty": 3},
        max_steps=4,
        tools=tools,
    )
    res = await run(t, model)
    assert res.status is ResultStatus.OK
    assert res.output == {"total": 37.5}
    assert res.steps == 2
    assert [(s.seq, s.kind, s.tool_name, s.ok, s.self_reported) for s in res.trace] == [
        (1, "model_call", None, True, False),
        (2, "tool_call", "lookup", True, False),
        (3, "tool_call", "calculator", True, False),
        (4, "model_call", None, True, False),
    ]
    assert json.loads(model.seen[1][2].content) == {"key": "SKU-1", "value": {"price": 12.5}}
    assert json.loads(model.seen[1][3].content) == {"result": 37.5}


async def test_loop_feeds_tool_errors_back_to_model_so_it_can_recover() -> None:
    tools = problem_tools()
    model = Scripted(
        say("", ToolCall(id="c1", name="lookup", input={"key": "NOPE"})),
        say('{"ok": false}'),
    )
    t = Task(
        proxy_url="http://proxy",
        run_token="orq_run_x",
        model="claude-haiku-4-5",
        system="find",
        input={"sku": "NOPE"},
        max_steps=3,
        tools=tools,
    )
    res = await run(t, model)
    assert res.status is ResultStatus.OK
    assert res.trace[1].kind == "tool_call"
    assert res.trace[1].ok is False
    assert "no entry" in model.seen[1][-1].content


# ------------------------------------------------------------------- run_code


def code_task(code: str, **overrides: Any) -> Task:
    fields: dict[str, Any] = {
        "proxy_url": "http://proxy",
        "run_token": "orq_run_x",
        "model": "claude-haiku-4-5",
        "kind": "code",
        "code": code,
        "input": {"sku": "SKU-1", "qty": 4},
        "max_steps": 4,
        "tools": problem_tools(),
    }
    return Task(**(fields | overrides))


async def test_run_code_sync_solve_with_tools_llm_and_stdout() -> None:
    code = """
import json

def solve(task, llm, tools):
    print("debugging", task["sku"])
    assert "config" not in tools.list()[0]
    row = tools.lookup(task["sku"])
    calc = tools.calculator(expression=f"{row['value']['price']} * {task['qty']}")
    reply = llm.chat(f"confirm {calc['result']}")
    return {"total": calc["result"], "note": json.loads(reply)["note"]}
"""
    model = Scripted(say('{"note": "verified"}'))
    res = await run_code(code_task(code), model)
    assert res.status is ResultStatus.OK
    assert res.output == {"total": 50.0, "note": "verified"}
    assert res.steps == 1
    assert res.usage == Usage(input_tokens=10, output_tokens=5)
    assert [s.kind for s in res.trace] == ["tool_call", "tool_call", "model_call", "program"]
    assert all(s.self_reported for s in res.trace)
    assert res.trace[-1].detail["stdout"].strip() == "debugging SKU-1"


async def test_run_code_async_solve_and_single_arg_solve() -> None:
    async_code = """
async def solve(task, llm, tools):
    return await llm.achat("hello")
"""
    res = await run_code(code_task(async_code), Scripted(say('{"ok": true}')))
    assert res.status is ResultStatus.OK
    assert res.output == {"ok": True}

    pure_code = """
def solve(task):
    print("pure")
    return {"qty": task["qty"] * 2}
"""
    res2 = await run_code(code_task(pure_code), Scripted())
    assert res2.status is ResultStatus.OK
    assert res2.output == {"qty": 8}
    assert res2.steps == 1
    assert res2.trace[0].kind == "program"
    assert res2.trace[0].detail["stdout"].strip() == "pure"


async def test_run_code_errors_and_limits() -> None:
    boom = code_task("def solve(task, llm, tools):\n    raise RuntimeError('kaboom')\n")
    res_boom = await run_code(boom, Scripted())
    assert res_boom.status is ResultStatus.ERROR
    assert "RuntimeError: kaboom" in (res_boom.error or "")
    assert res_boom.trace[-1].kind == "program" and res_boom.trace[-1].ok is False

    non_json = code_task("def solve(task, llm, tools):\n    return {1, 2}\n")
    res_non_json = await run_code(non_json, Scripted())
    assert res_non_json.status is ResultStatus.ERROR
    assert "JSON" in (res_non_json.error or "")

    too_many = code_task(
        "def solve(task, llm, tools):\n    return [llm.chat('a'), llm.chat('b')]\n",
        max_steps=1,
    )
    res_steps = await run_code(too_many, Scripted(say("1"), say("2")))
    assert res_steps.status is ResultStatus.MAX_STEPS

    res_budget = await run_code(
        code_task("def solve(task, llm, tools):\n    return llm.chat('a')\n"),
        Scripted(BudgetExceeded("spent")),
    )
    assert res_budget.status is ResultStatus.BUDGET

    res_provider = await run_code(
        code_task("def solve(task, llm, tools):\n    return llm.chat('a')\n"),
        Scripted(ProviderError("500")),
    )
    assert res_provider.status is ResultStatus.PROVIDER_ERROR


async def test_run_code_tool_errors_and_unavailable_tools() -> None:
    code = """
def solve(task, llm, tools):
    try:
        tools.lookup("MISSING")
    except Exception as exc:
        return {"caught": str(exc)}
"""
    res = await run_code(code_task(code), Scripted())
    assert res.status is ResultStatus.OK
    assert "no entry" in res.output["caught"]
    assert res.trace[0].kind == "tool_call" and res.trace[0].ok is False

    with pytest.raises(ToolError, match="not available"):
        from orqen_harness.code_runner import HarnessTools, _Tracker

        tracker = _Tracker(code_task(code, tools=[]), Scripted(), asyncio.get_running_loop())
        HarnessTools(tracker).call("calculator", expression="1+1")
