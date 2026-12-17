"""Provider availability and nullable discovery decision fields."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0013_listing_decisions"
down_revision = "0012_digests"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("listings", sa.Column("expires_at", sa.DateTime(timezone=True)))
    op.add_column("listings", sa.Column("source_metadata", JSONB()))
    op.add_column("listings", sa.Column("decision", sa.String(8)))
    op.add_column("listings", sa.Column("decision_detail", JSONB()))
    op.add_column("listings", sa.Column("decision_hash", sa.String(64)))
    op.add_column("listings", sa.Column("evaluated_at", sa.DateTime(timezone=True)))
    op.create_check_constraint("decision", "listings", "decision IN ('match', 'watch', 'reject')")
    op.create_index("ix_listing_decision", "listings", ["user_id", "decision", "first_seen_at"])


def downgrade():
    op.drop_index("ix_listing_decision", table_name="listings")
    op.drop_constraint("decision", "listings", type_="check")
    for name in (
        "evaluated_at",
        "decision_hash",
        "decision_detail",
        "decision",
        "source_metadata",
        "expires_at",
    ):
        op.drop_column("listings", name)
