"""Durable draft sessions and revisioned working and approved Markdown.

Existing owners get a local projection on first workspace read. The migration
never calls a model, rewrites a claim or grants permission.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0028_experience_documents"
down_revision = "0027_master_build_revision"


def owner(primary=False):
    return sa.Column(
        "user_id",
        sa.Uuid(),
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=not primary,
        primary_key=primary,
    )


def created():
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def upgrade():
    data = sa.JSON().with_variant(JSONB(), "postgresql")
    op.add_column("resume_masters", sa.Column("suggestion_inputs", data))
    op.create_table(
        "experience_sessions",
        sa.Column("id", sa.String(32), primary_key=True),
        owner(),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("stage", sa.String(50), nullable=False),
        sa.Column("payload", data, nullable=False),
        sa.Column("error", sa.Text()),
        sa.Column("ticket", sa.String(64)),
        created(),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False, index=True),
    )
    op.create_table(
        "editorial_blocks",
        sa.Column("id", sa.String(32), primary_key=True),
        owner(),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("claim_id", sa.String(64)),
        sa.Column("content", data, nullable=False),
        created(),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "experience_documents",
        owner(True),
        sa.Column("path", sa.String(96), primary_key=True),
        sa.Column("channel", sa.String(12), primary_key=True),
        sa.Column("revision", sa.String(64), primary_key=True),
        sa.Column("markdown", sa.Text(), nullable=False),
        sa.Column("blocks", data, nullable=False),
        sa.Column("current", sa.Boolean(), nullable=False),
        created(),
    )


def downgrade():
    op.drop_column("resume_masters", "suggestion_inputs")
    for table in ("experience_documents", "editorial_blocks", "experience_sessions"):
        op.drop_table(table)
