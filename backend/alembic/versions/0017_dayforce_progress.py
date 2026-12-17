"""Keep partial Dayforce snapshots private and scoped to a discovery run."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0017_dayforce_progress"
down_revision = "0016_source_schedules"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("discovery_runs", sa.Column("dayforce_progress", JSONB()))


def downgrade():
    op.drop_column("discovery_runs", "dayforce_progress")
