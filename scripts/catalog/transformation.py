"""Transformation: normalize, convert and reformat data into a canonical shape."""

from scripts.catalog import Case, ProblemSpec

DATE_NORMALIZER = ProblemSpec(
    slug="date-normalizer",
    title="Date Normalizer",
    category="transformation",
    difficulty="easy",
    skills=("dates", "relative-time"),
    statement="""\
Resolve date mentions against `today`. Return `{"dates": [...]}` with one ISO 8601
date (`YYYY-MM-DD`) per mention, in the order given.

- Weeks run Monday to Sunday. "this Friday" is the Friday of today's week, even if it
  has passed; "next Friday" is the first Friday strictly after today.
- A month and day with no year is the first such date on or after today.
- Numeric dates are day first: `12/04` is 12 April.
""",
    gates=[
        {"type": "json_schema", "schema": {"type": "object", "required": ["dates"]}},
        {"type": "json_fields", "fields": ["dates"]},
    ],
    cases=[
        Case(
            {"today": "2026-03-10", "mentions": ["tomorrow", "next Friday", "in 3 weeks"]},
            {"dates": ["2026-03-11", "2026-03-13", "2026-03-31"]},
            sample=True,
        ),
        Case(
            {"today": "2026-03-10", "mentions": ["March 25th", "this Sunday", "yesterday"]},
            {"dates": ["2026-03-25", "2026-03-15", "2026-03-09"]},
            sample=True,
        ),
        Case(
            {"today": "2026-12-30", "mentions": ["tomorrow", "in 10 days", "next Monday"]},
            {"dates": ["2026-12-31", "2027-01-09", "2027-01-04"]},
            sample=True,
        ),
        Case(
            {"today": "2026-12-30", "mentions": ["this Friday", "Jan 2", "the day after tomorrow"]},
            {"dates": ["2027-01-01", "2027-01-02", "2027-01-01"]},
        ),
        Case(
            {"today": "2028-02-27", "mentions": ["in 2 days", "next Saturday", "2 weeks ago"]},
            {"dates": ["2028-02-29", "2028-03-04", "2028-02-13"]},
        ),
        Case(
            {"today": "2028-02-27", "mentions": ["this Monday", "next Sunday"]},
            {"dates": ["2028-02-21", "2028-03-05"]},
        ),
        Case(
            {"today": "2026-03-10", "mentions": ["next Tuesday", "this Monday", "12/04"]},
            {"dates": ["2026-03-17", "2026-03-09", "2026-04-12"]},
        ),
        Case(
            {"today": "2026-03-10", "mentions": ["Christmas Day", "New Year's Eve", "March 1"]},
            {"dates": ["2026-12-25", "2026-12-31", "2027-03-01"]},
        ),
    ],
)

UNIT_NORMALIZER = ProblemSpec(
    slug="unit-normalizer",
    title="Unit Normalizer",
    category="transformation",
    difficulty="medium",
    skills=("units", "arithmetic"),
    statement="""\
Convert a quantity to its canonical unit. Return `{"value": number, "unit": string}`
where `unit` is `m` for length, `kg` for mass, `s` for time, `l` for volume and `C`
(degrees Celsius) for temperature. Imperial and customary units are US units:
1 in = 0.0254 m, 1 ft = 12 in, 1 lb = 0.45359237 kg, 1 lb = 16 oz, 1 stone = 14 lb, 1 US cup = 0.2365882365 l,
1 US gallon = 3.785411784 l, 1 mile = 1609.344 m. Values within 0.5% pass.
""",
    gates=[
        {"type": "json_schema", "schema": {"type": "object", "required": ["value", "unit"]}},
        {"type": "json_fields", "fields": ["unit"]},
        {"type": "numeric_tolerance", "field": "value", "rel_tol": 0.005},
    ],
    cases=[
        Case({"quantity": "5 ft 11 in"}, {"value": 1.8034, "unit": "m"}, sample=True),
        Case({"quantity": "2 lb 4 oz"}, {"value": 1.0206, "unit": "kg"}, sample=True),
        Case({"quantity": "1.5 hours"}, {"value": 5400, "unit": "s"}, sample=True),
        Case({"quantity": "98.6 °F"}, {"value": 37.0, "unit": "C"}),
        Case({"quantity": "3 cups"}, {"value": 0.7098, "unit": "l"}),
        Case({"quantity": "26.2 miles"}, {"value": 42164.81, "unit": "m"}),
        Case({"quantity": "1 stone 3 lb"}, {"value": 7.7111, "unit": "kg"}),
        Case({"quantity": "45 minutes 30 seconds"}, {"value": 2730, "unit": "s"}),
        Case({"quantity": "2 gallons"}, {"value": 7.5708, "unit": "l"}),
    ],
)

PROBLEMS = [DATE_NORMALIZER, UNIT_NORMALIZER]
