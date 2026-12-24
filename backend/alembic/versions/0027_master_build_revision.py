"""Separate the active master request from the last successful outline."""

import sqlalchemy as sa
from alembic import op

revision = "0027_master_build_revision"
down_revision = "0026_resume_masters"


def upgrade():
    op.add_column("resume_masters", sa.Column("build_revision", sa.String(64)))


def downgrade():
    op.drop_column("resume_masters", "build_revision")
