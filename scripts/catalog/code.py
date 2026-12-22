"""Code: agent programs (`solve(task, llm, tools)`) running in the sandbox."""

from scripts.catalog import Case, ProblemSpec

RATE_WINDOW = ProblemSpec(
    slug="rate-window",
    title="Sliding Window Limiter",
    category="code",
    difficulty="easy",
    skills=("python", "state-machine"),
    kinds=("code",),
    statement="""\
Implement `solve(task, llm, tools)` in Python to evaluate a stream of API requests under a
sliding-window rate limit.

Input: `{"limit": int, "window_s": int, "timestamps": list[int]}` (sorted non-decreasing
epoch seconds).

Each request at `t` is **allowed** if fewer than `limit` previously **allowed** requests
occurred strictly within `(t - window_s, t]` (i.e. `prev > t - window_s`).

Return `{"allowed": list[bool], "accepted": int, "rejected": int}`.
""",
    gates=[
        {
            "type": "json_schema",
            "schema": {"type": "object", "required": ["allowed", "accepted", "rejected"]},
        },
        {"type": "json_fields", "fields": ["allowed", "accepted", "rejected"]},
    ],
    cases=[
        Case(
            {"limit": 2, "window_s": 10, "timestamps": [1, 2, 5, 11, 12, 13]},
            {"allowed": [True, True, False, True, True, False], "accepted": 4, "rejected": 2},
            sample=True,
        ),
        Case(
            {"limit": 1, "window_s": 5, "timestamps": [0, 4, 5, 10]},
            {"allowed": [True, False, True, True], "accepted": 3, "rejected": 1},
            sample=True,
        ),
        Case(
            {"limit": 3, "window_s": 60, "timestamps": [10, 20, 30, 40, 70, 71]},
            {"allowed": [True, True, True, False, True, False], "accepted": 4, "rejected": 2},
        ),
        Case(
            {"limit": 2, "window_s": 1, "timestamps": [5, 5, 5, 6, 6]},
            {"allowed": [True, True, False, True, True], "accepted": 4, "rejected": 1},
        ),
    ],
)

PROBLEMS = [RATE_WINDOW]
