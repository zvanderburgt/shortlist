"""Synthetic checks for the deterministic half of full-draft verification."""

import pytest

from app.resume.grounding import safe
from app.resume.writing import Suggestion


def row(text, project="orders", role="Engineer", *, group=None):
    return dict(
        group=group or project,
        supports=[project, role],
        originals=[
            dict(category="project", kind="bullet", claim_text=text),
            dict(category="project", kind="heading", claim_text=project),
            dict(category="role", kind="heading", claim_text=role, date_range="2018 – Present"),
        ],
    )


def edit(text, *ids, kind="bullet"):
    return Suggestion(kind=kind, source_ids=list(ids or ("a",)), text=text)


@pytest.mark.parametrize(
    "original, short",
    [
        (
            "Designed and built a configurable ETL pipeline ingesting inventory files from "
            "14+ suppliers across CSV, XML, and fixed-width formats with varying layouts.",
            "Built a configurable inventory pipeline for 14+ suppliers across CSV, XML "
            "and fixed-width files.",
        ),
        (
            "Managed SQL Server administration: Dev/Test/Prod database scripts, deployments, "
            "backups, migrations, and performance tuning.",
            "Managed SQL Server scripts, backups, migrations and performance tuning "
            "across development, test and production.",
        ),
        (
            "Developed a payment service in Python for the checkout portal.",
            "Built a Python payment service.",
        ),
        ("Built a dashboard and maintained payment APIs.", "Maintained payment APIs."),
        (
            "Developed a portal in Python and maintained dashboards for billing.",
            "Built a Python portal and maintained dashboards.",
        ),
        ("Developed reporting tools using Go. Added contract tests.", "Built Go reporting tools."),
        ("Achieved a 12.5% reduction in API latency.", "Cut API latency by 12.5%."),
        ("Conducted a review of 15 pull requests.", "Reviewed 15 pull requests."),
        (
            "Built Postgres APIs serving 1,500 users in 200ms.",
            "Developed Postgres APIs serving 1,500 users in 200ms.",
        ),
    ],
)
def test_natural_compressions(original, short):
    assert safe(edit(short), {"a": row(original)})


def test_standalone_legacy_claims_still_ground_edits_but_do_not_imply_titles():
    fact = dict(
        kind=None,
        category="project",
        employer_or_context="Analyst",
        claim_text="Developed payment APIs using Python.",
    )
    rows = {"a": {"originals": [fact], "group": "legacy", "supports": ["legacy"]}}
    assert safe(edit("Built Python payment APIs."), rows)
    rows["b"] = dict(rows["a"], originals=[dict(fact, claim_text="Tested billing APIs.")])
    assert not safe(edit("Built Python payment APIs; tested billing APIs.", "a", "b"), rows)
    assert not safe(edit("Analyst who built Python payment APIs.", kind="summary"), rows)


