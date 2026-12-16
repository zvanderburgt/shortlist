"""Optional non-content generation counters for new runs."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0005_generation_diagnostics"
down_revision = "0004_chatgpt_http_origin"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "llm_runs",
        sa.Column("diagnostics", sa.JSON().with_variant(JSONB(), "postgresql"), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("llm_runs", "diagnostics")
