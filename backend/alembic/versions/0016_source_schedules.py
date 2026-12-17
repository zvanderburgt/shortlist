"""Optional discovery schedules and outstanding searches."""

import sqlalchemy as sa
from alembic import op

revision = "0016_source_schedules"
down_revision = "0015_gaps_handled"
branch_labels = None
depends_on = None


def target_columns():
    return (
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("target", sa.String(220), primary_key=True),
    )


def upgrade():
    op.create_table(
        "source_schedules",
        *target_columns(),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("recurrence", sa.String(8), nullable=False),
        sa.Column("at", sa.String(5), nullable=False),
        sa.Column("timezone", sa.String(100), nullable=False),
        sa.Column("next_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("recurrence IN ('daily','weekdays')", name="schedule_recurrence"),
    )
    op.create_index("ix_source_schedule_due", "source_schedules", ["next_at", "user_id"])
    op.create_table(
        "pending_targets",
        *target_columns(),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("manual", sa.Boolean(), nullable=False),
    )


def downgrade():
    op.drop_table("pending_targets")
    op.drop_table("source_schedules")
