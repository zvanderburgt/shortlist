"""Add optional encrypted connection overrides. Existing users continue using env."""

import sqlalchemy as sa
from alembic import op

revision = "0003_provider_settings"
down_revision = "0002_add_source_documents"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("rejected_provider", sa.Text(), nullable=True))
    op.add_column("users", sa.Column("provider_ciphertext", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "rejected_provider")
    op.drop_column("users", "provider_ciphertext")
