"""The tools an agent may call, and the one registry that defines them.

A problem lists the tools it offers in `authoring.problems.tools_spec`, one
`ProblemTool` per entry: a registered name, an optional description that replaces the
default, and a `config` with the problem's own data (a lookup table, say). The
registry owns each tool's input schema and handler, so a problem can't change what
the handler accepts.

`resolve` turns a problem's entries into the `ToolSpec`s the executor puts in the
task; the model sees name, description and input schema, never `config`. `invoke`
validates one call's input and runs the handler. Both raise errors a contestant or
setter can act on:

    ToolConfigError  the problem's tools_spec is wrong (the setter's fault)
    ToolError        the call is wrong: bad input, a lookup miss, a bad expression
                     (sent back to the model as an error result it can recover from)

Every tool here is pure Python with bounded work, so it can't hang or exhaust the
sandbox. The loop still runs each call under the tool's `timeout_s`.
"""

import ast
import json
import math
import operator
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, ValidationError, model_validator

from orqen_harness.adapter import ToolSpec

MAX_CONFIG_BYTES = 64 * 1024
# Longest text a tool accepts as input, and so the longest lookup key worth storing.
MAX_INPUT_CHARS = 200


class ToolError(Exception):
    """The call can't be answered; the message goes back to the model."""


class ToolConfigError(Exception):
    """The problem's tools_spec names an unknown tool or gives it a bad config."""


class ProblemTool(BaseModel):
    """One entry of a problem's `tools_spec`."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str
    description: str | None = Field(default=None, min_length=1, max_length=1000)
    config: dict[str, Any] = {}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


@dataclass(frozen=True)
class ToolDef:
    name: str
    description: str
    input: type[BaseModel]
    config: type[BaseModel]
    handler: Callable[[Any, Any], Any]
    timeout_s: float = 2.0

    def input_schema(self) -> dict[str, Any]:
        schema = self.input.model_json_schema()
        schema.pop("title", None)
        return schema


# ------------------------------------------------------------------- calculator


class CalculatorInput(_Strict):
    expression: str = Field(
        min_length=1,
        max_length=MAX_INPUT_CHARS,
        description="Arithmetic using numbers, + - * / // % ** and parentheses.",
    )


class NoConfig(_Strict):
    pass


# The input's length bounds the work: 200 characters can't nest deeply enough to
# reach Python's recursion limit, and each step's result is size-checked.
MAX_EXPONENT = 64
MAX_INT_BITS = 1024

_BINARY: dict[type[ast.operator], Callable[[Any, Any], Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY: dict[type[ast.unaryop], Callable[[Any], Any]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def _checked(value: Any) -> int | float:
    if isinstance(value, int):
        if value.bit_length() > MAX_INT_BITS:
            raise ToolError("the result is too large")
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ToolError("the result is too large or not a number")
        return value
    # e.g. (-8) ** 0.5 is complex
    raise ToolError("the result is not a real number")


def _evaluate(node: ast.AST) -> int | float:
    match node:
        case ast.Constant(value=bool()):
            raise ToolError("only numbers are allowed")
        case ast.Constant(value=int() | float() as value):
            return _checked(value)
        case ast.UnaryOp(op=op, operand=operand) if type(op) in _UNARY:
            return _checked(_UNARY[type(op)](_evaluate(operand)))
        case ast.BinOp(left=left, op=op, right=right) if type(op) in _BINARY:
            a, b = _evaluate(left), _evaluate(right)
            if isinstance(op, ast.Pow) and abs(b) > MAX_EXPONENT:
                raise ToolError(f"exponents are limited to ±{MAX_EXPONENT}")
            try:
                return _checked(_BINARY[type(op)](a, b))
            except ZeroDivisionError as exc:
                raise ToolError("division by zero") from exc
            except OverflowError as exc:
                raise ToolError("the result is too large") from exc
        case _:
            raise ToolError(
                f"{type(node).__name__} is not allowed; use numbers and + - * / // % **"
            )


def calculate(expression: str) -> int | float:
    """Evaluate arithmetic by walking its syntax tree. Never `eval`."""
    if len(expression) > MAX_INPUT_CHARS:
        raise ToolError(f"the expression is over {MAX_INPUT_CHARS} characters")
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise ToolError(f"not a valid expression: {exc.msg}") from exc
    return _evaluate(tree.body)


def _calculator(args: CalculatorInput, _config: NoConfig) -> dict[str, Any]:
    return {"result": calculate(args.expression)}


CALCULATOR = ToolDef(
    name="calculator",
    description="Evaluate an arithmetic expression exactly and return its result.",
    input=CalculatorInput,
    config=NoConfig,
    handler=_calculator,
)


# ------------------------------------------------------------------- lookup


class LookupInput(_Strict):
    key: str = Field(min_length=1, max_length=MAX_INPUT_CHARS, description="The key to look up.")


def _normal(key: str) -> str:
    return key.strip().casefold()


class LookupConfig(_Strict):
    table: dict[str, Any] = Field(min_length=1)
    # Normalised key -> the key as the setter wrote it. Keys differing only in case or
    # surrounding spaces are refused, so every lookup has exactly one answer whatever
    # order jsonb stores the keys in.
    _index: dict[str, str] = PrivateAttr(default_factory=dict)

    @model_validator(mode="after")
    def _one_entry_per_key(self) -> "LookupConfig":
        for key in self.table:
            if not key.strip() or len(key) > MAX_INPUT_CHARS:
                raise ValueError(f"keys must be 1 to {MAX_INPUT_CHARS} characters")
            if (seen := self._index.setdefault(_normal(key), key)) != key:
                raise ValueError(f"keys {seen!r} and {key!r} differ only in case or spaces")
        return self


def _lookup(args: LookupInput, config: LookupConfig) -> dict[str, Any]:
    key = config._index.get(_normal(args.key))
    if key is None:
        raise ToolError(f"no entry for {args.key!r}")
    return {"key": key, "value": config.table[key]}


LOOKUP = ToolDef(
    name="lookup",
    description="Look up a key in this problem's reference table and return its value.",
    input=LookupInput,
    config=LookupConfig,
    handler=_lookup,
)


REGISTRY: dict[str, ToolDef] = {t.name: t for t in (CALCULATOR, LOOKUP)}


# ------------------------------------------------------------------- resolve and invoke


def resolve(entries: list[ProblemTool]) -> list[ToolSpec]:
    """A problem's tools as the specs a task carries. Raises ToolConfigError."""
    specs: list[ToolSpec] = []
    seen: set[str] = set()
    for entry in entries:
        tool = REGISTRY.get(entry.name)
        if tool is None:
            raise ToolConfigError(f"unknown tool {entry.name!r}; known: {sorted(REGISTRY)}")
        if entry.name in seen:
            raise ToolConfigError(f"tool {entry.name!r} is listed twice")
        seen.add(entry.name)
        size = len(json.dumps(entry.config, ensure_ascii=False, separators=(",", ":")).encode())
        if size > MAX_CONFIG_BYTES:
            raise ToolConfigError(f"tool {entry.name!r}: config is over {MAX_CONFIG_BYTES} bytes")
        try:
            tool.config.model_validate(entry.config)
        except ValidationError as exc:
            raise ToolConfigError(f"tool {entry.name!r}: bad config: {_first(exc)}") from exc
        specs.append(
            ToolSpec(
                name=tool.name,
                description=entry.description or tool.description,
                input_schema=tool.input_schema(),
                config=entry.config,
            )
        )
    return specs


