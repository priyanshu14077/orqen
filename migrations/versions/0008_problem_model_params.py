"""Per-problem caps on model parameters.

`max_temperature` caps the temperature a contestant may ask for; `max_output_tokens`
caps one model call's output. The executor passes the contestant's choice, clamped to
these, to the harness, and the run token carries the caps so the proxy enforces them
even if the harness is tampered with.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-11
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE authoring.problems
        ADD COLUMN max_temperature numeric(3, 2) NOT NULL DEFAULT 1
            CHECK (max_temperature BETWEEN 0 AND 1),
        ADD COLUMN max_output_tokens integer NOT NULL DEFAULT 1024
            CHECK (max_output_tokens BETWEEN 1 AND 64000);
    """)


def downgrade() -> None:
    op.execute("""
    ALTER TABLE authoring.problems DROP COLUMN max_output_tokens, DROP COLUMN max_temperature;
    """)
