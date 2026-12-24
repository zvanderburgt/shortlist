import json
import re

import pytest
from bs4 import BeautifulSoup
from sqlalchemy import select

from app.db.models import JobScore, ProfileClaim, SourceDocument
from app.resume.assembly import eligible, validate
from app.resume.export import render
from app.resume.schemas import ContactHeaderSchema
from tests.test_variants import ORIGINAL, completion
from tests.test_variants import setup as variant_setup

setup = variant_setup


def record(prefix, employer, dates):
    context = f"{employer} · Portal"
    role, project = prefix + "role", prefix + "project"
    return {
        key: dict(
            id=key,
            category=category,
            employer_or_context=ctx,
            date_range=period,
            kind=kind,
            parent_id=parent,
            claim_text=text,
        )
        for key, category, ctx, period, kind, parent, text in [
            (role, "role", employer, dates, "heading", None, "Engineer · Toronto"),
            (project, "project", context, dates, "heading", role, "Portal · core developer"),
            (prefix, "project", context, dates, "bullet", project, "Co-designed APIs"),
            (prefix + "stack", "project", context, dates, "stack", project, "Stack: Python"),
        ]
    }


def test_summary_cannot_replace_experience_or_hide_coverage_gaps():
    from app.resume.assembly import gap_flags

    def row(key, context, text):
        fact = dict(
            id=key,
            category="role",
            kind="bullet",
            employer_or_context=context,
            date_range=None,
            claim_text=text,
        )
        return {"originals": [fact], "supports": []}

    summary = row("s", "Summary", "Rust")
    exp = row("e", "Lake", "Built APIs in Go")
    rows = {"s": summary, "e": exp}
    with pytest.raises(ValueError, match="experience bullet"):
        validate(["s"], rows)
    visible = [summary, row("e", "Lake", "Built APIs")]
    assert gap_flags({"required_skills": ["Rust", "Go"]}, {}, rows, visible, "APIs in Go") == [
        "Required · not shown · Rust"
    ]


def test_project_priority_and_verified_highlights():
    facts = record("a", "Lake", "2022 – Present") | record("b", "Lake", "2022 – Present")
    facts["aproject"].update(claim_text="Search", date_range="2022")
    facts["a"]["claim_text"] = "Search: Protected API contracts"
    facts["bproject"]["parent_id"] = "arole"
    highlight = dict(
        facts["arole"],
        kind="bullet",
        employer_or_context="KEY ACHIEVEMENTS",
        date_range=None,
        claim_text="Supported three teams",
    )
    rows = [{"originals": [facts[k], facts[k + "project"], facts["arole"]]} for k in "ab"] + [
        {"originals": [highlight]},
        {"originals": [dict(highlight, category="skill", claim_text="SQL")]},
    ]
    markdown, html = render(rows, ContactHeaderSchema())
    assert "\n## Key Achievements\n" in markdown
    for output in (markdown, html):
        assert output.count("Search") == 1
        assert (
            output.index("Protected API contracts")
            < output.index("Portal")
            < output.index("Technical Skills")
        )


def test_bound_project_evidence_and_chronology():
    claims = record("a", "Old", "2020 – March 2024") | record("b", "New", "2024 – Present")
    claims.update(record("c", "Middle", "2020 – September 2024"))
    from datetime import datetime
    from types import SimpleNamespace

    def library():
        return eligible(
            [
                SimpleNamespace(
                    **c, source_doc_id=None, provenance="owner", updated_at=datetime.now()
                )
                for c in claims.values()
            ],
            {},
            {},
            [],
            set(),
        )

    rows = library()
    ids = ["a", "b", "c", "astack", "bstack", "cstack"]
    validate(ids, rows)
    for output in render([rows[k] for k in ids], ContactHeaderSchema()):
        assert output.index("New") < output.index("Middle") < output.index("Old")
        assert output.count("Portal · core developer") == 3
        assert "2024 – Present" in output and output.count("Stack: Python") == 3
    del claims["arole"]
    assert "a" not in library()


