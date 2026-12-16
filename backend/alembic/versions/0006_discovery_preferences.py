"""Store optional source choices separately from provider credentials."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0006_discovery_preferences"
down_revision = "0005_generation_diagnostics"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "discovery_preferences", sa.JSON().with_variant(JSONB(), "postgresql"), nullable=True
        ),
    )


def downgrade() -> None:
    op.drop_column("users", "discovery_preferences")
