"""Replay synthetic saved exports without a writer, verifier or master.

The fixture freezes the source rows, fingerprints and rendered downloads.
The expected bytes are independent of the current renderer and /tailor.
"""

import json
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from app.db.models import Job, ProfileClaim, ResumeVariant, SourceDocument
from app.llm.openai_compat import OpenAICompatClient
from tests.conftest import _make_client_for_user

SNAPSHOT = json.loads((Path(__file__).parent / "fixtures/historical_replay.json").read_text())
IDS = ["api", "tests", "latency", "languages", "data"]
CONTACT = "00000000-0000-4000-8000-000000000001"
FINGERPRINTED = {"v9", "v10", "v11", "v12"}
LAST_ARCHIVED_VERSION = 12
SHORT = [
    dict(kind="bullet", source_ids=["api"], text="Developed a payment service."),
    dict(kind="bullet", source_ids=["tests"], text="Added tests."),
]
MERGE = dict(
    kind="bullet",
    source_ids=["api", "tests"],
    text="Built a payment service in Python for the checkout portal; added contract tests.",
)
DRAFT = dict(MERGE, text="Built a Python payment service; added contract tests.")
INTRO = dict(
    kind="summary", source_ids=["latency"], text="Engineer who reduced request latency by 40%."
)
SKILLS = dict(
    kind="bullet",
    source_ids=["languages", "data"],
    text="Languages: Python, Go · Databases: PostgreSQL",
)

# Download, saved edits, verified indices, active indices. v5/v6 include an
# inactive suggestion before the approved one. v9's skill edit was local.
CASES = {
    "v4": ("original", [], [], []),
    "v5": ("short", SHORT, [], [1]),
    "v6": ("short", SHORT, [], [1]),
    "v7": ("combined", [MERGE], [0], [0]),
    "v8": ("combined", [MERGE], [0], [0]),
    "v9": ("moved", [MERGE, INTRO, SKILLS], [0], [0, 1, 2]),
    "v10": ("draft", [DRAFT, SKILLS], [0, 1], [0, 1]),
    "v11": ("draft", [DRAFT, SKILLS], [0, 1], [0, 1]),
    "v12": ("draft", [DRAFT, SKILLS], [0, 1], [0, 1]),
}


def downloads(name):
    page = SNAPSHOT["pages"][name]
    return {
        "rendered_markdown": "\n".join(page["markdown"]) + "\n",
        "rendered_html": "\n".join([*SNAPSHOT["html_head"], "<body>", *page["body"]]),
    }


def saved_export(version, number, user_id, job_id):
    page, edits, verified, active = CASES.get(version, CASES["v4"])
    plan = dict(kind="export", prompt_version=version, selected_claim_ids=IDS)
    report = {}
    if version in CASES:
        choices = SNAPSHOT["choices"]
        if version not in FINGERPRINTED:
            choices = [
                {k: v for k, v in row.items() if k != "evidence_revision"} for row in choices
            ]
        else:
            report["contact_revision"] = SNAPSHOT["contact_revision"]
        report.update(choices=choices, contact_source_doc_id=CONTACT)
        if edits:
            report["suggestions"] = edits
            if verified:
                report.update(reviewed_indices=verified, automatic_suggestions=active)
            else:
                report["approved_suggestions"] = active
    return ResumeVariant(
        user_id=user_id,
        job_id=job_id,
        version_num=number,
        profile_version=1,
        prompt_hash=f"{number:064x}",
        tailoring_plan_json=plan,
        validation_report_json=report,
        **downloads(page),
    )


