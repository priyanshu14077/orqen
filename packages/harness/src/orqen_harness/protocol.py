"""The contract between the executor and the harness.

The executor writes one `Task` as JSON to the harness's stdin and reads one `Result`
as JSON from its stdout. The task carries a run token, never a provider key: the
proxy behind `proxy_url` is the only thing that can reach a model.
"""

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from orqen_harness.adapter import ToolSpec, Usage

StepKind = Literal["model_call", "tool_call", "program"]


class StepRecord(BaseModel):
    """One recorded step of a test run, stored in `judging.test_steps`."""

    model_config = ConfigDict(extra="forbid")

    seq: int = Field(ge=1)
    kind: StepKind
    tool_name: str | None = Field(default=None, min_length=1, max_length=64)
    ok: bool
    self_reported: bool = False
    latency_ms: int = Field(default=0, ge=0)
    detail: dict[str, Any] = {}

    @model_validator(mode="after")
    def _tool_name_matches_kind(self) -> "StepRecord":
        if (self.kind == "tool_call") != (self.tool_name is not None):
            raise ValueError("tool_name must be set if and only if kind == 'tool_call'")
        return self


class Task(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proxy_url: str
    run_token: str
    model: str
    kind: Literal["prompt", "code"] = "prompt"
    system: str = ""  # the contestant's prompt
    code: str | None = None  # the contestant's agent.py for kind="code"
    input: Any  # the test case input, sent to the model or solve() as JSON
    max_steps: int = Field(gt=0)
    max_tokens: int = Field(default=1024, gt=0)
    temperature: float = 0.0
    tools: list[ToolSpec] = []


class ResultStatus(StrEnum):
    OK = "ok"  # the model or agent gave a final answer
    ERROR = "error"  # user code raised an exception or returned non-JSON
    MAX_STEPS = "max_steps"  # still calling tools or model when the step limit ran out
    BUDGET = "budget"  # the proxy refused a call: token budget spent
    REJECTED = "rejected"  # the proxy refused the request itself
    PROVIDER_ERROR = "provider_error"  # infrastructure fault, worth a retry


class Result(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: ResultStatus
    output: Any = None  # the final answer, parsed as JSON when it is JSON
    text: str = ""  # the final answer as the model wrote it
    steps: int = 0
    usage: Usage = Usage()
    error: str | None = None
    trace: list[StepRecord] = []
