"""Keep personal learning goals separate from experience and discovered postings."""

import sqlalchemy as sa
from alembic import op

revision = "0030_learning_goals"
down_revision = "0029_application_tracking"


def upgrade():
    op.create_table(
        "learning_goals",
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("skill_key", sa.Text(), primary_key=True),
        sa.Column("name", sa.String(80), nullable=False),
    )


def downgrade():
    op.drop_table("learning_goals")
