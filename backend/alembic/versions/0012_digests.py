"""Independent digest schedules, SMTP secrets and delivery history."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0012_digests"
down_revision = "0011_reviews"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("digest_preferences", JSONB()))
    op.add_column("users", sa.Column("smtp_secret", sa.Text()))
    op.add_column("users", sa.Column("next_digest_at", sa.DateTime(timezone=True)))
    op.create_table(
        "daily_digests",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("digest_date", sa.String(10)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("report", JSONB()),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("error", sa.String(64)),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("user_id", "digest_date"),
    )
    op.create_index("ix_digest_history", "daily_digests", ["user_id", "created_at"])


def downgrade():
    op.drop_table("daily_digests")
    for name in ("digest_preferences", "smtp_secret", "next_digest_at"):
        op.drop_column("users", name)
