"""Historical skill gaps and private external package records."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0015_gaps_handled"
down_revision = "0014_criteria_presets"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "listing_gaps",
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("group_id", sa.Uuid(), primary_key=True),
        sa.Column("skill_key", sa.Text(), primary_key=True),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("pattern", sa.String(320), nullable=False),
        sa.Column("example", JSONB(), nullable=False),
        sa.Column("first_observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_observed_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_gap_skill", "listing_gaps", ["user_id", "skill_key", "first_observed_at"])
    op.create_index("ix_gap_window", "listing_gaps", ["user_id", "first_observed_at"])
    op.create_table(
        "handled_postings",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("identity", sa.String(64), nullable=False),
        sa.Column("board_url", sa.String(220)),
        sa.Column("value", sa.String(300), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.UniqueConstraint("user_id", "identity", name="uq_handled_owner_identity"),
        sa.CheckConstraint("kind IN ('url','posting_id','company','title')", name="handled_kind"),
    )
    op.create_index(
        "ix_handled_exact", "handled_postings", ["user_id", "kind", "board_url", "value"]
    )


def downgrade():
    op.drop_table("handled_postings")
    op.drop_table("listing_gaps")
