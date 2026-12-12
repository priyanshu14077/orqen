"""Classification: assign labels, intents and priorities from a fixed set."""

from scripts.catalog import Case, ProblemSpec

TICKET_TRIAGE = ProblemSpec(
    slug="ticket-triage",
    title="Ticket Triage",
    category="classification",
    difficulty="easy",
    skills=("intent", "priority"),
    statement="""\
Route a support ticket. Return a JSON object with exactly two keys:

- `category`: one of `billing` (payments, invoices, refunds, prices, plans), `bug`
  (the product behaves wrongly), `feature_request`, `account` (sign-in, profile,
  access, security of an account) or `other`.
- `priority`: `urgent` for an outage, a security breach or lost data; `low` for a
  feature request or question with no deadline, and for anything that asks for
  nothing; `normal` for everything else.
""",
    gates=[
        {"type": "json_schema", "schema": {"type": "object", "required": ["category", "priority"]}},
        {"type": "json_fields", "fields": ["category"]},
        {"type": "json_fields", "fields": ["priority"]},
    ],
    cases=[
        Case(
            {"ticket": "I was charged twice for my October invoice, please refund one."},
            {"category": "billing", "priority": "normal"},
            sample=True,
        ),
        Case(
            {"ticket": "Our whole team gets a 500 error on login since 9am, nobody can work."},
            {"category": "bug", "priority": "urgent"},
            sample=True,
        ),
        Case(
            {"ticket": "Would love a dark mode for the dashboard someday."},
            {"category": "feature_request", "priority": "low"},
            sample=True,
        ),
        Case(
            {"ticket": "How do I change the email address on my account?"},
            {"category": "account", "priority": "low"},
        ),
        Case(
            {
                "ticket": "Someone logged into my account from another country and changed my password!"
            },
            {"category": "account", "priority": "urgent"},
        ),
        Case(
            {"ticket": "The CSV export rounds every amount to whole dollars."},
            {"category": "bug", "priority": "normal"},
        ),
        Case(
            {
                "ticket": "Please add an API endpoint for bulk deletes, we need it before our launch on Friday."
            },
            {"category": "feature_request", "priority": "normal"},
        ),
        Case(
            {"ticket": "After the update, half of our saved reports are gone."},
            {"category": "bug", "priority": "urgent"},
        ),
        Case(
            {"ticket": "Do you offer a discount for nonprofits?"},
            {"category": "billing", "priority": "low"},
        ),
        Case(
            {"ticket": "Just wanted to say the new editor is fantastic!"},
            {"category": "other", "priority": "low"},
        ),
    ],
)

REVIEW_ASPECTS = ProblemSpec(
    slug="review-aspects",
    title="Review Aspects",
    category="classification",
    difficulty="medium",
    skills=("sentiment", "multi-label"),
    statement="""\
Read a phone review. Return a JSON object with exactly two keys:

- `sentiment`: `positive`, `negative`, `mixed` (both positive and negative opinions)
  or `neutral` (no opinion at all).
- `aspects`: every aspect the review comments on, in any order, from this list:
  `battery`, `screen` (also display), `camera`, `performance` (speed, apps, games),
  `price` (also value), `build` (materials, feel), `support` (customer service),
  `shipping` (delivery, packaging). An empty list when it names none.
""",
    gates=[
        {"type": "json_schema", "schema": {"type": "object", "required": ["sentiment", "aspects"]}},
        {"type": "json_fields", "fields": ["sentiment"]},
        {"type": "set_equal", "field": "aspects"},
    ],
    cases=[
        Case(
            {"review": "Battery lasts two days and the screen is gorgeous."},
            {"sentiment": "positive", "aspects": ["battery", "screen"]},
            sample=True,
        ),
        Case(
            {"review": "Arrived a week late and the box was crushed. The phone itself is lovely."},
            {"sentiment": "mixed", "aspects": ["shipping"]},
            sample=True,
        ),
        Case(
            {"review": "Overpriced for what you get. Camera is mediocre and apps stutter."},
            {"sentiment": "negative", "aspects": ["price", "camera", "performance"]},
            sample=True,
        ),
        Case(
            {"review": "Great camera, terrible battery."},
            {"sentiment": "mixed", "aspects": ["camera", "battery"]},
        ),
        Case(
            {"review": "Customer service answered within an hour and fixed my issue. Impressive."},
            {"sentiment": "positive", "aspects": ["support"]},
        ),
        Case(
            {"review": "It's a phone. It makes calls."},
            {"sentiment": "neutral", "aspects": []},
        ),
        Case(
            {"review": "Solid aluminium body, feels premium, and at this price it's a steal."},
            {"sentiment": "positive", "aspects": ["build", "price"]},
        ),
        Case(
            {"review": "Games run smoothly but the display is dim outdoors."},
            {"sentiment": "mixed", "aspects": ["performance", "screen"]},
        ),
    ],
)

PROBLEMS = [TICKET_TRIAGE, REVIEW_ASPECTS]
