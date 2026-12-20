"""Cache scoring-only evidence per account and requirement."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0022_skill_evidence"
down_revision = "0021_search_secret"


def upgrade():
    op.create_table(
        "skill_evidence",
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("input_hash", sa.String(64), primary_key=True),
        sa.Column("result", sa.JSON().with_variant(JSONB(), "postgresql"), nullable=False),
        sa.Column("dismissed", sa.Boolean(), nullable=False),
    )


def downgrade():
    op.drop_table("skill_evidence")
