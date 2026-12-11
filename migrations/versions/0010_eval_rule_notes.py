"""A change note and a calibration time on each eval-rule version.

Versions are immutable, so the note written when a version is saved explains it for
good. `calibrated_at` records when `calibration_agreement` was measured; a rule can be
activated only once it has one at or above the threshold.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-11
"""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE authoring.eval_rules
        ADD COLUMN note text NOT NULL DEFAULT '' CHECK (length(note) <= 500),
        ADD COLUMN calibrated_at timestamptz;
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE authoring.eval_rules DROP COLUMN calibrated_at, DROP COLUMN note;")
