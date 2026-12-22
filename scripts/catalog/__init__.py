"""The problem catalog the seed loads into the platform tenant.

Each problem names one category from `authoring.categories` (migration 0007), a
difficulty and a few skill tags. Every problem here is graded by deterministic gates
alone, because the LLM judge (M6) and tool calls are not available yet.

Each category has its own module. `tests/unit/test_catalog.py` checks every problem
against the rules the database and the grader enforce, and re-derives the computed
answers (dates, totals, meeting slots) with reference solvers.
"""

from dataclasses import dataclass, field
from typing import Any, Literal

Difficulty = Literal["easy", "medium", "hard"]

MODEL = "claude-haiku-4-5"


@dataclass(frozen=True)
class Case:
    input: dict[str, Any]
    expected: dict[str, Any]
    sample: bool = False


@dataclass(frozen=True)
class Limits:
    time_limit_ms: int
    token_budget_per_test: int
    max_steps: int
    mem_limit_mb: int = 256


LIMITS: dict[Difficulty, Limits] = {
    "easy": Limits(time_limit_ms=30_000, token_budget_per_test=4_000, max_steps=4),
    "medium": Limits(time_limit_ms=60_000, token_budget_per_test=8_000, max_steps=6),
    "hard": Limits(time_limit_ms=90_000, token_budget_per_test=12_000, max_steps=8),
}


@dataclass(frozen=True)
class ProblemSpec:
    slug: str
    title: str
    category: str
    difficulty: Difficulty
    skills: tuple[str, ...]
    statement: str
    gates: list[dict[str, Any]]
    cases: list[Case]
    models: tuple[str, ...] = (MODEL,)
    limits: Limits | None = None
    pass_threshold: float = 1.0
    kinds: tuple[str, ...] = ("prompt", "code")
    tools_spec: list[dict[str, Any]] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def effective_limits(self) -> Limits:
        return self.limits or LIMITS[self.difficulty]

    @property
    def rule(self) -> dict[str, Any]:
        return {
            "grading": {"gates": self.gates, "judge": None, "pass_threshold": self.pass_threshold}
        }


def _all() -> list[ProblemSpec]:
    from scripts.catalog import (
        classification,
        code,
        extraction,
        reasoning,
        safety,
        tool_use,
        transformation,
    )

    return [
        *extraction.PROBLEMS,
        *classification.PROBLEMS,
        *transformation.PROBLEMS,
        *reasoning.PROBLEMS,
        *safety.PROBLEMS,
        *tool_use.PROBLEMS,
        *code.PROBLEMS,
    ]


CATALOG: list[ProblemSpec] = _all()
