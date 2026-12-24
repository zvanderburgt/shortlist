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


LOOKUP = "Protected lookup controllers with contract tests."
INFRA = (
    "Built a dependency-free web widget and defined infrastructure for three environments "
    "with Bicep."
)
DEPLOY = (
    "Used GitHub Actions to build the Docker image and deploy the chat API to Azure Container Apps "
    "in development."
)
MERGED = (
    "Protected lookup controllers with contract tests; used GitHub Actions to build the Docker "
    "image and deploy the chat API to Azure Container Apps in development."
)


@pytest.mark.parametrize("project", ["Portal", "Portal · core developer · in development"])
def test_intact_development_sentence_stays_with_its_citation_and_project(project):
    rows = {"a": row(LOOKUP, project), "b": row(f"{INFRA} {DEPLOY}", project)}
    assert safe(edit(DEPLOY, "b"), rows)
    assert safe(edit(MERGED, "a", "b"), rows)
    assert not safe(edit(MERGED, "b", "a"), rows)
    assert not safe(edit(DEPLOY, "a", "b"), rows)
    assert not safe(edit(DEPLOY, "b", kind="summary"), rows)
    assert not safe(edit(INFRA, "b"), rows)
    for altered in (
        MERGED.replace(" in development", ""),
        MERGED.replace("development", "production"),
        MERGED.replace("GitHub Actions", "Bicep"),
        MERGED.replace("build the Docker image and ", ""),
        MERGED.replace("chat API", "lookup controllers"),
        MERGED.replace("deploy the chat API", "monitor the chat API"),
        MERGED.replace("; used", " and used"),
    ):
        assert not safe(edit(altered, "a", "b"), rows)
    rows["b"]["supports"][0] = "other"
    assert not safe(edit(MERGED, "a", "b"), rows)


def test_select_requires_an_actual_project_for_combining_sentences():
    rows = {"a": row(LOOKUP), "b": row(f"{INFRA} {DEPLOY}")}
    for record in rows.values():
        del record["originals"][1]
        del record["supports"][0]
    assert not safe(edit(MERGED, "a", "b"), rows)


@pytest.mark.parametrize(
    "source",
    [
        f"Proposed a rollout. {DEPLOY}",
        f"The vendor supplied a scaffold. {DEPLOY}",
        f"Built a demo with the team. {DEPLOY}",
        f"Built on a scaffold supplied by a partner. {DEPLOY}",
        f"{DEPLOY} Did not ship the API.",
        f"{DEPLOY} Only simulated the deployment.",
        f"{DEPLOY} A colleague delivered the integration.",
        f"{DEPLOY} Documented this as a future goal.",
        f"{DEPLOY} Used it to test the rollout.",
        f"{DEPLOY} Wrote the proposal for the client.",
    ],
)
def test_nearby_qualifiers_actors_and_references_block_sentence_selection(source):
    assert not safe(edit(DEPLOY), {"a": row(source)})


@pytest.mark.parametrize(
    "position,field,value",
    [
        (0, "employer_or_context", "Planned integration"),
        (1, "claim_text", "Portal · shared ownership · in development"),
        (1, "claim_text", "Portal · pilot"),
        (1, "claim_text", "Portal · not in development"),
        (1, "date_range", "Proposed 2023"),
        (2, "employer_or_context", "Unreleased prototype"),
        (2, "claim_text", "Engineer · in development"),
    ],
)
def test_sentence_selection_retains_heading_and_context_limits(position, field, value):
    record = row(f"{INFRA} {DEPLOY}")
    record["originals"][position][field] = value
    assert not safe(edit(DEPLOY), {"a": record})


def test_sentence_selection_blocks_ambiguous_actors_and_referrers_even_without_status_words():
    assert not safe(
        edit("Built reports."), {"a": row("Built reports. A vendor supplied the code.")}
    )
    for text in ("Used it in development.", "Deployed them.", "Tested the same service."):
        assert not safe(edit(text), {"a": row(f"Built reports. {text}")})
    record = row("Built reports. Tested dashboards.", "Portal · in development")
    assert not safe(edit("Tested dashboards."), {"a": record})
    other = "Tested billing services in development."
    assert safe(edit(other), {"a": row(f"{other} Wrote release notes.")})


WORK = (
    "Built two background workers for email notifications and for retrying publication of "
    "approved entries on the Blazor intranet. "
)
WORKERS = (
    WORK + "When a sync fails, a background worker retries it with increasing delays so staff "
    "need not submit the recognition again."
)
SHORT_WORKERS = (
    WORK + "A background worker retries failed syncs with increasing delays so staff need not "
    "resubmit the recognition."
)


def test_retry_compression_is_derived_from_the_entire_record():
    assert len(SHORT_WORKERS) < len(WORKERS)
    assert safe(edit(SHORT_WORKERS), {"a": row(WORKERS)})
    assert not safe(edit(SHORT_WORKERS, kind="summary"), {"a": row(WORKERS)})
    assert not safe(edit(SHORT_WORKERS), {"a": row(WORKERS, "Prototype")})
    assert not safe(edit(SHORT_WORKERS), {"a": row(WORKERS + " Only ran in tests.")})
    assert not safe(edit(WORK.strip()), {"a": row(WORKERS)})
    source = (
        "Implemented three background workers for claims. When a job fails, a background worker "
        "retries it with increasing delays so customers need not submit the claim again."
    )
    compact = (
        "Implemented three background workers for claims. A background worker retries failed "
        "jobs with increasing delays so customers need not resubmit the claim."
    )
    assert safe(edit(compact), {"a": row(source)})


@pytest.mark.parametrize(
    "original,altered",
    [
        ("two", "three"),
        ("approved entries", "entries"),
        ("email notifications", "publication"),
        ("A background worker retries", "Both workers retry"),
        ("A background worker retries", "Staff retry"),
        ("failed syncs", "all syncs"),
        ("increasing delays", "exponential backoff"),
        ("increasing delays", "decreasing delays"),
        ("increasing delays", "5 minute delays"),
        ("staff need not", "staff must"),
        ("staff need not", "customers need not"),
        (" so staff need not resubmit the recognition", ""),
        ("resubmit the recognition", "resubmit the recognition, reducing errors by 50%"),
    ],
)
def test_worker_edit_cannot_change_a_fact(original, altered):
    assert not safe(edit(SHORT_WORKERS.replace(original, altered)), {"a": row(WORKERS)})


@pytest.mark.parametrize(
    "original,altered",
    [
        ("a background worker", "a vendor"),
        ("with increasing delays", "every hour"),
        ("staff", "they"),
        ("the recognition", "the recognition and upload a file"),
    ],
)
def test_retry_transformation_requires_an_unambiguous_source(original, altered):
    source = WORKERS.replace(original, altered)
    proposal = SHORT_WORKERS.replace(original, altered)
    assert not safe(edit(proposal), {"a": row(source)})
