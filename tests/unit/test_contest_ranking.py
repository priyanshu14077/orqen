"""ICPC ranking in `orqen_gateway.contests.rank`, on hand-built standings rows."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from orqen_gateway.contests import ContestProblem, Entry, rank

START = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
A, B = uuid4(), uuid4()
PROBLEMS = [
    ContestProblem(label="A", ordinal=1, problem_id=A, title="Alpha"),
    ContestProblem(label="B", ordinal=2, problem_id=B, title="Beta"),
]


def entry(
    user: UUID,
    handle: str,
    problem: UUID,
    *,
    minute: float | None = None,
    rejected: int = 0,
    submits: int | None = None,
    best: float | None = None,
) -> Entry:
    accepted = START + timedelta(minutes=minute) if minute is not None else None
    return Entry(
        user_id=user,
        handle=handle,
        problem_id=problem,
        submits=submits if submits is not None else rejected + (accepted is not None),
        rejected_before_accept=rejected,
        best_score=best if best is not None else (100.0 if accepted else 0.0),
        accepted_at=accepted,
    )


def test_more_solved_ranks_first_then_lower_penalty() -> None:
    ann, bo, cy = uuid4(), uuid4(), uuid4()
    rows = rank(
        PROBLEMS,
        [
            entry(ann, "ann", A, minute=30, rejected=2),  # 30 + 2 * 20 = 70
            entry(bo, "bo", A, minute=50),
            entry(bo, "bo", B, minute=60),  # 2 solved, 110
            entry(cy, "cy", A, minute=20),  # 20
            entry(cy, "cy", B, rejected=3),  # unsolved: its rejects cost nothing
        ],
        START,
        20,
        me=cy,
    )
    assert [(r.rank, r.handle, r.solved, r.penalty, r.you) for r in rows] == [
        (1, "bo", 2, 110, False),
        (2, "cy", 1, 20, True),
        (3, "ann", 1, 70, False),
    ]
    cy_b = rows[1].cells[1]
    assert (cy_b.label, cy_b.accepted, cy_b.accepted_minute, cy_b.submits, cy_b.rejected) == (
        "B",
        False,
        None,
        3,
        3,
    )


def test_minutes_are_whole_and_untouched_problems_are_empty_cells() -> None:
    ann = uuid4()
    [row] = rank(PROBLEMS, [entry(ann, "ann", B, minute=12.9)], START, 20, me=uuid4())
    assert row.penalty == 12
    assert [c.model_dump() for c in row.cells] == [
        {
            "label": "A",
            "best_score": None,
            "submits": 0,
            "rejected": 0,
            "accepted": False,
            "accepted_minute": None,
        },
        {
            "label": "B",
            "best_score": 100.0,
            "submits": 1,
            "rejected": 0,
            "accepted": True,
            "accepted_minute": 12,
        },
    ]


def test_ties_share_a_rank_and_list_by_handle() -> None:
    zed, amy, kim = uuid4(), uuid4(), uuid4()
    rows = rank(
        PROBLEMS,
        [
            entry(zed, "zed", A, minute=40),
            entry(amy, "amy", A, minute=20, rejected=1),
            entry(kim, "kim", A, best=60.0, rejected=1),
        ],
        START,
        20,
        me=uuid4(),
    )
    assert [(r.rank, r.handle) for r in rows] == [(1, "amy"), (1, "zed"), (3, "kim")]