async def test_candidates_beyond_matches_and_parent_recheck(setup, test_env):
    from tests.test_drafting import bullet, outline

    client, _, job, route, _ = setup
    factory, user, *_ = test_env
    claims = record("a", "Forest", "2024 – Present")
    async with factory() as db:
        for c in claims.values():
            db.add(ProfileClaim(**c, provenance="owner", user_id=user.id, verified_by_user=True))
            await db.flush()
        score = await db.scalar(select(JobScore))
        score.breakdown_json = {
            "required": {"matches": {"Python": ["astack", "foreign", "different"]}},
            "preferred": {"matches": {"APIs": ["a", "draft"]}},
        }
        doc = await db.scalar(select(SourceDocument))
        doc.constraints_json = {"banned_facts": ["Rust"]}
        await db.commit()
    route.mock(
        side_effect=[
            outline("a"),
            completion(lines=[bullet(claims["a"]["claim_text"], "a")]),
        ]
    )
    response = await client.post(job + "/tailor")
    assert response.status_code == 201, response.text
    assert route.call_count == 2
    for call in route.calls:
        message = json.loads(call.request.content)["messages"][1]["content"]
        assert sorted(re.findall(r"^- \[([^\]]+)\] ", message, re.MULTILINE)) == ["a", "real"]
        assert "Stack (context only) | Stack: Python" in message
        assert "Rust" not in message
    url = "/api/variants/" + response.json()["id"] + "/render"
    body = {"selected_claim_ids": ["a"]}
    assert (await client.post(url, json=body)).status_code == 201
    async with factory() as db:
        doc = await db.scalar(select(SourceDocument))
        doc.constraints_json = {"banned_facts": ["CORE developer"]}
        await db.commit()
        assert (await client.post(url, json=body)).status_code == 409
        doc.constraints_json = {}
        role = await db.get(ProfileClaim, "arole")
        role.verified_by_user = False
        await db.commit()
    assert (await client.post(url, json=body)).status_code == 409
    assert route.call_count == 2


async def test_master_and_separate_skills_only_verified_source_lines(setup):
    from tests.test_career_record import MASTER, extract
    from tests.test_drafting import bullet, outline

    client, _, job, route, _ = setup
    master = await extract(client, MASTER)
    route.mock(
        return_value=completion(
            claims=[
                dict(category="skill", employer_or_context="General Skills", claim_text=text)
                for text in ("Python, SQLite", "Invented AWS")
            ]
            + [dict(category="education", employer_or_context="Lake College", claim_text="Diploma")]
        )
    )
    skills = await extract(
        client, "Technical Skills\nPython, SQLite\nEducation\nLake College\nDiploma"
    )
    for c in master + skills:
        assert (await client.post("/api/claims/" + c["id"] + "/verify", json={})).is_success
    prefs = {
        "resume_sources": [master[0]["source_doc_id"], skills[0]["source_doc_id"]],
        "resume_contact": "",
    }
    assert (await client.put("/api/profile", json={"preferences": prefs})).is_success
    work = bullet(master[2]["claim_text"], master[2]["id"])
    skill = bullet(skills[0]["claim_text"], skills[0]["id"])
    route.reset()
    route.mock(side_effect=[outline(master[2]["id"]), completion(lines=[work, skill])])
    result = await client.post(job + "/tailor")
    assert result.status_code == 201, result.text
    assert route.call_count == 2
    for call in route.calls:
        sent = json.loads(call.request.content)["messages"][1]["content"]
        for phrase in (
            "Invented AWS",
            "Used Rust",
            "Private server",
            "Private application",
            "Diploma",
        ):
            assert phrase not in sent
        assert "Stack: Python" in sent
        assert "Python, SQLite" in sent
    for key in ("rendered_html", "rendered_markdown"):
        text = result.json()[key]
        for phrase in (
            "Technical Skills",
            "Python, SQLite",
            "Pine",
            "Calendar · co-designed",
            "Education",
            "Diploma",
        ):
            assert phrase in text
        assert "AWS" not in text and "Alex Maple" not in text
    stack = master[3]
    manual = await client.post(
        "/api/variants/" + result.json()["id"] + "/render",
        json={"selected_claim_ids": [master[2]["id"], stack["id"], skills[0]["id"]]},
    )
    assert manual.is_success, manual.text
    for key in ("rendered_html", "rendered_markdown"):
        assert "Stack: Python" in manual.json()[key]
    assert route.call_count == 2
    invalid = bullet(skills[1]["claim_text"], skills[1]["id"])
    route.mock(return_value=completion(lines=[work, invalid]))
    assert (await client.post(job + "/tailor")).status_code == 409
    assert route.call_count == 3
    assert len((await client.get(job + "/variants")).json()) == 2


