"""Local distance estimates, commute weighting, privacy and salary formats."""

import json
from datetime import date

import pytest
import respx
from pydantic import ValidationError

from app.jobs.commute import distance
from app.jobs.schemas import ExtractedJob, ManualJob
from app.jobs.scoring import baseline, hard_rules
from app.resume.schemas import CandidateProfileUpdateRequest, ProfilePreferencesSchema
from tests.conftest import _make_client_for_user
from tests.test_jobs import BASE, completion


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("85,000", 85000),
        ("85000", 85000),
        ("85K", 85000),
        (" 85.5 k ", 85500),
        ("CAD $85,000.00", 85000),
        ("0.001k", 1),
        (85000, 85000),
        ("", None),
    ],
)
def test_salary(raw, expected):
    assert ProfilePreferencesSchema(min_salary_cad=raw).min_salary_cad == expected


@pytest.mark.parametrize("value", ["85,00", "85KK", "-2K", "2.3", "NaN", True, "1e5", "85k+"])
def test_salary_invalid(value):
    with pytest.raises(ValidationError):
        ProfilePreferencesSchema(min_salary_cad=value)


def score(place, unit="minutes", override=None, mode="hybrid", targets=None):
    profile = CandidateProfileUpdateRequest(
        preferences={
            "hometown": "Kitchener, ON",
            "commute_radius": 30,
            "commute_unit": unit,
            "target_locations": targets or ["Toronto, ON"],
        }
    )
    job = ExtractedJob(
        location=place, work_mode=mode, required_skills=[], preferred_skills=[], role_family=None
    )
    posting = ManualJob(**BASE, commute_minutes=override)
    assert not hard_rules(posting, job, profile.preferences, date.today())
    return baseline(job, profile, [], posting=posting)


def test_soft_commute():
    assert 4 < distance("Kitchener", "Waterloo, Ontario, Canada") < 6
    assert 490 < distance("Toronto, ON", "Montreal, QC") < 530
    near = score("Waterloo, ON")
    over = score("Waterloo, ON", override=35)
    far = score("Ottawa, ON")
    unknown = score("Somewhere")
    assert near["commute"]["source"] == "rough_drive"
    assert over["commute"]["credit"] == pytest.approx(30 / 35)
    assert over["commute"]["source"] == "manual"
    assert unknown["commute"]["credit"] is None
    assert score("Toronto, ON")["practical"]["location"] is True
    assert (
        score("Toronto, ON")["points"]["practical"]
        > score("Toronto, ON", targets=["Ottawa, ON"])["points"]["practical"]
    )
    points = [result["points"]["practical"] for result in [near, over, unknown, far]]
    assert all(a > b for a, b in zip(points, points[1:], strict=False))
    assert score("Ottawa, ON", mode="remote")["commute"] is None
    km = score("Waterloo, ON", "km")["commute"]
    assert km["estimate"] == km["straight_line_km"]


async def test_local_preferences_not_sent(test_env):
    factory, user, _, cfg = test_env
    async with _make_client_for_user(factory, user, cfg) as client, respx.mock() as router:
        assert "Kitchener, ON" in (await client.get("/api/profile/locations")).json()
        centres = (await client.get("/api/profile/locations/centres")).json()
        assert len(centres["Kitchener, ON"]) == 2
        saved = await client.put(
            "/api/profile",
            json={
                "preferences": {
                    "hometown": "Kitchener, ON",
                    "target_locations": ["Ottawa, ON"],
                    "min_salary_cad": "85.5K",
                    "commute_radius": 30,
                }
            },
        )
        assert saved.json()["preferences"]["min_salary_cad"] == 85500
        route = router.post(cfg.llm_base_url + "/chat/completions").mock(
            return_value=completion(location="Waterloo, ON", work_mode="hybrid", salary_max=90000)
        )
        result = await client.post("/api/jobs/manual", json=BASE | {"commute_minutes": 35})
        breakdown = result.json()["score"]["breakdown_json"]
        assert breakdown["commute"]["estimate"] == 35
        assert breakdown["practical"]["salary"] is True
        sent = json.loads(route.calls[0].request.content)
        assert all(value not in str(sent) for value in ("Kitchener", "commute_minutes", "85500"))