@pytest.fixture
async def archive(test_env, monkeypatch):
    factory, user, _, settings = test_env
    provider = AsyncMock(side_effect=AssertionError("History requested a model"))
    monkeypatch.setattr(OpenAICompatClient, "complete_structured", provider)
    job = Job(
        user_id=user.id,
        title="Developer",
        company="Cedar",
        normalized_company="cedar",
        canonical_url_hash="a" * 64,
        description_plain="Develop payment services.",
    )
    async with factory.begin() as db:
        db.add(job)
        db.add(
            SourceDocument(
                id=UUID(CONTACT),
                user_id=user.id,
                raw_text="Synthetic contact",
                redacted_text="",
                sha256="b" * 64,
                redacted_sha256="c" * 64,
                confirmed_at=datetime(2025, 1, 1, tzinfo=UTC),
                contact_header_json=SNAPSHOT["contact"],
            )
        )
        originals = {c["id"]: c for row in SNAPSHOT["choices"] for c in row["originals"]}
        for source in originals.values():
            fields = {k: v for k, v in source.items() if k != "updated_at"}
            db.add(ProfileClaim(**fields, user_id=user.id, verified_by_user=True))
        await db.flush()
        for number in range(1, LAST_ARCHIVED_VERSION + 1):
            db.add(saved_export(f"v{number}", number, user.id, job.id))

    async with _make_client_for_user(factory, user, settings) as client:
        history = f"/api/jobs/{job.id}/variants"
        entries = (await client.get(history)).raise_for_status().json()
        assert [e["prompt_version"] for e in entries] == [
            f"v{n}" for n in range(LAST_ARCHIVED_VERSION, 0, -1)
        ]
        paths = {e["prompt_version"]: "/api/variants/" + e["id"] for e in entries}
        yield client, paths, history
    provider.assert_not_called()


def selection(approved, ids=IDS, contact=CONTACT):
    return dict(
        selected_claim_ids=ids, approved_suggestions=approved, contact_source_doc_id=contact
    )


