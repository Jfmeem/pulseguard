"""Add the monitor lifecycle state and per-user token version."""

import sqlalchemy as sa
from alembic import op

revision = "0005_monitor_controls"
down_revision = "0004_security_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "monitors",
        sa.Column(
            # Attach the check to the new column so SQLite can add it in place.
            "state", sa.String(8),
            sa.CheckConstraint("state IN ('active', 'paused', 'archived')", name="ck_monitors_state"),
            nullable=False, server_default="active",
        ),
    )
    op.create_index("ix_monitors_state_next_check_at", "monitors", ["state", "next_check_at"])
    op.add_column("users", sa.Column("token_version", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_column("users", "token_version")
    op.drop_index("ix_monitors_state_next_check_at", table_name="monitors")
    op.drop_column("monitors", "state")
