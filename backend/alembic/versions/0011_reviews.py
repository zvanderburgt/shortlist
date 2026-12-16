"""Persist discovery inbox decisions across source updates."""

import sqlalchemy as sa
from alembic import op

revision = "0011_reviews"
down_revision = "0010_ranking"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "listing_reviews",
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("group_id", sa.Uuid(), primary_key=True),
        sa.Column("state", sa.String(16), nullable=False),
    )


def downgrade():
    op.drop_table("listing_reviews")
