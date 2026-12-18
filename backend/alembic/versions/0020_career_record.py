"""Keep existing flat claims and add optional career record links."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0020_career_record"
down_revision = "0019_fast_discovery"


def upgrade():
    op.add_column("source_documents", sa.Column("constraints_json", JSONB()))
    op.add_column(
        "profile_claims",
        sa.Column(
            "parent_id", sa.String(64), sa.ForeignKey("profile_claims.id", ondelete="SET NULL")
        ),
    )
    op.create_index("ix_profile_claims_parent_id", "profile_claims", ["parent_id"])
    op.add_column("profile_claims", sa.Column("kind", sa.String(16)))
    op.add_column("profile_claims", sa.Column("provenance", sa.String(32)))
    op.add_column("profile_claims", sa.Column("as_of", sa.Date()))
    op.add_column("profile_claims", sa.Column("original_text", sa.Text()))
    op.add_column("profile_claims", sa.Column("original_key", sa.String(64)))


def downgrade():
    for column in ("original_key", "original_text", "as_of", "provenance", "kind", "parent_id"):
        op.drop_column("profile_claims", column)
    op.drop_column("source_documents", "constraints_json")
