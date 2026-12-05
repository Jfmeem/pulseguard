"""Store request methods and rule codes for demo security signals."""

import sqlalchemy as sa
from alembic import op

revision = "0007_request_detection"
down_revision = "0006_sentry_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("security_events", "security_alerts"):
        op.add_column(table, sa.Column("request_method", sa.String(4), nullable=True))
        op.add_column(table, sa.Column("request_rule", sa.String(32), nullable=True))


def downgrade() -> None:
    for table in ("security_alerts", "security_events"):
        op.drop_column(table, "request_rule")
        op.drop_column(table, "request_method")
