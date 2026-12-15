"""Add source_documents table and link profile_claims.source_doc_id.

Revision ID: 0002_add_source_documents
Revises: 0001_initial_phase1_schema
Create Date: 2026-04-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_add_source_documents"
down_revision: str | None = "0001_initial_phase1_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "source_documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "filename",
            sa.String(length=255),
            server_default="pasted-resume.txt",
            nullable=False,
        ),
        sa.Column(
            "mime_type",
            sa.String(length=100),
            server_default="text/plain",
            nullable=False,
        ),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("raw_text", sa.Text(), nullable=False),
        sa.Column("redacted_text", sa.Text(), nullable=False),
        sa.Column("redacted_sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "contact_header_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "uploaded_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_source_documents_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_documents")),
    )
    op.create_index(
        op.f("ix_source_documents_user_id"),
        "source_documents",
        ["user_id"],
        unique=False,
    )

    op.create_index(
        op.f("ix_profile_claims_source_doc_id"),
        "profile_claims",
        ["source_doc_id"],
        unique=False,
    )
    op.create_foreign_key(
        op.f("fk_profile_claims_source_doc_id_source_documents"),
        "profile_claims",
        "source_documents",
        ["source_doc_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_profile_claims_source_doc_id_source_documents"),
        "profile_claims",
        type_="foreignkey",
    )
    op.drop_index(op.f("ix_profile_claims_source_doc_id"), table_name="profile_claims")

    op.drop_index(op.f("ix_source_documents_user_id"), table_name="source_documents")
    op.drop_table("source_documents")
