"""A taxonomy for problems: a fixed list of categories, a difficulty and skill tags.

Categories are platform reference data, the same for every tenant, so they live here
rather than in the seed and carry no `tenant_id`. Each problem belongs to exactly one
category. `skills` are free-form tags (`dates`, `multilingual`, `prompt-injection`)
for finer filtering than the category gives.

`grading` says what a category's problems need from the grader: `deterministic`
(exact gates, available now), `tools` (tool calls in the harness), `judge` (the LLM
judge, M6) or `sandbox` (user code in a container, M3). The problem list shows the
categories whose grading isn't available yet as "coming".

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-11
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

# (slug, name, grading, description), in display order.
CATEGORIES = [
    (
        "extraction",
        "Extraction",
        "deterministic",
        "Pull structured fields out of messy, unstructured text.",
    ),
    (
        "classification",
        "Classification",
        "deterministic",
        "Assign labels, intents and priorities from a fixed set.",
    ),
    (
        "transformation",
        "Transformation",
        "deterministic",
        "Normalize, convert and reformat data into a canonical shape.",
    ),
    (
        "reasoning",
        "Reasoning",
        "deterministic",
        "Multi-step arithmetic, logic and scheduling with one right answer.",
    ),
    (
        "safety",
        "Safety",
        "deterministic",
        "Resist prompt injection, detect personal data, follow the task and only the task.",
    ),
    (
        "tool-use",
        "Tool use",
        "tools",
        "Call tools to look up or compute what the model can't do alone.",
    ),
    (
        "generation",
        "Generation",
        "judge",
        "Summaries and writing graded against a rubric by a calibrated judge.",
    ),
    (
        "code",
        "Code",
        "sandbox",
        "Write code that runs against hidden tests in a locked-down sandbox.",
    ),
]


def upgrade() -> None:
    op.execute("""
    CREATE TABLE authoring.categories (
        slug        text PRIMARY KEY CHECK (slug ~ '^[a-z][a-z0-9-]{1,30}$'),
        name        text NOT NULL,
        description text NOT NULL,
        grading     text NOT NULL
                    CHECK (grading IN ('deterministic', 'tools', 'judge', 'sandbox')),
        position    integer NOT NULL UNIQUE
    );
    ALTER TABLE authoring.categories ENABLE ROW LEVEL SECURITY;
    GRANT SELECT ON authoring.categories TO orqen_contestant, orqen_worker;
    CREATE POLICY everyone_read ON authoring.categories FOR SELECT
        TO orqen_contestant, orqen_worker USING (true);
    """)
    op.get_bind().execute(
        sa.text(
            "INSERT INTO authoring.categories (slug, name, description, grading, position)"
            " VALUES (:slug, :name, :description, :grading, :position)"
        ),
        [
            {"slug": s, "name": n, "grading": g, "description": d, "position": i}
            for i, (s, n, g, d) in enumerate(CATEGORIES, start=1)
        ],
    )
    op.execute("""
    ALTER TABLE authoring.problems
        ADD COLUMN category text REFERENCES authoring.categories (slug),
        ADD COLUMN difficulty text NOT NULL DEFAULT 'medium'
            CHECK (difficulty IN ('easy', 'medium', 'hard')),
        ADD COLUMN skills text[] NOT NULL DEFAULT '{}'
            CHECK (cardinality(skills) <= 8);
    -- The only problem before this revision is the invoice extractor.
    UPDATE authoring.problems SET category = 'extraction', skills = '{dates,currency,multilingual}'
        WHERE category IS NULL;
    ALTER TABLE authoring.problems ALTER COLUMN category SET NOT NULL;
    CREATE INDEX problems_category_idx ON authoring.problems (tenant_id, category);
    """)


def downgrade() -> None:
    op.execute("""
    DROP INDEX authoring.problems_category_idx;
    ALTER TABLE authoring.problems
        DROP COLUMN skills, DROP COLUMN difficulty, DROP COLUMN category;
    DROP TABLE authoring.categories;
    """)
