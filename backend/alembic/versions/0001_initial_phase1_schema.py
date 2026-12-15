"""Initial Phase 1 schema (7 core tables + optional trusted_network default user).

Revision ID: 0001_initial_phase1_schema
Revises:
Create Date: 2026-04-16
"""

from __future__ import annotations

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_phase1_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DEFAULT_USER_ID = "00000000-0000-0000-0000-000000000001"
DEFAULT_USER_EMAIL = "default@local"


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    # 1. users
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
    )
    op.create_index(op.f("ix_users_email"), "users", ["email"], unique=True)

    # 2. candidate_profiles
    op.create_table(
        "candidate_profiles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column(
            "preferences_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "expanded_roles_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "skill_aliases_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_candidate_profiles_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_candidate_profiles")),
    )
    op.create_index(
        op.f("ix_candidate_profiles_user_id"),
        "candidate_profiles",
        ["user_id"],
        unique=False,
    )

    # 3. profile_claims
    op.create_table(
        "profile_claims",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("source_doc_id", sa.Uuid(), nullable=True),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("employer_or_context", sa.String(length=255), nullable=False),
        sa.Column("date_range", sa.String(length=100), nullable=True),
        sa.Column("claim_text", sa.Text(), nullable=False),
        sa.Column("verified_by_user", sa.Boolean(), server_default="false", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_profile_claims_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_profile_claims")),
    )
    op.create_index(
        op.f("ix_profile_claims_user_id"),
        "profile_claims",
        ["user_id"],
        unique=False,
    )

    # 4. jobs
    op.create_table(
        "jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("canonical_url_hash", sa.String(length=64), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("company", sa.String(length=255), nullable=False),
        sa.Column("normalized_company", sa.String(length=255), nullable=False),
        sa.Column("location_raw", sa.String(length=255), nullable=True),
        sa.Column("location_bucket", sa.String(length=100), nullable=True),
        sa.Column("work_mode", sa.String(length=32), nullable=True),
        sa.Column("salary_min", sa.Integer(), nullable=True),
        sa.Column("salary_max", sa.Integer(), nullable=True),
        sa.Column("description_plain", sa.Text(), nullable=False),
        sa.Column("is_snippet_only", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("extracted_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("missed_crawl_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_jobs_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_jobs")),
        sa.UniqueConstraint(
            "user_id",
            "canonical_url_hash",
            name="uq_jobs_user_canonical_url_hash",
        ),
    )
    op.create_index(op.f("ix_jobs_user_id"), "jobs", ["user_id"], unique=False)
    op.create_index(
        op.f("ix_jobs_normalized_company"),
        "jobs",
        ["normalized_company"],
        unique=False,
    )

    # 5. job_scores
    op.create_table(
        "job_scores",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("profile_version", sa.Integer(), nullable=False),
        sa.Column("passed_hard_rules", sa.Boolean(), nullable=False),
        sa.Column("filter_reason", sa.String(length=255), nullable=True),
        sa.Column("baseline_score", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column(
            "rubric_adjustment",
            sa.Numeric(precision=5, scale=2),
            server_default="0",
            nullable=False,
        ),
        sa.Column("final_score", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column(
            "breakdown_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("rationale", sa.Text(), nullable=True),
        sa.Column(
            "scored_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["jobs.id"],
            name=op.f("fk_job_scores_job_id_jobs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_job_scores_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_scores")),
    )
    op.create_index(op.f("ix_job_scores_job_id"), "job_scores", ["job_id"], unique=False)
    op.create_index(op.f("ix_job_scores_user_id"), "job_scores", ["user_id"], unique=False)

    # 6. resume_variants
    op.create_table(
        "resume_variants",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("profile_version", sa.Integer(), nullable=False),
        sa.Column("version_num", sa.Integer(), server_default="1", nullable=False),
        sa.Column("prompt_hash", sa.String(length=64), nullable=True),
        sa.Column(
            "tailoring_plan_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "validation_report_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "gap_flags_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("rendered_markdown", sa.Text(), nullable=True),
        sa.Column("rendered_html", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["jobs.id"],
            name=op.f("fk_resume_variants_job_id_jobs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_resume_variants_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_resume_variants")),
        sa.UniqueConstraint(
            "user_id",
            "job_id",
            "version_num",
            name="uq_resume_variants_user_job_version",
        ),
    )
    op.create_index(
        op.f("ix_resume_variants_job_id"),
        "resume_variants",
        ["job_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_resume_variants_user_id"),
        "resume_variants",
        ["user_id"],
        unique=False,
    )

    # 7. llm_runs
    op.create_table(
        "llm_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("task_type", sa.String(length=64), nullable=False),
        sa.Column("provider_id", sa.Uuid(), nullable=True),
        sa.Column("model_id", sa.String(length=128), nullable=False),
        sa.Column("prompt_version", sa.String(length=64), nullable=True),
        sa.Column("prompt_hash", sa.String(length=64), nullable=True),
        sa.Column("input_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("output_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "cost_usd",
            sa.Numeric(precision=10, scale=6),
            server_default="0",
            nullable=False,
        ),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_llm_runs_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_llm_runs")),
    )
    op.create_index(op.f("ix_llm_runs_created_at"), "llm_runs", ["created_at"], unique=False)
    op.create_index(op.f("ix_llm_runs_task_type"), "llm_runs", ["task_type"], unique=False)
    op.create_index(op.f("ix_llm_runs_user_id"), "llm_runs", ["user_id"], unique=False)

    # Idempotent default local user seeding when AUTH_MODE=trusted_network
    if os.getenv("AUTH_MODE", "trusted_network") == "trusted_network":
        email = os.getenv("DEFAULT_USER_EMAIL", DEFAULT_USER_EMAIL)
        op.execute(
            sa.text(
                "INSERT INTO users (id, email, password_hash) "
                "VALUES (CAST(:id AS uuid), :email, NULL) "
                "ON CONFLICT (email) DO NOTHING"
            ).bindparams(id=DEFAULT_USER_ID, email=email)
        )


def downgrade() -> None:
    op.drop_index(op.f("ix_llm_runs_user_id"), table_name="llm_runs")
    op.drop_index(op.f("ix_llm_runs_task_type"), table_name="llm_runs")
    op.drop_index(op.f("ix_llm_runs_created_at"), table_name="llm_runs")
    op.drop_table("llm_runs")

    op.drop_index(op.f("ix_resume_variants_user_id"), table_name="resume_variants")
    op.drop_index(op.f("ix_resume_variants_job_id"), table_name="resume_variants")
    op.drop_table("resume_variants")

    op.drop_index(op.f("ix_job_scores_user_id"), table_name="job_scores")
    op.drop_index(op.f("ix_job_scores_job_id"), table_name="job_scores")
    op.drop_table("job_scores")

    op.drop_index(op.f("ix_jobs_normalized_company"), table_name="jobs")
    op.drop_index(op.f("ix_jobs_user_id"), table_name="jobs")
    op.drop_table("jobs")

    op.drop_index(op.f("ix_profile_claims_user_id"), table_name="profile_claims")
    op.drop_table("profile_claims")

    op.drop_index(op.f("ix_candidate_profiles_user_id"), table_name="candidate_profiles")
    op.drop_table("candidate_profiles")

    op.drop_index(op.f("ix_users_email"), table_name="users")
    op.drop_table("users")
