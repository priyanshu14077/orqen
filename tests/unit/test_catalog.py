"""Every catalog problem is consistent with the database's rules and its own grader,
and the computed answers match reference solvers written independently of them."""

import re
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import pytest

from orqen_core.grading import grade
from orqen_core.models import Verdict
from orqen_harness.tools import resolve as resolve_tools
from orqen_workers.executor import TOOLS
from scripts.catalog import CATALOG, ProblemSpec
from scripts.catalog.code import RATE_WINDOW
from scripts.catalog.reasoning import MEETING_SLOT, ORDER_TOTAL
from scripts.catalog.tool_use import CATALOG_PRICES, SKU_QUOTER
from scripts.catalog.transformation import DATE_NORMALIZER

# Mirrors migration 0007; the integration tests check the seeded rows against the table.
CATEGORIES = {
    "extraction",
    "classification",
    "transformation",
    "reasoning",
    "safety",
    "tool-use",
    "generation",
    "code",
}
GRADABLE = {
    "extraction",
    "classification",
    "transformation",
    "reasoning",
    "safety",
    "tool-use",
    "code",
}

ids = [p.slug for p in CATALOG]


def test_slugs_are_unique_and_valid() -> None:
    assert len(set(ids)) == len(ids)
    assert all(re.fullmatch(r"[a-z0-9][a-z0-9-]{1,62}", s) for s in ids)


def test_every_gradable_category_has_problems() -> None:
    assert {p.category for p in CATALOG} == GRADABLE


@pytest.mark.parametrize("p", CATALOG, ids=ids)
def test_problem_shape(p: ProblemSpec) -> None:
    assert p.category in CATEGORIES
    assert 1 <= len(p.skills) <= 8
    assert set(p.kinds) <= {"prompt", "code"} and len(p.kinds) >= 1
    resolve_tools(TOOLS.validate_python(p.tools_spec))
    samples = [c for c in p.cases if c.sample]
    assert 1 <= len(samples) < len(p.cases), "needs samples and hidden tests"


@pytest.mark.parametrize("p", CATALOG, ids=ids)
def test_every_expected_answer_passes_its_own_rule(p: ProblemSpec) -> None:
    for case in p.cases:
        g = grade(p.rule, case.expected, case.expected)
        assert g.verdict is Verdict.PASS, (case.input, g.criteria)


@pytest.mark.parametrize("p", CATALOG, ids=ids)
def test_an_empty_answer_fails(p: ProblemSpec) -> None:
    assert grade(p.rule, {}, p.cases[0].expected).verdict is Verdict.FAIL


# Reference solvers ---------------------------------------------------------------

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


def resolve(today: date, mention: str) -> date:
    m = mention.lower().removeprefix("the ")
    fixed = {"tomorrow": 1, "yesterday": -1, "day after tomorrow": 2}
    if m in fixed:
        return today + timedelta(fixed[m])
    if r := re.fullmatch(r"in (\d+) (day|week)s?", m):
        return today + timedelta(int(r[1]) * (7 if r[2] == "week" else 1))
    if r := re.fullmatch(r"(\d+) (day|week)s? ago", m):
        return today - timedelta(int(r[1]) * (7 if r[2] == "week" else 1))
    if r := re.fullmatch(r"(this|next) (\w+)", m):
        wd = WEEKDAYS.index(r[2])
        if r[1] == "this":
            return today - timedelta(today.weekday()) + timedelta(wd)
        return today + timedelta((wd - today.weekday()) % 7 or 7)
    named = {"christmas day": (12, 25), "new year's eve": (12, 31)}
    if m in named:
        month, day = named[m]
    elif r := re.fullmatch(r"(\d{1,2})/(\d{1,2})", m):
        day, month = int(r[1]), int(r[2])
    elif r := re.fullmatch(r"([a-z]+) (\d{1,2})(?:st|nd|rd|th)?", m):
        month, day = MONTHS.index(r[1][:3]) + 1, int(r[2])
    else:
        raise AssertionError(f"reference solver can't read {mention!r}")
    found = date(today.year, month, day)
    return found if found >= today else date(today.year + 1, month, day)


