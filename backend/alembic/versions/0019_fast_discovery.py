"""Cache validated Fast facts without creating applications."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0019_fast_discovery"
down_revision = "0018_application_state"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "discovery_extractions",
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("input_hash", sa.String(64), primary_key=True),
        sa.Column("facts", JSONB(), nullable=False),
    )
    # Remove stale similarity blends while keeping original reports immutable.
    op.execute("""UPDATE listings SET fit = greatest(0, (fit_detail->>'rules')::int -
        CASE WHEN fit_detail ? 'lowered_for' THEN 10 ELSE 0 END),
        fit_detail = fit_detail - 'similarity' - 'mode'
        WHERE fit_detail ? 'similarity' AND fit >= 0""")


def downgrade():
    op.drop_table("discovery_extractions")
