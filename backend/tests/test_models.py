"""Unit tests for Phase 1 ORM metadata and Alembic migration integrity."""

from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import UniqueConstraint

from app.db.models import Base, new_claim_id

EXPECTED_PHASE1_TABLES = {
    "users",
    "discovery_runs",
    "source_schedules",
    "pending_targets",
    "listings",
    "listing_reviews",
    "listing_gaps",
    "handled_postings",
    "daily_digests",
    "embeddings",
    "discovery_extractions",
    "skill_evidence",
    "source_documents",
    "candidate_profiles",
    "criteria_presets",
    "profile_claims",
    "jobs",
    "job_scores",
    "resume_variants",
    "resume_masters",
    "experience_sessions",
    "editorial_blocks",
    "experience_documents",
    "llm_runs",
    "learning_goals",
    "resume_builds",
}

USER_OWNED_TABLES = EXPECTED_PHASE1_TABLES - {"users"}


def test_phase1_tables_present() -> None:
    assert set(Base.metadata.tables.keys()) == EXPECTED_PHASE1_TABLES


def test_every_user_owned_table_has_user_id_fk() -> None:
    for table_name in USER_OWNED_TABLES:
        table = Base.metadata.tables[table_name]
        assert "user_id" in table.c, f"{table_name} missing user_id column"
        assert table.c.user_id.nullable is False, f"{table_name}.user_id must be NOT NULL"

        fk_targets = {fk.target_fullname for fk in table.c.user_id.foreign_keys}
        assert "users.id" in fk_targets, f"{table_name}.user_id must reference users.id"


def test_profile_claims_links_to_source_documents() -> None:
    claims_table = Base.metadata.tables["profile_claims"]
    fk_targets = {fk.target_fullname for fk in claims_table.c.source_doc_id.foreign_keys}
    assert "source_documents.id" in fk_targets


def test_jobs_and_resume_variants_unique_constraints() -> None:
    jobs_table = Base.metadata.tables["jobs"]
    jobs_uniques = {
        tuple(c.name for c in constraint.columns)
        for constraint in jobs_table.constraints
        if isinstance(constraint, UniqueConstraint)
    }
    assert ("user_id", "canonical_url_hash") in jobs_uniques

    variants_table = Base.metadata.tables["resume_variants"]
    variants_uniques = {
        tuple(c.name for c in constraint.columns)
        for constraint in variants_table.constraints
        if isinstance(constraint, UniqueConstraint)
    }
    assert ("user_id", "job_id", "version_num") in variants_uniques


def test_claim_id_format() -> None:
    claim_id = new_claim_id()
    assert claim_id.startswith("CLM-")
    assert len(claim_id) == 16


def test_alembic_revision_graph() -> None:
    backend_root = Path(__file__).resolve().parent.parent
    alembic_cfg = Config(str(backend_root / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_root / "alembic"))
    script = ScriptDirectory.from_config(alembic_cfg)

    heads = script.get_heads()
    assert heads == ["0032_claim_context"]
    chain = [
        "0027_master_build_revision",
        "0028_experience_documents",
        "0029_application_tracking",
        "0030_learning_goals",
        "0031_resume_builds",
        "0032_claim_context",
    ]
    for previous, revision in zip(chain, chain[1:], strict=False):
        assert script.get_revision(revision).down_revision == previous
    assert script.get_revision("0027_master_build_revision").down_revision == "0026_resume_masters"
    assert script.get_revision("0026_resume_masters").down_revision == "0025_experience_memory"
    assert script.get_revision("0025_experience_memory").down_revision == "0024_search_feedback"
    assert script.get_revision("0024_search_feedback").down_revision == "0023_opportunities"
    assert script.get_revision("0023_opportunities").down_revision == "0022_skill_evidence"
    assert script.get_revision("0020_career_record").down_revision == "0019_fast_discovery"
    assert script.get_revision("0019_fast_discovery").down_revision == "0018_application_state"
    assert script.get_revision("0018_application_state").down_revision == "0017_dayforce_progress"
    assert script.get_revision("0016_source_schedules").down_revision == "0015_gaps_handled"
    assert script.get_revision("0015_gaps_handled").down_revision == "0014_criteria_presets"
    assert script.get_revision("0014_criteria_presets").down_revision == "0013_listing_decisions"
    assert script.get_revision("0013_listing_decisions").down_revision == "0012_digests"
    assert script.get_revision("0012_digests").down_revision == "0011_reviews"
    assert script.get_revision("0011_reviews").down_revision == "0010_ranking"
    assert script.get_revision("0010_ranking").down_revision == "0009_coverage"
    assert script.get_revision("0009_coverage").down_revision == "0008_listings"
    assert script.get_revision("0008_listings").down_revision == "0007_discovery_runs"
    assert script.get_revision("0007_discovery_runs").down_revision == "0006_discovery_preferences"
    assert (
        script.get_revision("0006_discovery_preferences").down_revision
        == "0005_generation_diagnostics"
    )
    assert (
        script.get_revision("0005_generation_diagnostics").down_revision
        == "0004_chatgpt_http_origin"
    )
    assert script.get_revision("0004_chatgpt_http_origin").down_revision == "0003_provider_settings"
    assert (
        script.get_revision("0003_provider_settings").down_revision == "0002_add_source_documents"
    )

    rev2 = script.get_revision("0002_add_source_documents")
    assert rev2 is not None
    assert rev2.down_revision == "0001_initial_phase1_schema"

    rev1 = script.get_revision("0001_initial_phase1_schema")
    assert rev1 is not None
    assert rev1.down_revision is None


def test_experience_migration_repeated_upgrade_preserves_existing_owners(tmp_path, monkeypatch):
    from alembic import command
    from sqlalchemy import create_engine, inspect

    from app.config import get_settings

    root = Path(__file__).resolve().parent.parent
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "alembic"))
    cfg.config_file_name = None
    path = tmp_path / "upgrade.db"
    engine = create_engine(f"sqlite:///{path}")
    with engine.begin() as db:
        db.exec_driver_sql("CREATE TABLE users (id CHAR(32) PRIMARY KEY)")
        db.exec_driver_sql("CREATE TABLE jobs (id CHAR(32) PRIMARY KEY)")
        db.exec_driver_sql("CREATE TABLE resume_variants (id CHAR(32) PRIMARY KEY)")
        db.exec_driver_sql("CREATE TABLE resume_masters (user_id CHAR(32), automatic BOOLEAN)")
        db.exec_driver_sql("INSERT INTO resume_masters VALUES ('owner', 1)")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{path}")
    get_settings.cache_clear()
    try:
        command.stamp(cfg, "0027_master_build_revision")
        for _ in range(2):
            command.upgrade(cfg, "head")
            with engine.connect() as db:
                assert {"experience_documents", "experience_sessions", "editorial_blocks"} <= set(
                    inspect(db).get_table_names()
                )
                assert db.exec_driver_sql("SELECT * FROM resume_masters").one() == (
                    "owner",
                    1,
                    None,
                )
                assert db.exec_driver_sql("SELECT count(*) FROM editorial_blocks").scalar() == 0
        command.downgrade(cfg, "0027_master_build_revision")
        assert "editorial_blocks" not in inspect(engine).get_table_names()
    finally:
        get_settings.cache_clear()
        engine.dispose()