@pytest.mark.parametrize("case", DATE_NORMALIZER.cases)
def test_date_normalizer_answers(case: Any) -> None:
    today = date.fromisoformat(case.input["today"])
    got = [resolve(today, m).isoformat() for m in case.input["mentions"]]
    assert got == case.expected["dates"]


def cents(x: Decimal) -> Decimal:
    return x.quantize(Decimal("0.01"), ROUND_HALF_UP)


RATES = {"CA": "0.0725", "NY": "0.04", "TX": "0.0625", "OR": "0"}


@pytest.mark.parametrize("case", ORDER_TOTAL.cases)
def test_order_total_answers(case: Any) -> None:
    items, coupon = case.input["items"], case.input["coupon"]
    sub = sum(Decimal(str(i["price"])) * i["qty"] for i in items)
    disc = Decimal(0)
    if coupon == "SAVE10":
        disc = sub * Decimal("0.10")
    elif coupon == "FLAT15" and sub >= 100:
        disc = Decimal(15)
    elif coupon == "BOGO-SOCKS":
        disc = sum(Decimal(str(i["price"])) * (i["qty"] // 2) for i in items if i["sku"] == "socks")
    disc = cents(disc)
    after = sub - disc
    ship = Decimal(0) if after >= 75 else Decimal("7.99")
    tax = cents(after * Decimal(RATES[case.input["region"]]))
    want = {
        "subtotal": sub,
        "discount": disc,
        "shipping": ship,
        "tax": tax,
        "total": cents(after + ship + tax),
    }
    assert {k: float(cents(v)) for k, v in want.items()} == case.expected


def minutes(t: str) -> int:
    h, m = t.split(":")
    return int(h) * 60 + int(m)


@pytest.mark.parametrize("case", MEETING_SLOT.cases)
def test_meeting_slot_answers(case: Any) -> None:
    dur = case.input["duration_min"]
    start, end = (minutes(t) for t in case.input["window"])
    blocks = [(minutes(a), minutes(b)) for v in case.input["busy"].values() for a, b in v]
    found = next(
        (t for t in range(start, end - dur + 1) if all(b <= t or a >= t + dur for a, b in blocks)),
        None,
    )
    want = None if found is None else f"{found // 60:02d}:{found % 60:02d}"
    assert case.expected["start"] == want


@pytest.mark.parametrize("case", SKU_QUOTER.cases)
def test_sku_quoter_answers(case: Any) -> None:
    item = CATALOG_PRICES[case.input["sku"]]
    unit = Decimal(str(item["unit_price"]))
    rate = Decimal(str(item["tax_rate"]))
    qty = Decimal(case.input["qty"])
    disc = Decimal(case.input["discount_pct"]) / Decimal(100)
    sub = cents(unit * qty * (Decimal(1) - disc))
    tax = cents(sub * rate)
    total = cents(sub + tax)
    assert {
        "sku": case.input["sku"],
        "subtotal": float(sub),
        "tax": float(tax),
        "total": float(total),
    } == case.expected


@pytest.mark.parametrize("case", RATE_WINDOW.cases)
def test_rate_window_answers(case: Any) -> None:
    limit = case.input["limit"]
    window = case.input["window_s"]
    accepted_times: list[int] = []
    allowed: list[bool] = []
    for t in case.input["timestamps"]:
        while accepted_times and accepted_times[0] <= t - window:
            accepted_times.pop(0)
        ok = len(accepted_times) < limit
        allowed.append(ok)
        if ok:
            accepted_times.append(t)
    assert {
        "allowed": allowed,
        "accepted": sum(allowed),
        "rejected": len(allowed) - sum(allowed),
    } == case.expected