def invoke(spec: ToolSpec, raw_input: dict[str, Any]) -> Any:
    """Validate one call's input and run the tool. Raises ToolError."""
    tool = REGISTRY.get(spec.name)
    if tool is None:
        raise ToolError(f"{spec.name} does not exist")
    try:
        args = tool.input.model_validate(raw_input)
    except ValidationError as exc:
        raise ToolError(f"invalid input: {_first(exc)}") from exc
    try:
        config = tool.config.model_validate(spec.config)
    except ValidationError:
        # Never echo the config: it is the problem's data, and this text reaches the model.
        raise ToolError(f"{spec.name} is misconfigured for this problem") from None
    return tool.handler(args, config)


def timeout_for(name: str) -> float:
    """Timeout in seconds for a registered tool, defaulting to 2.0s."""
    tool = REGISTRY.get(name)
    return tool.timeout_s if tool is not None else 2.0


def single_input_field(spec: ToolSpec) -> str | None:
    """Return the sole input property name when a tool accepts a single argument."""
    props = spec.input_schema.get("properties")
    if isinstance(props, dict) and len(props) == 1:
        key = next(iter(props))
        return key if isinstance(key, str) else None
    return None


def _first(exc: ValidationError) -> str:
    err = exc.errors()[0]
    where = ".".join(str(p) for p in err["loc"]) or "input"
    more = f" (and {exc.error_count() - 1} more)" if exc.error_count() > 1 else ""
    return f"{where}: {err['msg']}{more}"
