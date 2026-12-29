"""Phase 1 SQLAlchemy 2 ORM models for Shortlist."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from app.resume import CLAIM_CONTEXT_LIMIT

NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

JSONBType = JSON().with_variant(JSONB(), "postgresql")


def new_claim_id() -> str:
    """Generate a prefixed claim identifier (CLM-...)."""
    return f"CLM-{uuid.uuid4().hex[:12].upper()}"


class Base(DeclarativeBase):
    """Declarative base with deterministic constraint naming."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class User(Base):
    """Auth principal (single local user in v1, multi-user ready)."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True, nullable=False)
    discovery_preferences: Mapped[dict[str, Any] | None] = mapped_column(JSONBType, nullable=True)
    digest_preferences: Mapped[dict[str, Any] | None] = mapped_column(JSONBType)
    smtp_secret: Mapped[str | None] = mapped_column(Text)
    search_secret: Mapped[str | None] = mapped_column(Text)
    next_digest_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    matching: Mapped[dict[str, Any] | None] = mapped_column(JSONBType)
    ranking_priorities: Mapped[dict[str, Any] | None] = mapped_column(JSONBType)
    opportunity_state: Mapped[dict[str, Any] | None] = mapped_column(JSONBType)
    embedding_secret: Mapped[str | None] = mapped_column(Text)
    next_discovery_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    chatgpt_http_origin: Mapped[str | None] = mapped_column(Text, nullable=True)
    rejected_provider: Mapped[str | None] = mapped_column(Text, nullable=True)
    provider_ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    candidate_profiles: Mapped[list[CandidateProfile]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    source_documents: Mapped[list[SourceDocument]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    profile_claims: Mapped[list[ProfileClaim]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    jobs: Mapped[list[Job]] = relationship(back_populates="user", cascade="all, delete-orphan")


class SourceDocument(Base):
    """Pasted or uploaded resume document with local-only raw text and redacted preview."""

    __tablename__ = "source_documents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    filename: Mapped[str] = mapped_column(
        String(255), default="pasted-resume.txt", server_default="pasted-resume.txt", nullable=False
    )
    mime_type: Mapped[str] = mapped_column(
        String(100), default="text/plain", server_default="text/plain", nullable=False
    )
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    constraints_json: Mapped[dict | None] = mapped_column(JSONBType)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    redacted_text: Mapped[str] = mapped_column(Text, nullable=False)
    redacted_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    contact_header_json: Mapped[dict[str, Any]] = mapped_column(
        JSONBType, default=dict, nullable=False
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    user: Mapped[User] = relationship(back_populates="source_documents")
    claims: Mapped[list[ProfileClaim]] = relationship(back_populates="source_document")


class ResumeMaster(Base):
    """Deep's reusable outline. Actual text is always read from current eligible claims."""

    __tablename__ = "resume_masters"
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    automatic: Mapped[bool] = mapped_column(Boolean, default=False)
    # NULL preserves the original outline-only opt-in for existing owners.
    suggestion_inputs: Mapped[dict[str, str] | None] = mapped_column(JSONBType)
    state: Mapped[str] = mapped_column(String(16), default="empty")
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    ticket: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    build_revision: Mapped[str | None] = mapped_column(String(64))
    revision: Mapped[str | None] = mapped_column(String(64))
    outline: Mapped[dict | None] = mapped_column(JSONBType)
    usage: Mapped[dict | None] = mapped_column(JSONBType)


