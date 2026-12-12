"""Contest reads. Each query runs as the caller's role, so row-level security decides what
comes back: contestants see published contests of their tenant, a contest's problems
only once it has started, and standings only once it has started.

    GET /v1/contests                       published contests, newest first
    GET /v1/contests/{id}                  one contest and its problems
    GET /v1/contests/{id}/standings        ICPC-style standings by handle

The grader keeps `competition.contest_standings` current (one row per contest, user and
problem). Ranking happens here, in `rank`, because it needs every row of the contest at
once and is cheap at contest sizes.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from orqen_gateway.deps import AsMember

router = APIRouter(prefix="/v1/contests")

Phase = Literal["upcoming", "running", "ended"]


class ContestSummary(BaseModel):
    contest_id: UUID
    slug: str
    title: str
    starts_at: datetime
    ends_at: datetime
    phase: Phase
    problems: int


class ContestProblem(BaseModel):
    label: str
    ordinal: int
    problem_id: UUID
    title: str


class Contest(BaseModel):
    contest_id: UUID
    slug: str
    title: str
    description_md: str
    starts_at: datetime
    ends_at: datetime
    phase: Phase
    penalty_minutes: int
    max_submits_per_problem: int | None
    problems: list[ContestProblem]
    server_now: datetime


class StandingCell(BaseModel):
    label: str
    best_score: float | None
    submits: int
    rejected: int
    accepted: bool
    accepted_minute: int | None


class StandingRow(BaseModel):
    rank: int
    handle: str
    you: bool
    solved: int
    penalty: int
    cells: list[StandingCell]


class Standings(BaseModel):
    contest_id: UUID
    phase: Phase
    starts_at: datetime
    ends_at: datetime
    penalty_minutes: int
    server_now: datetime
    problems: list[ContestProblem]
    rows: list[StandingRow]


PHASE = """
    CASE WHEN now() < c.starts_at THEN 'upcoming'
         WHEN now() < c.ends_at THEN 'running'
         ELSE 'ended' END AS phase
"""


@router.get("")
async def list_contests(request: Request, who: AsMember) -> list[ContestSummary]:
    """Published contests the caller can see. An upcoming contest counts 0 problems for a
    contestant, because its problems stay hidden until it starts."""
    async with who.tx(request.app.state.engine) as c:
        rows = (
            await c.execute(
                text(
                    f"""
                    SELECT c.id, c.slug, c.title, c.starts_at, c.ends_at, {PHASE},
                           (SELECT count(*) FROM competition.contest_problems cp
                            WHERE cp.contest_id = c.id) AS problems
                    FROM competition.contests c
                    WHERE c.visibility = 'published'
                    ORDER BY c.starts_at DESC, c.slug
                    """
                )
            )
        ).all()
    return [
        ContestSummary(
            contest_id=r.id,
            slug=r.slug,
            title=r.title,
            starts_at=r.starts_at,
            ends_at=r.ends_at,
            phase=r.phase,
            problems=r.problems,
        )
        for r in rows
    ]


async def read_contest(c: AsyncConnection, contest_id: UUID) -> Any:
    row = (
        await c.execute(
            text(
                f"""
                SELECT c.id, c.slug, c.title, c.description_md, c.starts_at, c.ends_at,
                       c.penalty_minutes, c.max_submits_per_problem, {PHASE},
                       now() AS server_now
                FROM competition.contests c WHERE c.id = :c
                """
            ),
            {"c": contest_id},
        )
    ).first()
    if row is None:
        raise HTTPException(404, "contest not found")
    return row


async def read_problems(c: AsyncConnection, contest_id: UUID) -> list[ContestProblem]:
    rows = (
        await c.execute(
            text(
                """
                SELECT cp.label, cp.ordinal, cp.problem_id, p.title
                FROM competition.contest_problems cp
                JOIN authoring.problems p ON p.id = cp.problem_id
                WHERE cp.contest_id = :c
                ORDER BY cp.ordinal
                """
            ),
            {"c": contest_id},
        )
    ).all()
    return [
        ContestProblem(label=r.label, ordinal=r.ordinal, problem_id=r.problem_id, title=r.title)
        for r in rows
    ]


@router.get("/{contest_id}")
async def get_contest(request: Request, contest_id: UUID, who: AsMember) -> Contest:
    async with who.tx(request.app.state.engine) as c:
        row = await read_contest(c, contest_id)
        problems = await read_problems(c, contest_id)
    return Contest(
        contest_id=row.id,
        slug=row.slug,
        title=row.title,
        description_md=row.description_md,
        starts_at=row.starts_at,
        ends_at=row.ends_at,
        phase=row.phase,
        penalty_minutes=row.penalty_minutes,
        max_submits_per_problem=row.max_submits_per_problem,
        problems=problems,
        server_now=row.server_now,
    )


@dataclass(frozen=True)
class Entry:
    """One `contest_standings` row, with the handle in place of the user's email."""

    user_id: UUID
    handle: str
    problem_id: UUID
    submits: int
    rejected_before_accept: int
    best_score: float | None
    accepted_at: datetime | None


