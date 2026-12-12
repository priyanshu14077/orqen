"""When a submission last entered QUEUED.

A new submission is queued when it is created; one the in-flight cap held back as
WAITING is queued again when the watchdog admits it. The watchdog re-enqueues a
submission that has sat in QUEUED past a threshold without a stream entry since
`queued_at`: the gateway or the watchdog crashed between its commit and its XADD.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-11
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE judging.submissions ADD COLUMN queued_at timestamptz NOT NULL DEFAULT now();
    UPDATE judging.submissions SET queued_at = created_at;
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE judging.submissions DROP COLUMN queued_at;")
