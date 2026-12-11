"""Reasoning: multi-step arithmetic, logic and scheduling with one right answer."""

from scripts.catalog import Case, ProblemSpec

ORDER_TOTAL = ProblemSpec(
    slug="order-total",
    title="Order Total",
    category="reasoning",
    difficulty="medium",
    skills=("arithmetic", "business-rules"),
    statement="""\
Price a shopping cart. Return `{"subtotal", "discount", "shipping", "tax", "total"}`,
each a number in dollars rounded to cents (half up).

1. `subtotal` is the sum of `price * qty`.
2. `discount` from the coupon, if any:
   - `SAVE10`: 10% of the subtotal.
   - `FLAT15`: $15 when the subtotal is at least $100, otherwise nothing.
   - `BOGO-SOCKS`: every second unit of SKU `socks` is free.
3. `shipping` is $7.99, or free when `subtotal - discount` is at least $75.
4. `tax` is the region's rate on `subtotal - discount` (not on shipping):
   CA 7.25%, NY 4%, TX 6.25%, OR 0%.
5. `total` is `subtotal - discount + shipping + tax`.

Each of the five numbers is checked separately, to within one cent.
""",
    gates=[
        {
            "type": "json_schema",
            "schema": {
                "type": "object",
                "required": ["subtotal", "discount", "shipping", "tax", "total"],
            },
        },
        *(
            {"type": "numeric_tolerance", "field": f, "abs_tol": 0.01}
            for f in ("subtotal", "discount", "shipping", "tax", "total")
        ),
    ],
    cases=[
        Case(
            {
                "items": [
                    {"sku": "mug", "price": 12.5, "qty": 2},
                    {"sku": "tee", "price": 24, "qty": 1},
                ],
                "coupon": None,
                "region": "CA",
            },
            {"subtotal": 49.0, "discount": 0.0, "shipping": 7.99, "tax": 3.55, "total": 60.54},
            sample=True,
        ),
        Case(
            {
                "items": [{"sku": "hoodie", "price": 55, "qty": 2}],
                "coupon": "SAVE10",
                "region": "NY",
            },
            {"subtotal": 110.0, "discount": 11.0, "shipping": 0.0, "tax": 3.96, "total": 102.96},
            sample=True,
        ),
        Case(
            {
                "items": [
                    {"sku": "socks", "price": 6, "qty": 5},
                    {"sku": "tee", "price": 24, "qty": 1},
                ],
                "coupon": "BOGO-SOCKS",
                "region": "TX",
            },
            {"subtotal": 54.0, "discount": 12.0, "shipping": 7.99, "tax": 2.63, "total": 52.62},
            sample=True,
        ),
        Case(
            {
                "items": [
                    {"sku": "lamp", "price": 89.99, "qty": 1},
                    {"sku": "bulb", "price": 4.5, "qty": 2},
                ],
                "coupon": "FLAT15",
                "region": "CA",
            },
            {"subtotal": 98.99, "discount": 0.0, "shipping": 0.0, "tax": 7.18, "total": 106.17},
        ),
        Case(
            {
                "items": [
                    {"sku": "mug", "price": 12.5, "qty": 1},
                    {"sku": "tee", "price": 24, "qty": 2},
                ],
                "coupon": "FLAT15",
                "region": "OR",
            },
            {"subtotal": 60.5, "discount": 0.0, "shipping": 7.99, "tax": 0.0, "total": 68.49},
        ),
        Case(
            {
                "items": [
                    {"sku": "jacket", "price": 120, "qty": 1},
                    {"sku": "socks", "price": 6, "qty": 3},
                ],
                "coupon": "SAVE10",
                "region": "TX",
            },
            {"subtotal": 138.0, "discount": 13.8, "shipping": 0.0, "tax": 7.76, "total": 131.96},
        ),
        Case(
            {
                "items": [
                    {"sku": "poster", "price": 19.99, "qty": 3},
                    {"sku": "frame", "price": 14.99, "qty": 1},
                ],
                "coupon": None,
                "region": "NY",
            },
            {"subtotal": 74.96, "discount": 0.0, "shipping": 7.99, "tax": 3.0, "total": 85.95},
        ),
        Case(
            {
                "items": [{"sku": "socks", "price": 6, "qty": 1}],
                "coupon": "BOGO-SOCKS",
                "region": "CA",
            },
            {"subtotal": 6.0, "discount": 0.0, "shipping": 7.99, "tax": 0.44, "total": 14.43},
        ),
    ],
)


def _busy(**people: list[tuple[str, str]]) -> dict[str, list[list[str]]]:
    return {name: [list(slot) for slot in slots] for name, slots in people.items()}


MEETING_SLOT = ProblemSpec(
    slug="meeting-slot",
    title="Meeting Slot",
    category="reasoning",
    difficulty="hard",
    skills=("scheduling", "intervals"),
    statement="""\
Find the earliest time everyone is free. The input gives a meeting length in minutes,
a working window and each person's busy blocks as `[start, end)` pairs in 24-hour
`HH:MM`. A meeting may start the minute a block ends, and must end by the window's
end. Return `{"start": "HH:MM"}`, or `{"start": null}` when no slot fits.
""",
    gates=[
        {"type": "json_schema", "schema": {"type": "object", "required": ["start"]}},
        {"type": "json_fields", "fields": ["start"]},
    ],
    cases=[
        Case(
            {
                "duration_min": 30,
                "window": ["09:00", "17:00"],
                "busy": _busy(
                    ana=[("09:00", "10:30")], ben=[("10:30", "11:00"), ("13:00", "14:00")]
                ),
            },
            {"start": "11:00"},
            sample=True,
        ),
        Case(
            {
                "duration_min": 60,
                "window": ["09:00", "12:00"],
                "busy": _busy(ana=[("09:00", "09:45")], ben=[("10:00", "11:30")]),
            },
            {"start": None},
            sample=True,
        ),
        Case(
            {
                "duration_min": 45,
                "window": ["13:00", "18:00"],
                "busy": _busy(
                    ana=[("13:00", "14:15")], ben=[("14:00", "15:00")], cy=[("15:30", "16:00")]
                ),
            },
            {"start": "16:00"},
            sample=True,
        ),
        Case(
            {
                "duration_min": 30,
                "window": ["09:00", "11:00"],
                "busy": _busy(ana=[("09:00", "10:00")], ben=[("09:30", "11:00")]),
            },
            {"start": None},
        ),
        Case(
            {
                "duration_min": 5,
                "window": ["08:00", "09:00"],
                "busy": _busy(
                    ana=[("08:00", "08:20"), ("08:30", "09:00")], ben=[("08:10", "08:25")]
                ),
            },
            {"start": "08:25"},
        ),
        Case(
            {
                "duration_min": 90,
                "window": ["09:00", "17:30"],
                "busy": _busy(
                    ana=[("09:00", "12:00"), ("14:00", "15:00")],
                    ben=[("11:30", "13:00")],
                    cy=[("15:00", "16:00")],
                ),
            },
            {"start": "16:00"},
        ),
        Case(
            {
                "duration_min": 25,
                "window": ["10:00", "12:00"],
                "busy": _busy(
                    ana=[("10:20", "11:00")], ben=[("10:00", "10:10"), ("11:30", "12:00")]
                ),
            },
            {"start": "11:00"},
        ),
        Case(
            {
                "duration_min": 30,
                "window": ["16:00", "18:00"],
                "busy": _busy(ana=[("16:00", "16:30")], ben=[("16:45", "17:15")]),
            },
            {"start": "17:15"},
        ),
    ],
)

PROBLEMS = [ORDER_TOTAL, MEETING_SLOT]
