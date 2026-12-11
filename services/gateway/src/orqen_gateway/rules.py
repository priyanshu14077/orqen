"""Eval-rule versions: list, save, calibrate, activate. Setters and admins only; every
query runs as the caller's role, so a setter reaches only the problems they author.

    GET  /v1/problems/{id}/rules                         versions, newest first
    POST /v1/problems/{id}/rules                         save a new draft version
    POST /v1/problems/{id}/rules/{version}/calibrate     measure agreement
    POST /v1/problems/{id}/rules/{version}/activate      make it the active rule

A saved version never changes. Editing a rule saves version N+1 as a draft.

Calibration, for deterministic rules: the rule is run against every test case of the
problem with two kinds of answer whose right verdict is known. The test's own expected
output must PASS; three canaries built from it (an empty object, plain text, and the
answer with every field wrong) must FAIL. Agreement is the share of those verdicts the
rule gets right. A rule that fails a reference answer would mark correct agents wrong;
one that passes a canary would reward garbage. A version can be activated only with a
fresh agreement of at least `THRESHOLD`. Rules with an LLM judge wait for M6.
"""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from orqen_core.grading import UnsupportedRule, check, grade
from orqen_core.models import Verdict
from orqen_gateway.deps import AsMember

router = APIRouter(prefix="/v1/problems/{problem_id}/rules")

THRESHOLD = 0.9
GATE_TYPES = ("json_schema", "json_fields", "numeric_tolerance", "set_equal")


