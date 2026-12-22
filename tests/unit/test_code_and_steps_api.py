"""Unit tests for code submission validation, public tool redaction, and step capping."""

import json
from uuid import uuid4

import pytest
from pydantic import ValidationError

from orqen_core.models import GradingMsg, SubmissionKind
from orqen_gateway.api import SubmissionIn
from orqen_gateway.reads import public_tools
from orqen_harness.protocol import ResultStatus, StepRecord, Task
from orqen_workers import sandbox
from orqen_workers.executor import run_task
from orqen_workers.grader import MAX_STEP_DETAIL_BYTES, cap_detail


def test_submission_in_validates_prompt_and_code() -> None:
    pid = uuid4()
    p = SubmissionIn(problem_id=pid, prompt="hello")
    assert p.kind is SubmissionKind.PROMPT

    c = SubmissionIn(
        problem_id=pid,
        kind=SubmissionKind.CODE,
        code="def solve(task, llm, tools):\n    return {'ok': True}\n",
    )
    assert c.kind is SubmissionKind.CODE

    c1 = SubmissionIn(problem_id=pid, kind=SubmissionKind.CODE, code="def solve(t): return t")
    assert c1.kind is SubmissionKind.CODE

    for bad in (
        {"problem_id": pid, "kind": "prompt"},
        {"problem_id": pid, "kind": "prompt", "prompt": "x", "code": "def solve(t): return t"},
        {"problem_id": pid, "kind": "code", "prompt": "x"},
        {"problem_id": pid, "kind": "code", "code": "def not_solve(t): return t"},
        {"problem_id": pid, "kind": "code", "code": "def solve(): return 1"},
        {"problem_id": pid, "kind": "code", "code": "def solve(a, b, c, d): return 1"},
        {"problem_id": pid, "kind": "code", "code": "def solve(:"},
    ):
        with pytest.raises(ValidationError):
            SubmissionIn.model_validate(bad)


def test_public_tools_strips_config() -> None:
    raw = [
        {"name": "lookup", "config": {"table": {"SECRET": 42}}},
        {"name": "calculator", "description": "Math only.", "config": {}},
    ]
    shown = public_tools(raw)
    assert [t.name for t in shown] == ["lookup", "calculator"]
    assert "SECRET" not in json.dumps([t.model_dump() for t in shown])
    assert shown[1].description == "Math only."
    assert shown[0].description


def test_cap_detail_always_fits_under_postgres_limit() -> None:
    huge = {"stdout": "語" * 10_000, "extra": "x" * 5000}
    capped = cap_detail(huge)
    assert len(capped.encode("utf-8")) <= MAX_STEP_DETAIL_BYTES
    parsed = json.loads(capped)
    assert isinstance(parsed, dict)

    huge_nested = {"items": ["a" * 2000 for _ in range(20)]}
    capped_nested = cap_detail(huge_nested)
    assert len(capped_nested.encode("utf-8")) <= MAX_STEP_DETAIL_BYTES
    assert json.loads(capped_nested)["truncated"] is True


def test_grading_msg_carries_trace_and_step_record_checks_tool_name() -> None:
    step = StepRecord(seq=1, kind="tool_call", tool_name="calculator", ok=True, detail={"r": 2})
    msg = GradingMsg(
        tenant_id=uuid4(),
        trace_id="t",
        submission_id=uuid4(),
        test_case_id=uuid4(),
        attempt=1,
        latency_ms=5,
        steps=1,
        trace=[step.model_dump()],
    )
    rt = GradingMsg.from_fields(msg.to_fields())
    assert rt.trace == [step.model_dump()]

    with pytest.raises(ValidationError):
        StepRecord(seq=1, kind="tool_call", tool_name=None, ok=True)
    with pytest.raises(ValidationError):
        StepRecord(seq=1, kind="model_call", tool_name="calculator", ok=True)


async def test_executor_runs_code_task_in_subprocess_sandbox() -> None:
    runner = sandbox.SubprocessSandbox(proxy_url="http://127.0.0.1:9")
    task = Task(
        proxy_url="http://127.0.0.1:9",
        run_token="orq_run_x",
        model="claude-haiku-4-5",
        kind="code",
        code=(
            "def solve(task, llm, tools):\n"
            "    print('hi')\n"
            "    return {'sum': task['a'] + task['b']}\n"
        ),
        input={"a": 2, "b": 5},
        max_steps=2,
    )
    outcome = await run_task(runner, task, timeout_s=10, memory_mb=128)
    assert outcome.verdict is None
    assert outcome.result is not None
    assert outcome.result.status is ResultStatus.OK
    assert outcome.result.output == {"sum": 7}
    assert outcome.result.trace[0].kind == "program"
    assert outcome.result.trace[0].detail["stdout"].strip() == "hi"