@pytest.mark.parametrize(
    "text",
    [
        "Engineer at Lake\n- Built APIs\nSales at Elm\n- Sold widgets",
        "- Engineer at Lake\n  - Built APIs\n- Sales at Elm\n  - Sold widgets",
        "• Engineer at Lake\n\t• Built APIs\n• Sales at Elm\n\t• Sold widgets",
    ],
)
def test_prose_evidence_cannot_cross_employers(text):
    from types import SimpleNamespace as Obj

    from app.resume.assembly import Source

    source = Source(Obj(redacted_text=text))
    heading = Obj(
        kind="heading",
        category="role",
        employer_or_context="Lake",
        claim_text="Engineer",
        date_range=None,
        parent_id=None,
    )
    claims = {"lake": heading}
    item = Obj(
        kind="bullet",
        category="role",
        employer_or_context="Lake",
        claim_text="Built APIs",
        date_range=None,
        parent_id="lake",
    )
    assert source.supports(item, claims)
    item.claim_text = "Sold widgets"
    assert not source.supports(item, claims)
    item.parent_id = None
    item.employer_or_context = "Engineer at Lake"
    assert not source.supports(item, claims)


def test_all_skills_survive_former_candidate_cap():
    from app.resume.dossier import master

    rows = {
        str(i): {
            "id": str(i),
            "supports": [],
            "group": "skill",
            "originals": [
                dict(
                    category="skill",
                    kind="bullet",
                    claim_text="SQL" if i == 30 else f"Preferred {i}",
                    employer_or_context="Skills",
                    id=str(i),
                    parent_id=None,
                )
            ],
        }
        for i in range(31)
    }
    markdown, ids = master(rows)
    assert set(ids) == set(rows)
    assert "[30] SQL" in markdown


async def test_manual_project_stack_follows_bullets_and_needs_same_entry(setup):
    from tests.test_drafting import bullet, warm

    client, _, job, route, _ = setup
    result = await client.post(
        "/api/claims/experience",
        json={
            "kind": "project",
            "title": "Calendar",
            "details": "Built filters\nMaintained search\nStack: Python",
        },
    )
    assert result.is_success, result.text
    ids = [c["id"] for c in result.json()["claims"]]
    for cid in ids:
        await client.post("/api/claims/" + cid + "/verify", json={})
    await warm(client, route)
    route.mock(
        return_value=completion(
            lines=[
                bullet("Built filters", ids[0]),
                bullet("Maintained search", ids[1]),
            ]
        )
    )
    result = await client.post(job + "/tailor")
    assert result.is_success, result.text
    assert "Stack: Python" not in result.json()["rendered_markdown"]
    url = "/api/variants/" + result.json()["id"] + "/render"
    revised = (await client.post(url, json={"selected_claim_ids": ids})).raise_for_status().json()
    for key in ("rendered_html", "rendered_markdown"):
        output = revised[key]
        assert (
            output.index("Built filters")
            < output.index("Maintained search")
            < output.index("Stack: Python")
        )
    assert (
        await client.post(url, json={"selected_claim_ids": ["real", ids[-1]]})
    ).status_code == 409
    assert route.call_count == 1


async def test_contact_approval_and_stale_preference_before_provider(setup):
    from tests.test_drafting import bullet, outline

    client, _, job, route, _ = setup
    doc = (
        await client.post(
            "/api/intake/scrub-preview",
            json={"raw_text": "Notes\n## Private notes\nhttps://internal.example.test"},
        )
    ).json()
    key = doc["source_doc_id"]
    await client.post(
        "/api/intake/documents/" + key + "/confirm",
        json={"redacted_sha256": doc["redacted_sha256"], "confirm_redaction_reviewed": True},
    )
    route.mock(side_effect=[outline("real"), completion(lines=[bullet(ORIGINAL)])])
    response = await client.post(job + "/tailor")
    assert response.is_success
    assert "internal.example.test" not in response.json()["rendered_html"]
    assert all("internal.example.test" not in call.request.content.decode() for call in route.calls)
    await client.put("/api/profile", json={"preferences": {"resume_contact": key}})
    assert (await client.post(job + "/tailor")).status_code == 409
    assert route.call_count == 2


