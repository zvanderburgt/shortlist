"""Optional scoped question decisions and use permissions on existing claims."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0025_experience_memory"
down_revision = "0024_search_feedback"


def upgrade():
    op.add_column(
        "profile_claims", sa.Column("experience", sa.JSON().with_variant(JSONB(), "postgresql"))
    )


def downgrade():
    op.drop_column("profile_claims", "experience")