@pytest.mark.parametrize(
    "source, proposal",
    [
        ("Used manual and automated tests.", "Automated tests."),
        ("Reviewed dashboards and scheduled jobs.", "Scheduled jobs."),
        ("Built APIs for tools written in Python.", "Built Python APIs."),
        ("Built tools for services in Azure.", "Built tools in Azure."),
        ("Built APIs with review by contractors.", "Built APIs."),
        ("Built APIs and tests for applications using Python.", "Built Python APIs."),
        ("Helped build APIs.", "Built APIs."),
        ("Assisted with API design.", "Designed APIs."),
        ("Designed APIs jointly with another group.", "Designed APIs."),
        ("Co-authored migration scripts.", "Authored migration scripts."),
        ("Built a dashboard and maintained payment APIs.", "Built payment APIs."),
        ("Built a dashboard for monitoring payment APIs.", "Built payment APIs."),
        ("The team launched the platform while I documented it.", "Launched the platform."),
        ("Planned to deploy the app.", "Deployed the app."),
        ("Designed APIs.", "Built APIs."),
        ("Built APIs for a pilot.", "Developed APIs."),
        ("Built APIs. Did not ship them.", "Built APIs."),
        ("Tested but never deployed the portal.", "Deployed the portal."),
        ("Helped migrate billing; did not lead the rollout.", "Did lead the rollout."),
        ("Built internal tools under supervision.", "Built tools."),
        ("Built APIs as an intern.", "Built APIs."),
        ("Developed APIs with a partner.", "Built APIs."),
        ("Built an API, tested by a vendor.", "Tested a vendor."),
        ("Developed workflows for Birch with Python.", "Built workflows for Python with Birch."),
        ("Built APIs in test environments.", "Built APIs."),
        ("Built test APIs.", "Built APIs."),
        ("Managed Dev/Test/Prod releases.", "Managed production releases."),
        ("Built APIs using C++.", "Built C APIs."),
        ("Built APIs in C#.", "Built C++ APIs."),
        ("Built APIs using Go.", "Built APIs in go."),
        ("Built APIs.", "Built production APIs."),
        ("Used Python for reporting.", "Used Python for reporting at Acme."),
        ("Tested Oracle APIs.", "Tested Django APIs."),
        ("Deployed the service to staging.", "Deployed the service to production."),
        ("Migrated services from Oracle to PostgreSQL.", "Migrated services to Oracle."),
        ("Migrated data from A to B.", "Migrated data from B to A."),
        ("Reduced latency from 400 ms to 120 ms.", "Reduced latency from 120 ms to 400 ms."),
        ("Reduced latency by 40 ms.", "Reduced latency by 40%."),
        ("Cut storage from 5 MB to 1 MB.", "Cut storage from 5 Mb to 1 MB."),
        ("Reduced downtime by 0 hours.", "Reduced downtime."),
        ("Reduced errors by 0.5%.", "Reduced errors by 5%."),
        ("Reduced latency by 40% for two services.", "Reduced latency by 40%."),
        ("Reduced latency by up to 50%.", "Reduced latency by 50%."),
        ("Increased throughput to 30%.", "Increased throughput by 30%."),
        ("Reduced costs by 25%.", "Increased costs by 25%."),
        ("Built APIs for 40 users across teams.", "Built APIs for 40 teams."),
        ("Built APIs for 40 users across teams.", "Built APIs for 40 users."),
        ("Built APIs for 40 active users across teams.", "Built APIs for 40 active teams."),
        ("Built APIs for 40 users in Europe.", "Built APIs for 40 users."),
        ("Built APIs for 40+ users.", "Built APIs for 40 users."),
        ("Built APIs for 1,500 users.", "Built APIs for 500 users."),
        ("Built APIs for 40 users.", "Built APIs for 400 users."),
        ("Built APIs for two teams.", "Built APIs for teams."),
        ("Launched in September 2021.", "Launched in September 2023."),
        ("Developed tools for organizations in 2022.", "Built tools for 2022 organizations."),
        ("Achieved a 20 percentage point increase in coverage.", "Increased coverage by 20%."),
        ("Achieved a 0% reduction in costs.", "Reduced costs by 0%."),
        ("Achieved a 20% reduction in costs?", "Reduced costs by 20%."),
    ],
)
def test_rejections_even_if_an_independent_reviewer_would_approve(source, proposal):
    assert not safe(edit(proposal), {"a": row(source)})


def test_multi_source_bullets_bind_each_action_and_require_identical_lineage():
    rows = {"a": row("Developed a portal in Python."), "b": row("Tested the API with pytest.")}
    item = edit("Built a Python portal and tested the API with pytest.", "a", "b")
    assert safe(item, rows)
    assert not safe(edit("Built a portal with pytest and tested the Python API.", "a", "b"), rows)
    assert not safe(edit("Built a Python portal.", "a", "b"), rows)
    assert not safe(edit("Built a Python portal.", "a", "a"), rows)
    assert not safe(edit("Built a Python portal.", "other"), rows)
    rows["b"]["supports"][-1] = "different"
    assert not safe(item, rows)
    rows["b"] = row("Tested the API with pytest.", "other")
    assert not safe(item, rows)