async def test_explicit_manual_source_allows_verified_legacy_entries(setup, test_env):
    from tests.test_drafting import bullet, warm

    client, _, job, route, _ = setup
    async with test_env[0]() as db:
        (await db.get(ProfileClaim, "real")).provenance = None
        await db.commit()
    await client.put("/api/profile", json={"preferences": {"resume_sources": ["manual"]}})
    await warm(client, route)
    route.mock(return_value=completion(lines=[bullet(ORIGINAL)]))
    draft = (await client.post(job + "/tailor")).raise_for_status().json()
    assert ORIGINAL in draft["rendered_markdown"]


async def test_private_descendants_and_local_degree(setup):
    from tests.test_career_record import MASTER, extract
    from tests.test_drafting import bullet, outline

    client, _, job, route, _ = setup
    route.mock(return_value=completion(claims=[]))
    source = (
        MASTER
        + """
## Project library (code-level detail)
### Projects
Private prototype
## Do not claim (draft)
- Unverified release
## Projects
Public prototype
## Education
**Bachelor of Science** — Lake College · May 2020"""
    )
    claims = await extract(client, source)
    prompt = json.loads(route.calls[-1].request.content)["messages"][-1]["content"]
    assert "Public prototype" in prompt
    for phrase in ["Private prototype", "Unverified release", "Lake College"]:
        assert phrase not in prompt
    degree = claims[-1]
    assert degree["date_range"] == "May 2020"
    for c in claims:
        assert (await client.post("/api/claims/" + c["id"] + "/verify", json={})).is_success
    work = claims[2]
    route.reset()
    route.mock(
        side_effect=[
            outline(work["id"]),
            completion(lines=[bullet(work["claim_text"], work["id"])]),
        ]
    )
    result = (await client.post(job + "/tailor")).raise_for_status().json()
    assert route.call_count == 2
    for call in route.calls:
        for phrase in (
            "Private prototype",
            "Unverified release",
            "Lake College",
            "Bachelor of Science",
        ):
            assert phrase not in call.request.content.decode()
    for field in ("rendered_markdown", "rendered_html"):
        for part in ("Bachelor of Science", "Lake College", "May 2020"):
            assert result[field].count(part) == 1


def test_education_and_private_evidence_require_exact_public_source():
    from types import SimpleNamespace as Obj

    from app.resume.assembly import Source

    text = """## Education
Lake College — Bachelor of Science, May 2020
## Project library (code-level detail)
### Skills
- Secret tool"""
    source = Source(Obj(redacted_text=text))
    fact = dict(
        kind="bullet",
        category="education",
        employer_or_context="Lake College",
        claim_text="Bachelor of Science",
        date_range="May 2020",
        parent_id=None,
    )
    assert source.supports(Obj(**fact), {})
    for field in ("claim_text", "date_range", "employer_or_context"):
        assert not source.supports(Obj(**(fact | {field: "different"})), {})
    assert not source.supports(
        Obj(**(fact | {"category": "skill", "claim_text": "Secret tool"})), {}
    )


async def test_private_coverage_tracks_revision_and_library(setup, test_env):
    from app.db.models import Job
    from tests.test_drafting import bullet, warm

    client, _, job, route, _ = setup
    async with test_env[0]() as db:
        posting = await db.scalar(select(Job))
        posting.extracted_json = {
            "required_skills": ["PostgreSQL", "SQL and data modeling"],
            "preferred_skills": ["GitLab CI/CD", "Snowflake"],
        }
        fact = await db.get(ProfileClaim, "different")
        fact.claim_text = "Used SQL and GitLab CI/CD"
        await db.commit()
    await warm(client, route)
    route.mock(return_value=completion(lines=[bullet(ORIGINAL)]))
    result = (await client.post(job + "/tailor")).raise_for_status().json()
    assert result["gap_flags_json"] == [
        "Required · partial, not shown · SQL and data modeling",
        "Preferred · no direct match · Snowflake",
        "Preferred · not shown · GitLab CI/CD",
    ]
    assert "Snowflake" not in route.calls[-1].request.content.decode()
    url = "/api/variants/" + result["id"] + "/render"
    revision = (await client.post(url, json={"selected_claim_ids": ["real", "different"]})).json()
    assert revision["gap_flags_json"] == [
        "Required · partial · SQL and data modeling",
        "Preferred · no direct match · Snowflake",
    ]
    assert "Snowflake" not in revision["rendered_html"] + revision["rendered_markdown"]
    async with test_env[0]() as db:
        (await db.get(ProfileClaim, "different")).verified_by_user = False
        await db.commit()
    revised = (await client.post(url, json={"selected_claim_ids": ["real"]})).json()
    assert "Preferred · no direct match · GitLab CI/CD" in revised["gap_flags_json"]
    assert route.call_count == 1


