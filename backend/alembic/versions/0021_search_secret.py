"""Add encrypted BYOK job-search API credential column on users."""

import sqlalchemy as sa
from alembic import op

revision = "0021_search_secret"
down_revision = "0020_career_record"


def upgrade():
    op.add_column("users", sa.Column("search_secret", sa.Text()))


def downgrade():
    op.drop_column("users", "search_secret")
