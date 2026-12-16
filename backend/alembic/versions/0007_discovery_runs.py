"""Durable schedule cursor and worker run history."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0007_discovery_runs"
down_revision = "0006_discovery_preferences"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("next_discovery_at", sa.DateTime(timezone=True)))
    op.create_table(
        "discovery_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("trigger", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("report", sa.JSON().with_variant(JSONB(), "postgresql")),
        sa.Column("error_code", sa.String(40)),
    )
    op.create_index("ix_discovery_history", "discovery_runs", ["user_id", "queued_at"])
    active = sa.text("status IN ('queued','running')")
    op.create_index(
        "uq_active_discovery",
        "discovery_runs",
        ["user_id"],
        unique=True,
        postgresql_where=active,
        sqlite_where=active,
    )


def downgrade():
    op.drop_table("discovery_runs")
    op.drop_column("users", "next_discovery_at")