def test_shared_action_never_pools_qualifications():
    item = edit("Built dashboards and reporting tools.", "a", "b")
    rows = {"a": row("Built dashboards."), "b": row("Built reporting tools.")}
    assert safe(item, rows)
    for text in (
        "Helped build reporting tools.",
        "Built two reporting tools.",
        "Tested reporting tools.",
        "Built reporting tools in Python.",
    ):
        rows["b"] = row(text)
        assert not safe(item, rows)


def test_multiple_project_summary_preserves_technology_and_measurement_attribution():
    rows = {
        "a": row("Developed invoice APIs in Python."),
        "b": row("Tested payment services using Go.", "payment"),
        "c": row("Reduced search latency by 35%.", "search"),
    }
    intro = edit(
        "Engineer with experience building Python invoice APIs and testing Go payment services.",
        "a",
        "b",
        kind="summary",
    )
    assert safe(intro, rows)
    assert safe(
        edit(
            "Engineer focused on Python invoice APIs and Go payment services.",
            "a",
            "b",
            kind="summary",
        ),
        rows,
    )
    assert not safe(
        edit(
            "Engineer focused on Go invoice APIs and Python payment services.",
            "a",
            "b",
            kind="summary",
        ),
        rows,
    )
    assert safe(
        edit("Built Python invoice APIs. Cut search latency by 35%.", "a", "c", kind="summary"),
        rows,
    )
    assert not safe(
        edit("Built Go invoice APIs. Tested Python payment services.", "a", "b", kind="summary"),
        rows,
    )
    assert not safe(
        edit(
            "Built Python invoice APIs. Reduced invoice latency by 35%.", "a", "c", kind="summary"
        ),
        rows,
    )
    assert not safe(edit("Built Python payment services.", "a", "b", kind="summary"), rows)
    rows["b"]["summary_eligible"] = False
    assert not safe(intro, rows)
    rows["b"] = row("Tested payment services using Go.", "unreleased prototype")
    assert not safe(intro, rows)
    rows["b"] = row("Tested payment services using Go.", "payment", "Intern")
    assert not safe(intro, rows)


def test_summary_cannot_infer_tenure_title_actor_or_project_status():
    rows = {"a": row("Helped reduce latency from 300 ms to 50 ms.")}
    full = "Engineer who helped reduce latency from 300 ms to 50 ms."
    assert safe(edit(full, kind="summary"), rows)
    for text in (
        full.replace("Engineer", "Senior Engineer"),
        full.replace("who", "with 8 years of experience who"),
        full.replace("helped reduce", "reduced"),
    ):
        assert not safe(edit(text, kind="summary"), rows)
    rows["a"]["originals"][1]["claim_text"] = "Portal · shared ownership"
    assert not safe(edit(full, kind="summary"), rows)


def test_skill_edits_preserve_labels_whole_entries_and_qualifications():
    def skill(text):
        return {"originals": [dict(category="skill", kind="bullet", claim_text=text)]}

    rows = {"a": skill("Tools: Docker, Terraform"), "b": skill("Languages: Rust, C#")}
    combined = edit("Tools: Docker · Languages: C#", "a", "b")
    assert safe(combined, rows)
    assert not safe(edit("Tools: Docker · Languages: C", "a", "b"), rows)
    assert not safe(edit("Tools: Docker · Languages: C#", "a", "b", kind="summary"), rows)
    rows["a"] = skill("Tools: Docker, Terraform (beginner)")
    assert not safe(combined, rows)
    rows["a"] = row("Used Docker.")
    rows["a"]["originals"][0]["kind"] = "stack"
    assert not safe(edit("Used Docker", "a"), rows)
