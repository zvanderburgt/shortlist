"""Group duplicate listings while tracking each source independently."""

import sqlalchemy as sa
from alembic import op

revision = "0009_coverage"
down_revision = "0008_listings"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("listings", sa.Column("misses", sa.Integer(), server_default="0", nullable=False))
    op.add_column("listings", sa.Column("group_id", sa.Uuid()))
    op.add_column("listings", sa.Column("match_key", sa.String(64)))
    op.execute("UPDATE listings SET group_id = id")
    op.alter_column("listings", "group_id", nullable=False)
    op.create_index("ix_listing_match", "listings", ["user_id", "match_key"])
    op.create_index("ix_listing_group", "listings", ["user_id", "group_id"])


def downgrade():
    op.drop_index("ix_listing_match", table_name="listings")
    op.drop_index("ix_listing_group", table_name="listings")
    for col in ("match_key", "group_id", "misses"):
        op.drop_column("listings", col)
