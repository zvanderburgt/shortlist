"""Preserve posting boundaries and opportunity scheduling state."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0023_opportunities"
down_revision = "0022_skill_evidence"


def upgrade():
    data = sa.JSON().with_variant(JSONB(), "postgresql")
    op.add_column("users", sa.Column("opportunity_state", data))
    op.add_column("listings", sa.Column("description_blocks", sa.Text()))
    op.add_column("listings", sa.Column("notified_at", sa.DateTime(timezone=True)))

    # Only backfill groups actually present in a dated snapshot. A blanket
    # first-seen cutoff would suppress unseen jobs beyond the old digest limit.
    op.execute("""
        WITH history AS (
            SELECT d.user_id, d.created_at, item->>'url' AS url
            FROM daily_digests d
            CROSS JOIN LATERAL jsonb_array_elements(
                coalesce(d.report->'top','[]'::jsonb) || coalesce(d.report->'watch','[]'::jsonb)
            ) AS item
            WHERE d.digest_date IS NOT NULL AND item->>'url' <> ''
        ), notified AS (
            SELECT l.user_id, l.group_id, max(h.created_at) AS sent
            FROM listings l JOIN history h ON h.user_id = l.user_id
                AND h.url = l.posting->>'url' AND h.created_at >= l.first_seen_at
            GROUP BY l.user_id, l.group_id
        )
        UPDATE listings l SET notified_at = n.sent FROM notified n
        WHERE n.user_id = l.user_id AND n.group_id = l.group_id
    """)


def downgrade():
    op.drop_column("listings", "notified_at")
    op.drop_column("listings", "description_blocks")
    op.drop_column("users", "opportunity_state")
