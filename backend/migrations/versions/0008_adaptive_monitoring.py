"""Persist adaptive monitoring settings, scheduler state, and check interval decisions."""

import sqlalchemy as sa
from alembic import op

revision = "0008_adaptive_monitoring"
down_revision = "0007_request_detection"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("monitors", sa.Column("monitoring_mode", sa.String(8), nullable=False, server_default="fixed"))
    op.add_column("monitors", sa.Column("min_interval_seconds", sa.Integer(), nullable=True))
    op.add_column("monitors", sa.Column("max_interval_seconds", sa.Integer(), nullable=True))
    op.add_column("monitors", sa.Column("effective_interval_seconds", sa.Integer(), nullable=False, server_default="30"))
    op.add_column("monitors", sa.Column("adaptive_success_streak", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("monitors", sa.Column("interval_reason", sa.String(24), nullable=False, server_default="fixed_interval"))
    op.execute("UPDATE monitors SET effective_interval_seconds = interval_seconds")

    # Historic results predate interval tracking. Leave the three new values unknown.
    op.add_column("monitor_checks", sa.Column("effective_interval_seconds", sa.Integer(), nullable=True))
    op.add_column("monitor_checks", sa.Column("next_interval_seconds", sa.Integer(), nullable=True))
    op.add_column("monitor_checks", sa.Column("interval_reason", sa.String(24), nullable=True))


def downgrade() -> None:
    for column in ("interval_reason", "next_interval_seconds", "effective_interval_seconds"):
        op.drop_column("monitor_checks", column)
    for column in (
        "interval_reason", "adaptive_success_streak", "effective_interval_seconds",
        "max_interval_seconds", "min_interval_seconds", "monitoring_mode",
    ):
        op.drop_column("monitors", column)
