"""Keep private next actions and explicit submission records separate from scores."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0029_application_tracking"
down_revision = "0028_experience_documents"


def upgrade():
    data = sa.JSON().with_variant(JSONB(), "postgresql")
    op.add_column("jobs", sa.Column("submitted_resume", data))
    op.add_column("jobs", sa.Column("next_action", data))
    op.add_column("jobs", sa.Column("activity_at", sa.DateTime(timezone=True)))
    op.add_column(
        "jobs", sa.Column("tracking_revision", sa.Integer(), nullable=False, server_default="0")
    )


def downgrade():
    for column in ("tracking_revision", "activity_at", "next_action", "submitted_resume"):
        op.drop_column("jobs", column)
