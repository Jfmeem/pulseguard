"""Store imported Sentry errors against their monitors."""

import sqlalchemy as sa
from alembic import op

revision = "0003_sentry_events"
down_revision = "0002_accounts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sentry_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("monitor_id", sa.Integer(), sa.ForeignKey("monitors.id"), nullable=False),
        sa.Column("event_id", sa.String(32), nullable=False),
        sa.Column("occurred_at", sa.Double(), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("exception_type", sa.String(120)),
        sa.Column("issue_id", sa.String(32)),
        sa.Column("project", sa.String(128), nullable=False),
        sa.UniqueConstraint("monitor_id", "event_id", name="uq_sentry_events_monitor_event"),
    )
    op.create_index("ix_sentry_events_monitor_time", "sentry_events", ["monitor_id", "occurred_at"])


def downgrade() -> None:
    op.drop_table("sentry_events")
