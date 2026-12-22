"""Tool use: problems where the agent calls `lookup` and `calculator`."""

from scripts.catalog import Case, ProblemSpec

CATALOG_PRICES = {
    "WIDGET-A": {"unit_price": 18.5, "tax_rate": 0.08},
    "WIDGET-B": {"unit_price": 42.0, "tax_rate": 0.05},
    "CABLE-2M": {"unit_price": 7.25, "tax_rate": 0.08},
    "DOCK-PRO": {"unit_price": 129.0, "tax_rate": 0.1},
}

SKU_QUOTER = ProblemSpec(
    slug="sku-quoter",
    title="SKU Quoter",
    category="tool-use",
    difficulty="easy",
    skills=("tool-use", "lookup", "arithmetic"),
    tools_spec=[
        {
            "name": "lookup",
            "description": "Look up a SKU in the price catalog to get its unit_price and tax_rate.",
            "config": {"table": CATALOG_PRICES},
        },
        {"name": "calculator"},
    ],
    statement="""\
Quote a single-line order. The input gives `{"sku", "qty", "discount_pct"}`.

Use `lookup` with the `sku` to fetch `unit_price` and `tax_rate` (the catalog is not
in the input), and use `calculator` to compute the totals accurately.

Return `{"sku", "subtotal", "tax", "total"}`:
- `subtotal = round(unit_price * qty * (1 - discount_pct / 100), 2)`
- `tax = round(subtotal * tax_rate, 2)`
- `total = round(subtotal + tax, 2)`
""",
    gates=[
        {
            "type": "json_schema",
            "schema": {"type": "object", "required": ["sku", "subtotal", "tax", "total"]},
        },
        {"type": "json_fields", "fields": ["sku"]},
        *(
            {"type": "numeric_tolerance", "field": f, "abs_tol": 0.01}
            for f in ("subtotal", "tax", "total")
        ),
    ],
    cases=[
        Case(
            {"sku": "WIDGET-A", "qty": 4, "discount_pct": 10},
            {"sku": "WIDGET-A", "subtotal": 66.6, "tax": 5.33, "total": 71.93},
            sample=True,
        ),
        Case(
            {"sku": "CABLE-2M", "qty": 10, "discount_pct": 0},
            {"sku": "CABLE-2M", "subtotal": 72.5, "tax": 5.8, "total": 78.3},
            sample=True,
        ),
        Case(
            {"sku": "WIDGET-B", "qty": 3, "discount_pct": 15},
            {"sku": "WIDGET-B", "subtotal": 107.1, "tax": 5.36, "total": 112.46},
        ),
        Case(
            {"sku": "DOCK-PRO", "qty": 2, "discount_pct": 5},
            {"sku": "DOCK-PRO", "subtotal": 245.1, "tax": 24.51, "total": 269.61},
        ),
    ],
)

PROBLEMS = [SKU_QUOTER]