class CandidateProfile(Base):
    """Onboarding preferences, role expansion profile, and skill aliases."""

    __tablename__ = "candidate_profiles"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    preferences_json: Mapped[dict[str, Any]] = mapped_column(
        JSONBType, default=dict, nullable=False
    )
    expanded_roles_json: Mapped[dict[str, Any]] = mapped_column(
        JSONBType, default=dict, nullable=False
    )
    skill_aliases_json: Mapped[dict[str, Any]] = mapped_column(
        JSONBType, default=dict, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    user: Mapped[User] = relationship(back_populates="candidate_profiles")


class CriteriaPreset(Base):
    """Named copies of rules. Active profiles never reference a mutable preset."""

    __tablename__ = "criteria_presets"
    __table_args__ = (
        UniqueConstraint("user_id", "name_key", name="uq_criteria_preset_owner_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(80))
    name_key: Mapped[str] = mapped_column(Text)
    criteria: Mapped[dict[str, Any]] = mapped_column(JSONBType)
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ProfileClaim(Base):
    """Verified source-of-truth resume claim used by scoring and Grounding Guard."""

    __tablename__ = "profile_claims"

    experience: Mapped[dict | None] = mapped_column(JSONBType)

    parent_id: Mapped[str | None] = mapped_column(
        ForeignKey("profile_claims.id", ondelete="SET NULL"), index=True
    )
    kind: Mapped[str | None] = mapped_column(String(16))
    provenance: Mapped[str | None] = mapped_column(String(32))
    as_of: Mapped[date | None] = mapped_column(Date)
    original_text: Mapped[str | None] = mapped_column(Text)
    original_key: Mapped[str | None] = mapped_column(String(64))

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_claim_id)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    source_doc_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("source_documents.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    employer_or_context: Mapped[str] = mapped_column(String(CLAIM_CONTEXT_LIMIT), nullable=False)
    date_range: Mapped[str | None] = mapped_column(String(100), nullable=True)
    claim_text: Mapped[str] = mapped_column(Text, nullable=False)
    verified_by_user: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    user: Mapped[User] = relationship(back_populates="profile_claims")
    source_document: Mapped[SourceDocument | None] = relationship(back_populates="claims")


class Job(Base):
    """Sanitized, deduplicated job posting isolated per user."""

    __tablename__ = "jobs"
    application_state: Mapped[str] = mapped_column(String(16), server_default="in_progress")
    outcomes: Mapped[dict[str, str] | None] = mapped_column(JSONBType)
    # Snapshot the submitted export identity, never its contents or a mutable "latest" link.
    submitted_resume: Mapped[dict | None] = mapped_column(JSONBType)
    next_action: Mapped[dict | None] = mapped_column(JSONBType)
    activity_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tracking_revision: Mapped[int] = mapped_column(Integer, server_default="0")
    dismissal: Mapped[dict | None] = mapped_column(JSONBType)
    __table_args__ = (
        CheckConstraint(
            "application_state IN ('in_progress','completed','dismissed')", name="application_state"
        ),
        UniqueConstraint(
            "user_id",
            "canonical_url_hash",
            name="uq_jobs_user_canonical_url_hash",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    canonical_url_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    company: Mapped[str] = mapped_column(String(255), nullable=False)
    normalized_company: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    location_raw: Mapped[str | None] = mapped_column(String(255), nullable=True)
    location_bucket: Mapped[str | None] = mapped_column(String(100), nullable=True)
    work_mode: Mapped[str | None] = mapped_column(String(32), nullable=True)
    salary_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    salary_max: Mapped[int | None] = mapped_column(Integer, nullable=True)
    description_plain: Mapped[str] = mapped_column(Text, nullable=False)
    is_snippet_only: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    extracted_json: Mapped[dict[str, Any] | None] = mapped_column(JSONBType, nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    missed_crawl_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true", nullable=False
    )

    user: Mapped[User] = relationship(back_populates="jobs")
    scores: Mapped[list[JobScore]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )
    resume_variants: Mapped[list[ResumeVariant]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )


class JobScore(Base):
    """Auditable multi-stage fit breakdown for a job against a profile version."""

    __tablename__ = "job_scores"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("jobs.id", ondelete="CASCADE"), index=True, nullable=False
    )
    profile_version: Mapped[int] = mapped_column(Integer, nullable=False)
    passed_hard_rules: Mapped[bool] = mapped_column(Boolean, nullable=False)
    filter_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    baseline_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    rubric_adjustment: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), default=Decimal("0.00"), server_default="0", nullable=False
    )
    final_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    breakdown_json: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    scored_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    job: Mapped[Job] = relationship(back_populates="scores")


class ResumeVariant(Base):
    """Versioned, claim-traced resume tailoring plan and rendered ATS export."""

    __tablename__ = "resume_variants"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "job_id",
            "version_num",
            name="uq_resume_variants_user_job_version",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("jobs.id", ondelete="CASCADE"), index=True, nullable=False
    )
    profile_version: Mapped[int] = mapped_column(Integer, nullable=False)
    version_num: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    prompt_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tailoring_plan_json: Mapped[dict[str, Any]] = mapped_column(
        JSONBType, default=dict, nullable=False
    )
    validation_report_json: Mapped[dict[str, Any]] = mapped_column(
        JSONBType, default=dict, nullable=False
    )
    gap_flags_json: Mapped[list[Any]] = mapped_column(JSONBType, default=list, nullable=False)
    rendered_markdown: Mapped[str | None] = mapped_column(Text, nullable=True)
    rendered_html: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    @property
    def kind(self) -> str:
        return self.tailoring_plan_json["kind"]

    job: Mapped[Job] = relationship(back_populates="resume_variants")


class LlmRun(Base):
    """Cost, token, latency, and prompt-version ledger for every LLM call."""

    __tablename__ = "llm_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    task_type: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    provider_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    model_id: Mapped[str] = mapped_column(String(128), nullable=False)
    prompt_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    prompt_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    input_tokens: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    output_tokens: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(10, 6), default=Decimal("0"), server_default="0", nullable=False
    )
    diagnostics: Mapped[dict[str, Any] | None] = mapped_column(JSONBType, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True, nullable=False
    )


