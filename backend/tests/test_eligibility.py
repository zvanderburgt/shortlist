from datetime import date

import pytest
from pydantic import ValidationError

from app.jobs.commute import commute_fit
from app.jobs.criteria import SOFTWARE
from app.jobs.decisions import evaluate
from app.jobs.eligibility import clarification_reasons, hard_rules
from app.jobs.schemas import Facts, ManualJob
from app.resume.schemas import ProfilePreferencesSchema


def posting(title="Software Developer", **values):
    return ManualJob(title=title, company="Example", description="Build products", **values)


@pytest.mark.parametrize(
    "values,expected",
    [
        (dict(salary_max=79999, salary_currency="CAD", salary_period="year"), ["below_min_salary"]),
        (dict(salary_max=80000, salary_currency="CAD", salary_period="year"), []),
        (dict(salary_min=70000, salary_currency="CAD", salary_period="year"), []),
        (dict(salary_max=70000, salary_currency="USD", salary_period="year"), []),
        (dict(salary_max=55, salary_currency="CAD", salary_period="hour"), []),
        (dict(salary_max=70000), []),
        (dict(location="Remote US only"), ["canada_ineligible"]),
        (dict(location="Remote", locations=["Remote (US only)"]), ["canada_ineligible"]),
        (dict(work_mode="onsite"), ["work_mode_conflict"]),
        (dict(seniority="senior"), ["above_max_seniority"]),
        (dict(work_mode="hybrid", location="Ottawa, ON"), ["location_conflict"]),
        (dict(work_mode="hybrid", location="Ottawa, ON", locations=["Waterloo, ON"]), []),
    ],
)
def test_shared_gate(values, expected):
    job = posting(**values)
    prefs = ProfilePreferencesSchema(
        min_salary_cad=80000,
        max_seniority="intermediate",
        hometown="Kitchener, ON",
        commute_radius=30,
    )
    assert hard_rules(job, job, prefs, date.today(), discovery=True) == expected
    result = evaluate(job, SOFTWARE, prefs, "", date.today())
    assert set(expected) <= set(result["reasons"])
    assert (result["decision"] == "reject") == bool(expected)
    if job.locations and not expected:
        assert commute_fit(job, prefs, None)["credit"] == 1


def test_material_unknowns():
    prefs = ProfilePreferencesSchema(min_salary_cad=70000)
    job = posting(work_mode="remote")
    assert clarification_reasons(job, job, prefs) == ["confirm_remote_eligibility"]
    assert clarification_reasons(job, job, prefs, {"countries": ["CA"]}) == []
    prefs.require_salary = True
    job.locations = ["Remote US", "Remote Canada"]
    assert not hard_rules(job, job, prefs, date.today())
    assert clarification_reasons(job, job, prefs) == ["confirm_salary"]
    with pytest.raises(ValidationError):
        Facts(salary_min=2, salary_max=1)


def test_role_conflict_requires_positive_evidence():
    prefs = ProfilePreferencesSchema(
        target_roles=["Software Developer"], avoid_roles=["Sales Engineer"]
    )
    for title in ["Account Executive", "Sales Engineer", "Registered Nurse"]:
        job = posting(title)
        assert hard_rules(job, job, prefs, date.today()) == ["role_conflict"]
    for title in ["Platform Engineer", "Backend Engineer", "Developer, Warehouse Operations"]:
        job = posting(title)
        assert not hard_rules(job, job, prefs, date.today())


def test_executive_titles_and_role_context():
    prefs = ProfilePreferencesSchema(max_seniority="intermediate")
    for title in (
        "VP, Engineering",
        "SVP of Product",
        "Vice-President",
        "Chief Technology Officer",
        "CTO",
        "Head of Engineering",
        "Director of Engineering",
        "Engineering Manager",
        "Dean of Faculty of Music",
        "Associate Dean",
        "Assistant Vice President",
        "Provost",
    ):
        job = posting(title)
        assert "above_max_seniority" in hard_rules(job, job, prefs, date.today()), title
    for title in (
        "Executive Assistant to the VP",
        "Executive Assistant, CEO",
        "Executive Assistant - VP Sales",
        "Administrative Assistant – Dean of Science",
        "Software Engineer - CTO Office",
        "Account Executive",
        "Lead Generation Specialist",
        "Office of the Dean",
        "Dean’s Assistant",
        "Crew Chief",
        "Platform Engineer",
        "Art Director",
    ):
        job = posting(title)
        assert not hard_rules(job, job, prefs, date.today()), title


def test_explicit_global_remote_scope_does_not_require_confirmation():
    prefs = ProfilePreferencesSchema()
    for loc in ("Anywhere in the World", "Remote, Global", "Worldwide"):
        job = posting(location=loc, work_mode="remote")
        assert not clarification_reasons(job, job, prefs)
    job = posting(location="Remote, Global", work_mode="remote", canada_eligible=False)
    assert "canada_ineligible" in hard_rules(job, job, prefs, date.today())
