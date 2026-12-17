"""Track application progress separately from immutable scores and drafts."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0018_application_state"
down_revision = "0017_dayforce_progress"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "jobs",
        sa.Column("application_state", sa.String(16), nullable=False, server_default="in_progress"),
    )
    op.create_check_constraint(
        "application_state", "jobs", "application_state IN ('in_progress','completed','dismissed')"
    )
    for table in ("jobs", "listing_reviews"):
        op.add_column(table, sa.Column("dismissal", JSONB()))


def downgrade():
    for table in ("jobs", "listing_reviews"):
        op.drop_column(table, "dismissal")
    op.drop_constraint("application_state", "jobs", type_="check")
    op.drop_column("jobs", "application_state")