def test_mixed_private_boundaries_and_nested_constraints():
    from app.resume.constraints import separate_notes

    for heading in (
        "Private notes",
        "**Confidential:**",
        "## Confidential",
        "## Private notes (draft) v2",
        "## Private notes for Acme",
    ):
        public, limits = separate_notes(f"""{heading}
Skills
- Secret tool
### Do not claim
- Sole ownership
**Safe to claim:**
Still private
#### Detail
Skills
Hidden
## Experience
Public
## Gaps
- Unknown
Safe to claim:
- Python APIs""")
        assert public.splitlines() == ["## Experience", "Public", "- Python APIs"]
        assert limits == {"banned_facts": ["Sole ownership"], "open_questions": ["Unknown"]}


def test_plain_education_stops_before_experience():
    from app.resume.grouping import master_experience

    prose, items = master_experience(
        "Education\nBachelor of Science — Lake College, 2010\nExperience\n"
        "MBA Summer Associate — Example, 2012"
    )
    assert [item.claim_text for item in items] == ["Bachelor of Science"]
    assert "MBA Summer Associate — Example, 2012" in prose


async def test_latest_education_is_local_and_omitted_skills_stay_available_for_revision(
    setup, test_env
):
    from app.db.models import Job
    from tests.test_drafting import bullet, outline

    client, _, job, route, _ = setup
    async with test_env[0]() as db:
        posting = await db.scalar(select(Job))
        posting.extracted_json = {"required_skills": ["Bachelor degree", "SQL"]}
        for key, date in [
            ("Bachelor of Science", "2010"),
            ("Certificate", "2025"),
            ("SQL", None),
            ("Java", None),
            ("Go", None),
            ("Ruby", None),
        ]:
            db.add(
                ProfileClaim(
                    id=key,
                    user_id=posting.user_id,
                    verified_by_user=True,
                    provenance="owner",
                    category="education" if date else "skill",
                    employer_or_context="School" if date else "Skills",
                    date_range=date,
                    claim_text=key,
                )
            )
        await db.commit()
    lines = [bullet(ORIGINAL), *(bullet(k, k) for k in ("Java", "Go", "Ruby"))]
    route.mock(side_effect=[outline("real"), completion(lines=lines)])
    result = (await client.post(job + "/tailor")).raise_for_status().json()
    for call in route.calls:
        prompt = call.request.content.decode()
        assert (
            "- [SQL] " in prompt
            and "Bachelor of Science" not in prompt
            and "Certificate" not in prompt
        )
    ids = result["tailoring_plan_json"]["selected_claim_ids"]
    assert ids == ["real", "Java", "Go", "Ruby", "Certificate"]
    assert "Required · not shown · SQL" in result["gap_flags_json"]
    revision = await client.post(
        "/api/variants/" + result["id"] + "/render",
        json={"selected_claim_ids": ["real", "Bachelor of Science", "SQL"]},
    )
    assert revision.is_success, revision.text
    assert not revision.json()["gap_flags_json"]
    assert route.call_count == 2


def test_blank_contact_lines_cannot_be_approved_or_printed():
    blank = {"full_name": "  ", "phones": [" "], "urls": [""], "approved_for_export": True}
    assert not ContactHeaderSchema.approved(blank)
    header = ContactHeaderSchema(**blank, emails=[" test@example.test ", ""])
    markdown, html = render([], header)
    assert markdown == "# Resume\n\ntest@example.test\n"
    assert BeautifulSoup(html, "html.parser").header.p.get_text(strip=True) == "test@example.test"


