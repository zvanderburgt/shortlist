"""Private preset lifecycle, local preview and reference outcomes."""

from datetime import date

import pytest
import respx
from pydantic import ValidationError
from sqlalchemy import select

from app.db.models import Job, Listing, LlmRun, ProfileClaim
from app.jobs.criteria import SOFTWARE, Criteria
from app.jobs.decisions import evaluate
from app.jobs.schemas import ManualJob
from app.resume.schemas import ProfilePreferencesSchema
from tests.conftest import _make_client_for_user

PRESETS = "/api/profile/presets"
PROFILE = "/api/profile"
POSTING = dict(company="Example", title="Software Developer", description="C++, C# or Java")


async def test_snapshot_ownership_and_stale_edits(test_env):
    factory, alice, bob, cfg = test_env
    async with (
        _make_client_for_user(factory, alice, cfg) as client,
        _make_client_for_user(factory, bob, cfg) as other,
    ):
        initial = (await client.get(PRESETS)).json()
        software = initial["software"]
        assert not initial["personal"]
        assert len(software["core"]) == 8 and len(software["adjacent"]) == 17
        assert not software["allow_cities"]
        assert (await client.get(PROFILE)).json()["preferences"]["criteria"] is None
        body = dict(name="  My  Backend ", criteria=software)
        saved = (await client.post(PRESETS, json=body)).raise_for_status().json()
        assert saved["revision"] == 1
        path = f"{PRESETS}/{saved['id']}"
        assert (await other.get(PRESETS)).json() == initial
        assert (await other.post(PRESETS, json=body)).status_code == 201
        assert (await other.delete(path + "?revision=1")).status_code == 404
        assert (await other.put(path, json=dict(body, revision=1))).status_code == 404
        assert (await client.post(PRESETS, json=dict(body, name="MY backend"))).status_code == 409
        assert (await client.post(PRESETS, json=dict(body, name="Copy"))).status_code == 201
        result = await client.put(PROFILE, json={"preferences": {"criteria": saved["criteria"]}})
        assert result.json()["preferences"]["criteria"] == software
        edits = dict(name="Renamed", revision=1, criteria=dict(software, match_min_score=78))
        updated = (await client.put(path, json=edits)).json()
        assert updated["revision"] == 2 and updated["name"] == "Renamed"
        assert (await client.put(path, json=edits)).status_code == 409
        assert (await client.delete(path + "?revision=1")).status_code == 409
        assert (await client.delete(path + "?revision=2")).status_code == 204
        assert (await client.get(PRESETS)).json()["software"] == software
        legacy = await client.put(PROFILE, json={"preferences": {"target_roles": ["Tester"]}})
        assert legacy.json()["preferences"]["criteria"] == software
        invalid = await client.put(
            PROFILE, json={"preferences": {"criteria": dict(software, core=[])}}
        )
        assert invalid.status_code == 422
        assert (await client.get(PROFILE)).json() == legacy.json()
        off = await client.put(PROFILE, json={"preferences": {"criteria": None}})
        assert off.json()["preferences"]["criteria"] is None


@pytest.mark.parametrize(
    "changes",
    [
        {"version": 2},
        {"title_include": ["["]},
        {"title_exclude": [".*"]},
        {"level_bands": ["(?=senior)"]},
        {"title_include": ["x{90000}"]},
        {"title_include": ["a" * 321]},
        {"title_include": ["x"] * 33},
        {"match_min_core_hits": 9},
        {"match_min_core_hits": 1},
        {"match_min_score": 101},
        {"allow_cities": ["   "]},
        {"core": [{"name": "C#", "pattern": "C#"}] * 4},
        {"adjacent": [{"name": "React", "pattern": "something else"}]},
        {"api_key": "secret"},
        {"claims": ["private"]},
    ],
)
def test_invalid_criteria(changes):
    with pytest.raises(ValidationError):
        Criteria.model_validate(SOFTWARE.model_dump() | changes)


def preview(title="Software Developer", description="C#", metadata=None, **kwargs):
    job = ManualJob(company="Example", title=title, description=description, **kwargs)
    rules = SOFTWARE.model_copy(update={"allow_cities": ["Kitchener, ON", "St. Jacobs"]})
    prefs = ProfilePreferencesSchema(max_seniority="intermediate", work_modes=[])
    return evaluate(job, rules, prefs, "", date.today(), metadata)


