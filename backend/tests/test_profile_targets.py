import pytest
from pydantic import ValidationError

from app.resume.schemas import ProfilePreferencesSchema


def test_profile_targets_are_optional_and_separate_from_constraints():
    prefs = ProfilePreferencesSchema(min_salary_cad="70K", legacy="keep")
    assert not prefs.require_salary and prefs.target_salary_min_cad is None
    updated = ProfilePreferencesSchema.model_validate(
        dict(prefs.model_dump(), target_salary_min_cad="85.5K", target_salary_max_cad="100,000")
    )
    assert updated.min_salary_cad == 70000
    assert updated.target_salary_min_cad == 85500
    assert updated.target_salary_max_cad == 100000
    assert updated.model_dump()["legacy"] == "keep"


@pytest.mark.parametrize(
    "fields",
    [
        {"target_salary_min_cad": 1, "target_salary_max_cad": 0},
        {"target_salary_min_cad": -1},
        {"target_salary_max_cad": True},
        {"desired_seniority": ["unknown"]},
        {"preferred_work_modes": ["unknown"]},
    ],
)
def test_invalid_targets(fields):
    with pytest.raises(ValidationError):
        ProfilePreferencesSchema.model_validate(fields)