async def test_first_download_preserves_earlier_role_and_specialty_and_reverts(setup, test_env):
    from tests.test_drafting import bullet, verdict, warm

    client, _, job, route, _ = setup
    factory, user, *_ = test_env
    records = record("recent", "Lake", "2024 – Present") | record("old", "Lake", "2021 – 2024")
    for key in ("recentproject", "recent", "recentstack"):
        records[key]["date_range"] = "2023 – Present"
    records["recent"]["claim_text"] = (
        "Architected and lead development of a routing service for 4 departments (IT, HR, Sales)"
    )
    records["old"]["claim_text"] = "Managed PostgreSQL migrations"
    records["backend"] = dict(
        id="backend",
        category="skill",
        kind="bullet",
        employer_or_context="Skills",
        claim_text="Backend: Python, Flask, Redis",
    )
    records["highlight"] = dict(
        id="highlight",
        category="role",
        kind="bullet",
        employer_or_context="Key Achievements",
        claim_text=records["recent"]["claim_text"],
    )
    async with factory() as db:
        for item in records.values():
            db.add(ProfileClaim(**item, user_id=user.id, verified_by_user=True, provenance="owner"))
        await db.commit()
    await warm(client, route)
    corrected = records["recent"]["claim_text"].replace("and lead", "and led")
    lines = [
        bullet(corrected, "recent"),
        bullet(records["old"]["claim_text"], "old"),
        bullet(records["backend"]["claim_text"], "backend"),
    ]
    route.mock(side_effect=[completion(lines=lines), verdict("supported")])
    response = await client.post(job + "/tailor")
    assert response.status_code == 201, response.text
    draft = response.json()
    report = draft["validation_report_json"]
    ids = draft["tailoring_plan_json"]["selected_claim_ids"]
    assert {"old", "backend", "recent"} <= set(ids)
    assert "highlight" not in ids
    assert report["generation"]["ranked"] == 3
    assert report["generation"]["sent"] > 3
    assert report["reviewed_indices"] == [0]
    assert any("project start" in w for w in report["editorial"])
    assert any("count of departments" in w for w in report["editorial"])
    assert report["automatic_suggestions"] == [0]
    assert report["approved_suggestions"] == []
    assert "Engineer with skills in Python, Flask and Redis." not in draft["rendered_markdown"]
    for key in ("rendered_markdown", "rendered_html"):
        assert "and led development" in draft[key]
        assert "and lead development" not in draft[key]
    original = await client.post(
        "/api/variants/" + draft["id"] + "/render", json={"selected_claim_ids": ids}
    )
    assert "and lead development" in original.json()["rendered_markdown"]
    assert route.call_count == 2


async def test_generic_summary_and_unsafe_paraphrase_are_omitted(setup, test_env):
    from tests.test_drafting import bullet, warm

    client, _, job, route, _ = setup
    factory, user, *_ = test_env
    records = record("a", "Acme", "2022 – Present")
    records["a"]["claim_text"] = "Migrated services from Java to Python."
    records["skills"] = dict(
        id="skills",
        category="skill",
        kind="bullet",
        employer_or_context="Skills",
        claim_text="Backend: Flask, Redis",
    )
    async with factory() as db:
        for item in records.values():
            db.add(ProfileClaim(**item, user_id=user.id, verified_by_user=True, provenance="owner"))
        await db.commit()
    await warm(client, route)
    route.mock(
        return_value=completion(
            lines=[
                dict(kind="summary", source_ids=["a"], text="Managed 400 servers."),
                bullet("Migrated services to Java.", "a"),
                bullet(records["skills"]["claim_text"], "skills"),
            ],
        )
    )
    draft = (await client.post(job + "/tailor")).raise_for_status().json()
    assert "Engineer with skills in Flask and Redis." not in draft["rendered_markdown"]
    assert "Migrated services from Java to Python." in draft["rendered_markdown"]
    assert "400 servers" not in str(draft)
    assert draft["validation_report_json"]["rejected_suggestions"] == 2
    assert draft["validation_report_json"]["generation"]["locally_filtered"] == 2
    assert route.call_count == 1