def rank(
    problems: Sequence[ContestProblem],
    entries: Sequence[Entry],
    starts_at: datetime,
    penalty_minutes: int,
    me: UUID,
) -> list[StandingRow]:
    """ICPC ranking: most problems accepted first, then the lowest penalty. A problem's
    penalty is the whole minutes from the start to its accepted submit, plus
    `penalty_minutes` for each rejected submit before it; unsolved problems cost nothing.
    Users tied on both share a rank, and are listed by handle."""
    by_user: dict[UUID, dict[UUID, Entry]] = {}
    for entry in entries:
        by_user.setdefault(entry.user_id, {})[entry.problem_id] = entry
    rows: list[StandingRow] = []
    for user_id, cells_by_problem in by_user.items():
        cells: list[StandingCell] = []
        solved = penalty = 0
        for p in problems:
            e = cells_by_problem.get(p.problem_id)
            if e is None:
                cells.append(
                    StandingCell(
                        label=p.label,
                        best_score=None,
                        submits=0,
                        rejected=0,
                        accepted=False,
                        accepted_minute=None,
                    )
                )
                continue
            minute = (
                int((e.accepted_at - starts_at).total_seconds() // 60)
                if e.accepted_at is not None
                else None
            )
            if minute is not None:
                solved += 1
                penalty += minute + e.rejected_before_accept * penalty_minutes
            cells.append(
                StandingCell(
                    label=p.label,
                    best_score=e.best_score,
                    submits=e.submits,
                    rejected=e.rejected_before_accept,
                    accepted=minute is not None,
                    accepted_minute=minute,
                )
            )
        handle = next(iter(cells_by_problem.values())).handle
        rows.append(
            StandingRow(
                rank=0,
                handle=handle,
                you=user_id == me,
                solved=solved,
                penalty=penalty,
                cells=cells,
            )
        )
    rows.sort(key=lambda r: (-r.solved, r.penalty, r.handle))
    for i, r in enumerate(rows):
        prev = rows[i - 1] if i else None
        tied = prev is not None and (prev.solved, prev.penalty) == (r.solved, r.penalty)
        r.rank = prev.rank if tied and prev is not None else i + 1
    return rows


@router.get("/{contest_id}/standings")
async def contest_standings(request: Request, contest_id: UUID, who: AsMember) -> Standings:
    async with who.tx(request.app.state.engine) as c:
        contest = await read_contest(c, contest_id)
        problems = await read_problems(c, contest_id)
        found = (
            await c.execute(
                text(
                    """
                    SELECT st.user_id, u.handle, st.problem_id, st.submits,
                           st.rejected_before_accept, st.best_score, st.accepted_at
                    FROM competition.contest_standings st
                    JOIN identity.users u ON u.id = st.user_id
                    WHERE st.contest_id = :c
                    """
                ),
                {"c": contest_id},
            )
        ).all()
    entries = [
        Entry(
            user_id=r.user_id,
            handle=r.handle,
            problem_id=r.problem_id,
            submits=r.submits,
            rejected_before_accept=r.rejected_before_accept,
            best_score=float(r.best_score) if r.best_score is not None else None,
            accepted_at=r.accepted_at,
        )
        for r in found
    ]
    return Standings(
        contest_id=contest.id,
        phase=contest.phase,
        starts_at=contest.starts_at,
        ends_at=contest.ends_at,
        penalty_minutes=contest.penalty_minutes,
        server_now=contest.server_now,
        problems=problems,
        rows=rank(problems, entries, contest.starts_at, contest.penalty_minutes, who.user_id),
    )
