"""The tool registry: what the model sees, what each tool accepts, what it refuses."""

import time
from typing import Any

import pytest

from orqen_harness.adapter import ToolSpec
from orqen_harness.tools import (
    MAX_CONFIG_BYTES,
    REGISTRY,
    ProblemTool,
    ToolConfigError,
    ToolError,
    calculate,
    invoke,
    resolve,
)
from orqen_workers.consumer import Poison
from orqen_workers.executor import problem_tools

TABLE = {"SKU-1": {"price": 12.5}, "SKU-2": {"price": 3}}


def spec(name: str, config: dict[str, Any] | None = None) -> ToolSpec:
    (resolved,) = resolve([ProblemTool(name=name, config=config or {})])
    return resolved


# ------------------------------------------------------------------- calculator


@pytest.mark.parametrize(
    ("expression", "want"),
    [
        ("1200 * 1.18", 1416.0),
        ("2 + 3 * 4", 14),
        ("(2 + 3) * 4", 20),
        ("-7 // 2", -4),
        ("17 % 5", 2),
        ("2 ** 10", 1024),
        ("2 ** -1", 0.5),
        ("+3 - -3", 6),
        ("10 / 4", 2.5),
        ("1e305", 1e305),
        ("1_000 + 0x10 + 0b1", 1017),
        ("+".join(["1"] * 99), 99),
        ("(" * 90 + "7" + ")" * 90, 7),
    ],
)
def test_the_calculator_does_arithmetic(expression: str, want: float) -> None:
    assert calculate(expression) == want


@pytest.mark.parametrize(
    ("expression", "error"),
    [
        ("__import__('os').system('id')", "Call is not allowed"),
        ("().__class__", "Attribute is not allowed"),
        ("x + 1", "Name is not allowed"),
        ("[1, 2][0]", "Subscript is not allowed"),
        ("lambda: 1", "Lambda is not allowed"),
        ("1 if 1 else 2", "IfExp is not allowed"),
        ("'a' * 3", "Constant is not allowed"),
        ("True + 1", "only numbers"),
        ("1 < 2", "Compare is not allowed"),
        ("2 ** 65", "exponents are limited"),
        ("1 / 0", "division by zero"),
        ("10 % 0", "division by zero"),
        ("1e300 * 1e10", "too large"),
        ("1j", "Constant is not allowed"),
        ("1e999", "too large"),
        ("(-8) ** 0.5", "not a real number"),
        ("1 +", "not a valid expression"),
        ("1" * 201, "over 200 characters"),
    ],
)
def test_the_calculator_refuses_everything_but_arithmetic(expression: str, error: str) -> None:
    with pytest.raises(ToolError, match=error):
        calculate(expression)


def test_repeated_squaring_cannot_build_a_huge_number() -> None:
    started = time.monotonic()
    with pytest.raises(ToolError, match="too large"):
        calculate("((((2 ** 64) ** 64) ** 64) ** 64) ** 64")
    assert time.monotonic() - started < 1


def test_the_calculator_never_reaches_eval(monkeypatch: pytest.MonkeyPatch) -> None:
    import builtins

    def boom(*_: object) -> None:
        raise AssertionError("eval was called")

    monkeypatch.setattr(builtins, "eval", boom)
    assert calculate("6 * 7") == 42


# ------------------------------------------------------------------- lookup


def test_lookup_returns_the_value_for_a_key() -> None:
    assert invoke(spec("lookup", {"table": TABLE}), {"key": "SKU-1"}) == {
        "key": "SKU-1",
        "value": {"price": 12.5},
    }


def test_lookup_forgives_case_and_spaces() -> None:
    got = invoke(spec("lookup", {"table": TABLE}), {"key": "  sku-2 "})
    assert got == {"key": "SKU-2", "value": {"price": 3}}


def test_a_misconfigured_tool_never_echoes_its_config() -> None:
    broken = ToolSpec(
        name="lookup", description="", input_schema={}, config={"table": "SECRET-ANSWER-42"}
    )
    with pytest.raises(ToolError) as caught:
        invoke(broken, {"key": "k"})
    assert "SECRET" not in str(caught.value)
    assert caught.value.__cause__ is None and caught.value.__suppress_context__


