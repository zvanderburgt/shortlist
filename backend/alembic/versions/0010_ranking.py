"""Discovery ranking and dimension-isolated embedding cache."""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import JSONB

revision = "0010_ranking"
down_revision = "0009_coverage"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("matching", JSONB()))
    op.add_column("users", sa.Column("embedding_secret", sa.Text()))
    op.add_column("listings", sa.Column("fit", sa.Integer()))
    op.add_column("listings", sa.Column("fit_detail", JSONB()))
    op.create_table(
        "embeddings",
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("provider", sa.String(48), primary_key=True),
        sa.Column("model", sa.String(128), primary_key=True),
        sa.Column("dimensions", sa.Integer(), primary_key=True),
        sa.Column("digest", sa.String(64), primary_key=True),
        sa.Column("vector", Vector(), nullable=False),
    )


def downgrade():
    op.drop_table("embeddings")
    for name in ("fit", "fit_detail"):
        op.drop_column("listings", name)
    for name in ("matching", "embedding_secret"):
        op.drop_column("users", name)
