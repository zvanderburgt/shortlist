"""Optional review priorities and explicitly recorded application milestones."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0024_search_feedback"
down_revision = "0023_opportunities"


def upgrade():
    data = sa.JSON().with_variant(JSONB(), "postgresql")
    op.add_column("users", sa.Column("ranking_priorities", data))
    op.add_column("jobs", sa.Column("outcomes", data))


def downgrade():
    op.drop_column("jobs", "outcomes")
    op.drop_column("users", "ranking_priorities")