class Gate(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Literal["json_schema", "json_fields", "numeric_tolerance", "set_equal"]


class Grading(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gates: list[Gate] = Field(min_length=1, max_length=20)
    judge: None = None
    pass_threshold: float = Field(default=1.0, gt=0, le=1)

    @field_validator("judge", mode="before")
    @classmethod
    def no_judge_yet(cls, v: Any) -> None:
        if v is not None:
            raise ValueError("rules with an LLM judge arrive with M6; use gates only")
        return None


class RuleSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    grading: Grading


class RuleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    spec: RuleSpec
    note: str = Field(default="", max_length=500)


class RuleVersion(BaseModel):
    version: int
    status: Literal["draft", "active", "retired"]
    spec: dict[str, Any]
    note: str
    agreement: float | None
    calibrated_at: datetime | None
    author: str | None
    created_at: datetime


class RulesPage(BaseModel):
    problem_id: UUID
    slug: str
    title: str
    threshold: float
    versions: list[RuleVersion]


class Miss(BaseModel):
    test: int
    answer: Literal["reference", "empty", "text", "all-wrong"]
    expected: Literal["PASS", "FAIL"]
    got: Literal["PASS", "FAIL"]


class Calibration(BaseModel):
    version: int
    agreement: float
    threshold: float
    passed: bool
    n: int
    # first letter: the rule's verdict; second: the right one (p = PASS, f = FAIL)
    confusion: dict[Literal["pp", "pf", "fp", "ff"], int]
    misses: list[Miss]


ProblemId = Annotated[UUID, Path()]
Version = Annotated[int, Path(gt=0)]

VERSION_COLUMNS = """
    r.version, r.status, r.spec, r.note, r.calibration_agreement, r.calibrated_at,
    r.created_at, u.handle AS author
"""


def version_of(row: Any) -> RuleVersion:
    return RuleVersion(
        version=row.version,
        status=row.status,
        spec=row.spec,
        note=row.note,
        agreement=float(row.calibration_agreement)
        if row.calibration_agreement is not None
        else None,
        calibrated_at=row.calibrated_at,
        author=row.author,
        created_at=row.created_at,
    )


async def _problem(c: AsyncConnection, problem_id: UUID) -> Any:
    row = (
        await c.execute(
            text("SELECT id, slug, title FROM authoring.problems WHERE id = :p"),
            {"p": problem_id},
        )
    ).first()
    if row is None:
        raise HTTPException(404, "problem not found")
    return row


async def _versions(c: AsyncConnection, problem_id: UUID) -> list[RuleVersion]:
    rows = await c.execute(
        text(
            f"SELECT {VERSION_COLUMNS} FROM authoring.eval_rules r"
            " LEFT JOIN identity.users u ON u.id = r.created_by"
            " WHERE r.problem_id = :p ORDER BY r.version DESC"
        ),
        {"p": problem_id},
    )
    return [version_of(r) for r in rows]


@router.get("")
async def list_rules(request: Request, problem_id: ProblemId, who: AsMember) -> RulesPage:
    async with who.author_tx(request.app.state.engine) as c:
        p = await _problem(c, problem_id)
        versions = await _versions(c, problem_id)
    if not versions:
        # Contestants can read a problem; only its authors and admins see its rules.
        raise HTTPException(404, "no eval rules you can manage on this problem")
    return RulesPage(
        problem_id=p.id, slug=p.slug, title=p.title, threshold=THRESHOLD, versions=versions
    )


@router.post("", status_code=201)
async def save_rule(
    request: Request, problem_id: ProblemId, body: RuleIn, who: AsMember
) -> RuleVersion:
    spec = body.spec.model_dump(mode="json")
    try:
        for gate in spec["grading"]["gates"]:
            check(gate, {}, {})  # raises on a gate this grader can't run
    except (UnsupportedRule, KeyError, TypeError) as exc:
        raise HTTPException(422, f"the grader can't run this rule: {exc}") from exc
    async with who.author_tx(request.app.state.engine) as c:
        p = await _problem(c, problem_id)
        row = (
            await c.execute(
                text(
                    """
                    WITH saved AS (
                        INSERT INTO authoring.eval_rules
                            (tenant_id, problem_id, version, spec, note, status, created_by)
                        SELECT :t, :p, coalesce(max(version), 0) + 1, CAST(:spec AS jsonb),
                               :note, 'draft', :u
                        FROM authoring.eval_rules WHERE problem_id = :p
                        RETURNING *
                    )
                    SELECT r.version, r.status, r.spec, r.note, r.calibration_agreement,
                           r.calibrated_at, r.created_at,
                           (SELECT handle FROM identity.users WHERE id = :u) AS author
                    FROM saved r
                    """
                ),
                {
                    "t": who.tenant_id,
                    "p": p.id,
                    "spec": RuleSpec.model_validate(spec).model_dump_json(),
                    "note": body.note,
                    "u": who.user_id,
                },
            )
        ).one()
    return version_of(row)


def _canaries(expected: Any) -> dict[str, Any]:
    def wrong(v: Any) -> Any:
        if isinstance(v, bool):
            return not v
        if isinstance(v, int | float):
            return v + 1000
        if isinstance(v, list):
            return ["wrong"] if v != ["wrong"] else []
        if v is None:
            return "wrong"
        return "wrong" if v != "wrong" else "right"

    answers: dict[str, Any] = {"empty": {}, "text": "I could not produce JSON."}
    if isinstance(expected, dict) and expected:
        answers["all-wrong"] = {k: wrong(v) for k, v in expected.items()}
    return answers


@router.post("/{version}/calibrate")
async def calibrate(
    request: Request, problem_id: ProblemId, version: Version, who: AsMember
) -> Calibration:
    async with who.author_tx(request.app.state.engine) as c:
        rule = (
            await c.execute(
                text(
                    "SELECT id, spec FROM authoring.eval_rules"
                    " WHERE problem_id = :p AND version = :v"
                ),
                {"p": problem_id, "v": version},
            )
        ).first()
        if rule is None:
            raise HTTPException(404, "rule version not found")
        tests = (
            await c.execute(
                text(
                    "SELECT ordinal, expected FROM authoring.test_cases"
                    " WHERE problem_id = :p ORDER BY ordinal"
                ),
                {"p": problem_id},
            )
        ).all()
        if not tests:
            raise HTTPException(409, "the problem has no test cases to calibrate against")

        confusion = {"pp": 0, "pf": 0, "fp": 0, "ff": 0}
        misses: list[Miss] = []
        try:
            for t in tests:
                cases = [("reference", t.expected, "PASS")] + [
                    (name, answer, "FAIL") for name, answer in _canaries(t.expected).items()
                ]
                for name, answer, right in cases:
                    got = (
                        "PASS"
                        if grade(rule.spec, answer, t.expected).verdict is Verdict.PASS
                        else "FAIL"
                    )
                    confusion[
                        ("p" if got == "PASS" else "f") + ("p" if right == "PASS" else "f")
                    ] += 1
                    if got != right and len(misses) < 20:
                        misses.append(Miss(test=t.ordinal, answer=name, expected=right, got=got))
        except UnsupportedRule as exc:
            raise HTTPException(422, f"the grader can't run this rule: {exc}") from exc

        n = sum(confusion.values())
        agreement = round((confusion["pp"] + confusion["ff"]) / n, 3)
        await c.execute(
            text(
                "UPDATE authoring.eval_rules SET calibration_agreement = :a,"
                " calibrated_at = now() WHERE id = :id"
            ),
            {"a": agreement, "id": rule.id},
        )
    return Calibration(
        version=version,
        agreement=agreement,
        threshold=THRESHOLD,
        passed=agreement >= THRESHOLD,
        n=n,
        confusion=confusion,
        misses=misses,
    )


@router.post("/{version}/activate")
async def activate(
    request: Request, problem_id: ProblemId, version: Version, who: AsMember
) -> RulesPage:
    async with who.author_tx(request.app.state.engine) as c:
        p = await _problem(c, problem_id)
        rule = (
            await c.execute(
                text(
                    "SELECT id, status, calibration_agreement FROM authoring.eval_rules"
                    " WHERE problem_id = :p AND version = :v FOR UPDATE"
                ),
                {"p": problem_id, "v": version},
            )
        ).first()
        if rule is None:
            raise HTTPException(404, "rule version not found")
        if rule.status == "active":
            raise HTTPException(409, f"v{version} is already active")
        if rule.status == "retired":
            raise HTTPException(409, f"v{version} is retired; save it again as a new version")
        if rule.calibration_agreement is None:
            raise HTTPException(409, f"calibrate v{version} before activating it")
        if float(rule.calibration_agreement) < THRESHOLD:
            raise HTTPException(
                409,
                f"v{version} agrees {float(rule.calibration_agreement):.0%} of the time;"
                f" activation needs {THRESHOLD:.0%}",
            )
        # Retire first: at most one active rule per problem is a unique index.
        await c.execute(
            text(
                "UPDATE authoring.eval_rules SET status = 'retired'"
                " WHERE problem_id = :p AND status = 'active'"
            ),
            {"p": problem_id},
        )
        await c.execute(
            text("UPDATE authoring.eval_rules SET status = 'active' WHERE id = :id"),
            {"id": rule.id},
        )
        versions = await _versions(c, problem_id)
    return RulesPage(
        problem_id=p.id, slug=p.slug, title=p.title, threshold=THRESHOLD, versions=versions
    )