async def revise(client, path, body):
    response = await client.post(path + "/render", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def assert_downloads(variant, name):
    for field, expected in downloads(name).items():
        assert variant[field] == expected


@pytest.mark.parametrize("version", CASES)
async def test_open_replay_revert_and_restore(archive, version):
    client, paths, history = archive
    path = paths[version]
    page, edits, verified, active = CASES[version]
    saved = (await client.get(path)).raise_for_status().json()
    assert_downloads(saved, page)
    assert saved["evidence_status"] == ("current" if version in FINGERPRINTED else "unknown")

    for number, (approved, expected) in enumerate(
        [(active, page), ([], "original"), (active, page)], start=LAST_ARCHIVED_VERSION + 1
    ):
        revision = await revise(client, path, selection(approved))
        assert revision["version_num"] == number
        assert revision["prompt_hash"] == saved["prompt_hash"]
        plan = revision["tailoring_plan_json"]
        assert plan["prompt_version"] == version
        assert plan["parent_id"] == path.split("/")[-1]
        assert plan["selected_claim_ids"] == IDS
        report = revision["validation_report_json"]
        assert report["suggestions"] == edits
        assert report["reviewed_indices"] == verified
        assert report["automatic_suggestions"] == []
        assert report["approved_suggestions"] == approved
        assert report["contact_source_doc_id"] == CONTACT
        assert_downloads(revision, expected)
        path = "/api/variants/" + revision["id"]
        opened = (await client.get(path)).raise_for_status().json()
        assert opened["evidence_status"] == "current"
        assert_downloads(opened, expected)

    assert (await client.get(paths[version])).json() == saved
    entries = (await client.get(history)).json()
    assert [e["prompt_version"] for e in entries[:3]] == [version] * 3


async def test_v9_summary_needs_another_bullet_under_the_heading(archive):
    client, paths, _ = archive
    # Older reports can lack summary_source. Reconstruct it from the saved introduction.
    moved = await revise(client, paths["v9"], selection([1]))
    assert moved["validation_report_json"]["summary_source"] == "latency"
    assert moved["rendered_markdown"].count("40%") == 1
    assert INTRO["text"] in moved["rendered_markdown"]
    alone = await revise(client, paths["v9"], selection([1], ["latency"]))
    assert alone["validation_report_json"]["approved_suggestions"] == []
    assert "## Summary" not in alone["rendered_markdown"]
    assert "### Marsh · Engineer · 2021 – Present" in alone["rendered_markdown"]
    assert "- Reduced request latency by 40%." in alone["rendered_markdown"]


@pytest.mark.parametrize("version", ["v7", "v9", "v10", "v11", "v12"])
async def test_cannot_keep_combination_without_folded_source(archive, version):
    client, paths, _ = archive
    body = selection([0], ["api", "latency"])
    assert (await client.post(paths[version] + "/render", json=body)).status_code == 409


@pytest.mark.parametrize("version", ["v10", "v11", "v12"])
@pytest.mark.parametrize("change", ["missing_review", "unsupported_skill"])
async def test_draft_needs_both_review_and_local_support(archive, test_env, version, change):
    client, paths, _ = archive
    path = paths[version]
    async with test_env[0].begin() as db:
        variant = await db.get(ResumeVariant, UUID(path.split("/")[-1]))
        report = variant.validation_report_json
        if change == "missing_review":
            variant.validation_report_json = {**report, "reviewed_indices": [0]}
        else:
            invented = dict(SKILLS, text="Languages: Rust · Databases: PostgreSQL")
            variant.validation_report_json = {**report, "suggestions": [DRAFT, invented]}
    assert (await client.post(path + "/render", json=selection([1]))).status_code == 409


async def test_contact_can_be_omitted_and_restored_independently_of_default(archive):
    client, paths, _ = archive
    without = await revise(client, paths["v11"], selection([0, 1], contact=None))
    assert without["validation_report_json"]["contact_source_doc_id"] is None
    for field in ("rendered_markdown", "rendered_html"):
        assert "Reese Reed" not in without[field] and "reese@example.test" not in without[field]
        assert DRAFT["text"] in without[field]
    restored = await revise(client, "/api/variants/" + without["id"], selection([0, 1]))
    assert_downloads(restored, "draft")


@pytest.mark.parametrize(
    "version,change",
    [
        ("v4", "wording"),
        ("v8", "withdraw"),
        ("v9", "contact"),
        ("v10", "wording"),
        ("v11", "revision"),
        ("v11", "withdraw"),
        ("v12", "revision"),
        ("v12", "withdraw"),
    ],
)
async def test_stale_history_remains_downloadable_but_cannot_be_resaved(
    archive, test_env, version, change
):
    client, paths, history = archive
    path = paths[version]
    if change == "withdraw":
        response = await client.put(
            "/api/claims/tests/permissions", json={"use": "private", "excluded": []}
        )
        response.raise_for_status()
    else:
        async with test_env[0].begin() as db:
            if change == "contact":
                (await db.get(SourceDocument, UUID(CONTACT))).confirmed_at = None
            elif change == "revision":
                # Only the inherited fingerprint changes, not the printable originals.
                (await db.get(ProfileClaim, "role")).as_of = date(2025, 2, 1)
            else:
                (await db.get(ProfileClaim, "tests")).claim_text = "Added unit tests."
    stale = (await client.get(path)).raise_for_status().json()
    assert stale["evidence_status"] == "stale"
    assert_downloads(stale, CASES[version][0])
    body = selection(CASES[version][3])
    assert (await client.post(path + "/render", json=body)).status_code == 409
    assert len((await client.get(history)).json()) == LAST_ARCHIVED_VERSION


async def test_pre_v4_exports_are_read_only(archive):
    client, paths, history = archive
    for version in ("v1", "v2", "v3"):
        path = paths[version]
        saved = (await client.get(path)).raise_for_status().json()
        assert_downloads(saved, "original")
        assert saved["evidence_status"] == "unknown"
        response = await client.post(path + "/render", json=selection([]))
        assert response.status_code == 409
        assert "Build a new resume" in response.json()["detail"]
    assert len((await client.get(history)).json()) == LAST_ARCHIVED_VERSION