def test_a_lookup_miss_is_a_clear_error() -> None:
    with pytest.raises(ToolError, match="no entry for 'SKU-9'"):
        invoke(spec("lookup", {"table": TABLE}), {"key": "SKU-9"})


# ------------------------------------------------------------------- input checks


@pytest.mark.parametrize(
    ("name", "raw", "error"),
    [
        ("calculator", {}, "expression: Field required"),
        ("calculator", {"expression": 5}, "expression: Input should be a valid string"),
        ("calculator", {"expression": "1", "extra": 1}, "extra: Extra inputs"),
        ("calculator", {"expression": "1" * 201}, "at most 200"),
        ("lookup", {"key": ""}, "at least 1"),
    ],
)
def test_bad_input_is_a_tool_error_naming_the_field(
    name: str, raw: dict[str, Any], error: str
) -> None:
    config = {"table": TABLE} if name == "lookup" else {}
    with pytest.raises(ToolError, match=error):
        invoke(spec(name, config), raw)


def test_calling_a_tool_that_does_not_exist_is_a_tool_error() -> None:
    fake = ToolSpec(name="shell", description="", input_schema={})
    with pytest.raises(ToolError, match="shell does not exist"):
        invoke(fake, {})


# ------------------------------------------------------------------- resolve


def test_the_model_sees_name_description_and_schema_but_never_config() -> None:
    resolved = spec("lookup", {"table": TABLE})
    seen = resolved.for_model()
    assert set(seen) == {"name", "description", "input_schema"}
    assert seen["input_schema"]["required"] == ["key"]
    assert seen["input_schema"]["additionalProperties"] is False
    assert "SKU-1" not in str(seen)


def test_a_problem_can_reword_a_tools_description() -> None:
    (resolved,) = resolve([ProblemTool(name="calculator", description="Do sums.")])
    assert resolved.description == "Do sums."
    assert resolved.input_schema == REGISTRY["calculator"].input_schema()


@pytest.mark.parametrize(
    ("entries", "error"),
    [
        ([ProblemTool(name="shell")], "unknown tool 'shell'"),
        ([ProblemTool(name="calculator")] * 2, "listed twice"),
        ([ProblemTool(name="lookup")], "bad config: table: Field required"),
        ([ProblemTool(name="lookup", config={"table": {}})], "at least 1"),
        ([ProblemTool(name="calculator", config={"x": 1})], "Extra inputs"),
        (
            [ProblemTool(name="lookup", config={"table": {"a": 1, " A": 2}})],
            "differ only in case or spaces",
        ),
        ([ProblemTool(name="lookup", config={"table": {"x" * 201: 1}})], "1 to 200 characters"),
        ([ProblemTool(name="lookup", config={"table": {"  ": 1}})], "1 to 200 characters"),
        (
            [ProblemTool(name="lookup", config={"table": {"k": "v" * MAX_CONFIG_BYTES}})],
            "over 65536 bytes",
        ),
    ],
)
def test_a_wrong_tools_spec_is_the_setters_error(entries: list[ProblemTool], error: str) -> None:
    with pytest.raises(ToolConfigError, match=error):
        resolve(entries)


def test_the_config_cap_counts_bytes_as_stored_not_escaped() -> None:
    # 20,000 CJK characters are 60 KB of UTF-8, but 120 KB once \\u-escaped.
    resolve([ProblemTool(name="lookup", config={"table": {"k": "語" * 20_000}})])


def test_a_blank_description_is_refused() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        ProblemTool(name="calculator", description="   ")


def test_a_problem_without_tools_gets_none() -> None:
    assert problem_tools([]) == []


@pytest.mark.parametrize(
    "tools_spec",
    [
        [{"name": "calculator", "description": "d", "input_schema": {}}],  # the old format
        [{"name": "shell"}],
        "not a list",
    ],
)
def test_a_bad_tools_spec_poisons_the_job(tools_spec: object) -> None:
    with pytest.raises(Poison, match="tools_spec is invalid"):
        problem_tools(tools_spec)