@pytest.mark.parametrize(
    ("title", "reason"),
    [
        ("Internal Platforms Engineer Sr.", "level_excluded"),
        ("Internal Platforms Engineer", "thin_stack_signal"),
        ("Staff Software Developer", "level_excluded"),
        ("Intermediate to Senior Software Developer", "thin_stack_signal"),
        ("Intermediate to Senior Embedded Developer", "title_excluded"),
        ("Intermediate to Senior Staff Developer", "level_excluded"),
        ("Software Developer Intern", "title_excluded"),
        ("Software Engineer III", "level_excluded"),
        ("Account Executive", "title_not_included"),
    ],
)
def test_title(title, reason):
    assert preview(title)["reason"] == reason


@pytest.mark.parametrize(
    ("phrase", "reject"),
    [
        ("Security clearance is mandatory", True),
        ("Protected B clearance required", True),
        ("French and English required", True),
        ("French is an asset", False),
        ("French preferred", False),
        ("No security clearance required", False),
        ("French is not required", False),
    ],
)
def test_requirements(phrase, reject):
    assert bool(preview(description=phrase)["requirements"]) is reject


def test_stack_and_geography():
    strong = "C# React Azure TypeScript Docker Blazor Angular EF Core Kubernetes Python"
    assert preview(description=strong)["stack_score"] == 53
    strong += " SignalR"
    result = preview(description=strong + " React React")
    assert result["stack_score"] == 56 and result["decision"] == "match"
    assert result["region_note"] == "confirm_location"
    three = preview(description=strong.replace("React", "") + " GitHub Actions CI/CD OpenAPI")
    assert three["stack_score"] == 55 and three["decision"] == "watch"
    assert preview(location="Guelph, ON")["reason"] == "outside_commute_band"
    assert (
        preview(
            location="Kitchener, ON",
            work_mode="hybrid",
            metadata={"countries": ["US"], "virtual": True},
        )["reason"]
        == "canada_ineligible"
    )
    assert (
        preview(location="Guelph, ON", work_mode="hybrid", metadata={"virtual": True})["reason"]
        == "outside_commute_band"
    )
    assert preview(location="Cambridge | Kitchener, Ontario")["region_note"] == "Kitchener, Ontario"
    assert preview(location="St Jacobs, ON")["decision"] == "watch"
    assert preview(location="Remote US")["reason"] == "canada_ineligible"
    assert (
        preview(location="Remote US only", description=strong, metadata={"virtual": True})["reason"]
        == "canada_ineligible"
    )
    assert preview(location="Canada")["region_note"] == "confirm_location"
    assert preview(location="Remote Ontario", description=strong)["decision"] == "match"
    assert (
        preview(description=strong, location="US", metadata={"countries": ["US"], "virtual": True})[
            "decision"
        ]
        == "watch"
    )
    assert (
        preview(description=strong + " US residents only", work_mode="remote")["decision"]
        == "reject"
    )


async def test_preview_is_local_and_only_confirmed_aliases_count(test_env):
    factory, alice, bob, cfg = test_env
    async with factory.begin() as db:
        for owner, verified, text in [
            (alice, True, "K8s"),
            (alice, False, "AWS"),
            (bob, True, "Kotlin"),
        ]:
            db.add(
                ProfileClaim(
                    user_id=owner.id,
                    verified_by_user=verified,
                    claim_text=text,
                    category="skill",
                    employer_or_context="Example",
                )
            )
    async with _make_client_for_user(factory, alice, cfg) as client, respx.mock() as mock:
        await client.put(PROFILE, json={"skill_aliases": {"Kubernetes": ["K8s"], "AWS": ["EC2"]}})
        body = {"criteria": SOFTWARE.model_dump(), "posting": POSTING}
        endpoint = PROFILE + "/criteria/preview"
        thin = (await client.post(endpoint, json=body)).json()
        assert thin["stack_score"] == 9 and thin["reason"] == "thin_stack_signal"
        body["posting"] = dict(POSTING, description="Kubernetes Kotlin AWS")
        result = (await client.post(endpoint, json=body)).json()
        assert result["decision"] == "watch" and result["gaps"] == ["AWS", "Kotlin"]
        assert not result["reasons"]
        assert not mock.calls
        async with factory() as db:
            for model in [Listing, Job, LlmRun]:
                assert await db.scalar(select(model)) is None