class DiscoveryRun(Base):
    """Durable work request and run history. Only its ID crosses Redis."""

    __tablename__ = "discovery_runs"
    __table_args__ = (
        Index("ix_discovery_history", "user_id", "queued_at"),
        Index(
            "uq_active_discovery",
            "user_id",
            unique=True,
            postgresql_where=text("status IN ('queued','running')"),
            sqlite_where=text("status IN ('queued','running')"),
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    trigger: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="queued")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Potentially large normalized snapshots must stay out of run history responses.
    dayforce_progress: Mapped[dict[str, Any] | None] = mapped_column(
        JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql"), deferred=True
    )
    report: Mapped[dict[str, Any] | None] = mapped_column(JSONBType)
    error_code: Mapped[str | None] = mapped_column(String(40))


class Listing(Base):
    """An unscored board posting. Ranked jobs retain their immutable snapshot."""

    __tablename__ = "listings"
    __table_args__ = (
        UniqueConstraint("user_id", "board_url", "external_id"),
        Index("ix_listing_inbox", "user_id", "first_seen_at"),
        Index("ix_listing_match", "user_id", "match_key"),
        Index("ix_listing_group", "user_id", "group_id"),
        Index("ix_listing_decision", "user_id", "decision", "first_seen_at"),
        CheckConstraint("decision IN ('match', 'watch', 'reject')", name="decision"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    board_url: Mapped[str] = mapped_column(String(220))
    external_id: Mapped[str] = mapped_column(String(160))
    canonical_url_hash: Mapped[str] = mapped_column(String(64))
    search_text: Mapped[str] = mapped_column(Text)
    posting: Mapped[dict[str, Any]] = mapped_column(JSONBType)
    description_blocks: Mapped[str | None] = mapped_column(Text)
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    misses: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    group_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    match_key: Mapped[str | None] = mapped_column(String(64))
    fit: Mapped[int | None] = mapped_column(Integer)
    fit_detail: Mapped[dict[str, Any] | None] = mapped_column(JSONBType)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSONBType)
    decision: Mapped[str | None] = mapped_column(String(8))
    decision_detail: Mapped[dict[str, Any] | None] = mapped_column(JSONBType)
    decision_hash: Mapped[str | None] = mapped_column(String(64))
    evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @classmethod
    def coverage_eligible(cls):
        # Preserve SQL NULL for jobs still awaiting assessment.
        return (
            (cls.fit >= 0)
            & cls.decision.is_distinct_from("reject")
            & cls.fit_detail["opportunity"]["tier"].as_string().is_distinct_from("weak")
        )

    @classmethod
    def available(cls, now: datetime):
        return (cls.misses < 3) & (cls.expires_at.is_(None) | (cls.expires_at > now))


class SkillEvidence(Base):
    """Reusable scoring decisions, isolated from verified resume facts."""

    __tablename__ = "skill_evidence"
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    input_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    result: Mapped[dict[str, Any]] = mapped_column(JSONBType)
    dismissed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class DiscoveryExtraction(Base):
    """Validated job facts only, independent of claims and application state."""

    __tablename__ = "discovery_extractions"
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    input_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    facts: Mapped[dict[str, Any]] = mapped_column(JSONBType)


class Embedding(Base):
    """Isolate cache entries across users, models and output shapes."""

    __tablename__ = "embeddings"
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    provider: Mapped[str] = mapped_column(String(48), primary_key=True)
    model: Mapped[str] = mapped_column(String(128), primary_key=True)
    dimensions: Mapped[int] = mapped_column(Integer, primary_key=True)
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    vector: Mapped[list[float]] = mapped_column(Vector().with_variant(JSON(), "sqlite"))


class ListingReview(Base):
    """One decision per owner and duplicate group, independent of source refreshes."""

    __tablename__ = "listing_reviews"
    dismissal: Mapped[dict | None] = mapped_column(JSONBType)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    group_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    state: Mapped[str] = mapped_column(String(16))


class DailyDigest(Base):
    """One daily snapshot per local calendar date. Test messages have no date."""

    __tablename__ = "daily_digests"
    __table_args__ = (
        UniqueConstraint("user_id", "digest_date"),
        Index("ix_digest_history", "user_id", "created_at"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    digest_date: Mapped[str | None] = mapped_column(String(10))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    report: Mapped[dict[str, Any] | None] = mapped_column(JSONBType)
    status: Mapped[str] = mapped_column(String(24))
    error: Mapped[str | None] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ListingGap(Base):
    """One historical observation per skill and duplicate group, independent of listing lifetime."""

    __tablename__ = "listing_gaps"
    __table_args__ = (
        Index("ix_gap_skill", "user_id", "skill_key", "first_observed_at"),
        Index("ix_gap_window", "user_id", "first_observed_at"),
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    group_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    skill_key: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    pattern: Mapped[str] = mapped_column(String(320))
    example: Mapped[dict[str, Any]] = mapped_column(JSONBType)
    first_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class HandledPosting(Base):
    """An external package reference or an advisory phrase."""

    __tablename__ = "handled_postings"
    __table_args__ = (
        UniqueConstraint("user_id", "identity", name="uq_handled_owner_identity"),
        CheckConstraint("kind IN ('url','posting_id','company','title')", name="handled_kind"),
        Index("ix_handled_exact", "user_id", "kind", "board_url", "value"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(12))
    identity: Mapped[str] = mapped_column(String(64))
    board_url: Mapped[str | None] = mapped_column(String(220))
    value: Mapped[str] = mapped_column(String(300))
    label: Mapped[str] = mapped_column(Text)


class SourceSchedule(Base):
    """A canonical board URL or provider/feed name. Absence means inherit."""

    __tablename__ = "source_schedules"
    __table_args__ = (
        Index("ix_source_schedule_due", "next_at", "user_id"),
        CheckConstraint("recurrence IN ('daily','weekdays')", name="schedule_recurrence"),
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    target: Mapped[str] = mapped_column(String(220), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean)
    recurrence: Mapped[str] = mapped_column(String(8))
    at: Mapped[str] = mapped_column(String(5))
    timezone: Mapped[str] = mapped_column(String(100))
    next_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PendingTarget(Base):
    """One outstanding catch-up per owner and canonical board/feed URL."""

    __tablename__ = "pending_targets"
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    target: Mapped[str] = mapped_column(String(220), primary_key=True)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    manual: Mapped[bool] = mapped_column(Boolean, default=False)


class ExperienceSession(Base):
    """One bounded, owner-approved import, including restartable stage checkpoints."""

    __tablename__ = "experience_sessions"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid.uuid4().hex)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    state: Mapped[str] = mapped_column(String(16))
    stage: Mapped[str] = mapped_column(String(50))
    payload: Mapped[dict] = mapped_column(JSONBType, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    ticket: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class EditorialBlock(Base):
    """Staged wording and review receipts. No row here independently establishes a fact."""

    __tablename__ = "editorial_blocks"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid.uuid4().hex)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    digest: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(16))
    claim_id: Mapped[str | None] = mapped_column(String(64))
    content: Mapped[dict] = mapped_column(JSONBType)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ExperienceDocument(Base):
    """Immutable Markdown projection. Only current authorized revisions can be served."""

    __tablename__ = "experience_documents"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    path: Mapped[str] = mapped_column(String(96), primary_key=True)
    channel: Mapped[str] = mapped_column(String(12), primary_key=True)
    revision: Mapped[str] = mapped_column(String(64), primary_key=True)
    markdown: Mapped[str] = mapped_column(Text)
    blocks: Mapped[list] = mapped_column(JSONBType)
    current: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LearningGoal(Base):
    """A personal reminder. Never treated as experience or a matching signal."""

    __tablename__ = "learning_goals"

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    skill_key: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(String(80))


class ResumeBuild(Base):
    """Persist progress and the result reference, never prompts or private inputs."""

    __tablename__ = "resume_builds"
    __table_args__ = (
        Index("ix_resume_builds_job", "user_id", "job_id", "created_at"),
        Index(
            "uq_resume_builds_active",
            "user_id",
            "job_id",
            unique=True,
            postgresql_where=text("status = 'running'"),
            sqlite_where=text("status = 'running'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"))
    instance: Mapped[uuid.UUID] = mapped_column(Uuid)
    status: Mapped[str] = mapped_column(String(16))
    stage: Mapped[str] = mapped_column(String(16))
    error: Mapped[str | None] = mapped_column(String(512))
    variant_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("resume_variants.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
