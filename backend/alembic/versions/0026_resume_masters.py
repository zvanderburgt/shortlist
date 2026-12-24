"""Per-owner Deep resume outline and durable refresh request."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0026_resume_masters"
down_revision = "0025_experience_memory"


def upgrade():
    data = sa.JSON().with_variant(JSONB(), "postgresql")
    op.create_table(
        "resume_masters",
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("automatic", sa.Boolean(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), index=True),
        sa.Column("ticket", sa.Uuid()),
        sa.Column("revision", sa.String(64)),
        sa.Column("outline", data),
        sa.Column("usage", data),
    )


def downgrade():
    op.drop_table("resume_masters")
