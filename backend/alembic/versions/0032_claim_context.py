"""Preserve long employer and project contexts when approving résumé sections."""

import sqlalchemy as sa
from alembic import op

revision = "0032_claim_context"
down_revision = "0031_resume_builds"


def resize_context(previous, size):
    # SQLite does not enforce VARCHAR lengths or support ALTER COLUMN TYPE.
    if op.get_context().dialect.name == "sqlite":
        return
    op.alter_column(
        "profile_claims",
        "employer_or_context",
        existing_type=sa.String(previous),
        type_=sa.String(size),
        existing_nullable=False,
    )


def upgrade():
    resize_context(255, 4000)


def downgrade():
    # PostgreSQL refuses to narrow the column if data would be lost.
    resize_context(4000, 255)
