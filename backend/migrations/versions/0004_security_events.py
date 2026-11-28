"""Store failed-login events and repeated-failure alerts."""

import sqlalchemy as sa
from alembic import op

revision = "0004_security_events"
down_revision = "0003_sentry_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "security_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("monitor_id", sa.Integer(), sa.ForeignKey("monitors.id"), nullable=False),
        sa.Column("event_id", sa.String(36), nullable=False),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("source_fingerprint", sa.String(64), nullable=False),
        sa.Column("received_at", sa.Double(), nullable=False),
        sa.UniqueConstraint("monitor_id", "event_id", name="uq_security_events_monitor_event"),
    )
    op.create_index(
        "ix_security_events_monitor_source_time", "security_events",
        ["monitor_id", "source_fingerprint", "received_at"],
    )
    op.create_table(
        "security_alerts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("monitor_id", sa.Integer(), sa.ForeignKey("monitors.id"), nullable=False),
        sa.Column("alert_type", sa.String(40), nullable=False),
        sa.Column("source_fingerprint", sa.String(64), nullable=False),
        sa.Column("triggered_at", sa.Double(), nullable=False),
        sa.Column("failure_count", sa.Integer(), nullable=False),
    )
    op.create_index("ix_security_alerts_monitor_time", "security_alerts", ["monitor_id", "triggered_at"])
    op.create_index(
        "ix_security_alerts_monitor_source_time", "security_alerts",
        ["monitor_id", "source_fingerprint", "triggered_at"],
    )


def downgrade() -> None:
    op.drop_table("security_alerts")
    op.drop_table("security_events")
