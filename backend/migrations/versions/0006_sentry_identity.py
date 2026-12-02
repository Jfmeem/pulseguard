"""Store the Sentry tags verified when an event is imported."""

import sqlalchemy as sa
from alembic import op

revision = "0006_sentry_identity"
down_revision = "0005_monitor_controls"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sentry_events", sa.Column("service", sa.String(128), nullable=True))
    op.add_column("sentry_events", sa.Column("environment", sa.String(128), nullable=True))


def downgrade() -> None:
    op.drop_column("sentry_events", "environment")
    op.drop_column("sentry_events", "service")
