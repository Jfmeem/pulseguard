"""Create accounts and associate monitors with their owners."""

import sqlalchemy as sa
from alembic import op

revision = "0002_accounts"
down_revision = "0001_monitoring"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("username", sa.String(32), unique=True, nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
    )
    op.create_table(
        "monitor_ownership",
        sa.Column("monitor_id", sa.Integer(), sa.ForeignKey("monitors.id"), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
    )
    op.create_index("ix_monitor_ownership_user_id", "monitor_ownership", ["user_id"])


def downgrade() -> None:
    op.drop_table("monitor_ownership")
    op.drop_table("users")
