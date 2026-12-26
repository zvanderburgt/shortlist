"""Track resumable browser connections to a single paid build."""

import sqlalchemy as sa
from alembic import op

revision = "0031_resume_builds"
down_revision = "0030_learning_goals"


def upgrade():
    op.create_table(
        "resume_builds",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "job_id", sa.Uuid(), sa.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("instance", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("stage", sa.String(16), nullable=False),
        sa.Column("error", sa.String(512)),
        sa.Column(
            "variant_id", sa.Uuid(), sa.ForeignKey("resume_variants.id", ondelete="SET NULL")
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_resume_builds_job", "resume_builds", ["user_id", "job_id", "created_at"])
    active = sa.text("status = 'running'")
    op.create_index(
        "uq_resume_builds_active",
        "resume_builds",
        ["user_id", "job_id"],
        unique=True,
        postgresql_where=active,
        sqlite_where=active,
    )


def downgrade():
    op.drop_table("resume_builds")
