"""Synthetic, offline comparisons of fitted pages and their reversible edits."""

import os

import pytest

from app.resume import pages
from app.resume.assembly import PRINT_LIMIT, print_height
from app.resume.export import render, section
from app.resume.schemas import ContactHeaderSchema
from app.resume.writing import Suggestion, achievement_line

HEADER = ContactHeaderSchema(
    full_name="Morgan Example",
    emails=["morgan@example.test"],
    urls=["example.test/engineering", "example.test/portfolio/projects"],
)
SKILLS = {
    "tools": "Backend: Docker, Kubernetes, Terraform, Prometheus, Grafana, OpenTelemetry, "
    "Elasticsearch, Kibana, RabbitMQ, Jenkins, Buildkite",
    "testing": "Delivery and testing: pytest, Playwright, Cypress, Selenium, "
    "continuous integration and delivery (CI/CD), Jest, Cucumber, Bamboo",
    "languages": "Languages: Python, TypeScript, C#, Java, Ruby, SQL",
    "data": "Database: SQLite, PostgreSQL, Redis, SQL Server, Snowflake",
}


def fixture():
    rows = {}

    def heading(key, title, parent=None):
        return dict(
            id=key,
            category="project" if parent else "role",
            kind="heading",
            employer_or_context="Example Services",
            date_range="2019 – 2021" if key in ("early", "records") else "2021 – Present",
            claim_text=title,
            parent_id=parent,
        )

    def add(key, text, *parents, kind="role"):
        fact = dict(
            id=key,
            category=kind,
            kind="bullet",
            parent_id=parents[0]["id"] if parents else None,
            claim_text=text,
            employer_or_context="Example College" if kind == "education" else "Example Services",
            date_range=parents[0]["date_range"] if parents else None,
        )
        rows[key] = dict(
            id=key,
            originals=[fact, *parents],
            supports=[p["id"] for p in parents],
            group=parents[0]["id"] if parents else kind,
        )

    current = heading("current", "Engineer")
    early = heading("early", "Analyst")
    orders = heading("orders", "Order portal", "current")
    add("latency", "Reduced request latency by 40% across the customer portal.", orders, current)
    add(
        "workers",
        "Maintained background workers for payment processing and documented how operators "
        "could recover interruptions without duplicating transactions. "
        "Added alerts for delayed acknowledgments and a dashboard of retries by payment method.",
        orders,
        current,
    )
    add(
        "api",
        "Added contract tests for invoice endpoints and introduced automated accessibility "
        "checks before publishing new releases to the support team. "
        "Published results in a test report and tracked failures through the release process.",
        heading("billing", "Billing", "current"),
        current,
    )
    add(
        "monitor",
        "Implemented distributed tracing with OpenTelemetry and Grafana to identify slow "
        "dependencies, correlate failed requests and alert the operations team during outages. "
        "Defined service objectives with the platform team and documented escalation paths.",
        heading("monitoring", "Operations", "current"),
        current,
    )
    add(
        "upgrade",
        "Migrated scheduled exports to a multi-tenant reporting service and validated "
        "the resulting files against customer-approved samples before onboarding each region. "
        "Kept existing exports available until the data transfer and access checks were complete.",
        heading("exports", "Exports", "current"),
        current,
    )
    add(
        "analyst",
        "Prepared inventory reports and investigated discrepancies with the accounting team "
        "before month end, documenting corrections for auditors.",
        early,
    )
    add(
        "archive",
        "Built a searchable index of contract renewals so that account managers could "
        "identify upcoming deadlines and resolve disputes across regional offices. "
        "Configured reminders for renewals and tested the notification schedule on test records.",
        heading("records", "Archive", "early"),
        early,
    )
    add(
        "sql",
        "Managed SQL Server deployments, schema migrations and performance tuning for "
        "nightly reconciliation and invoicing workloads.",
        current,
    )
    add(
        "pricing",
        "Implemented a pricing importer for 12 vendors, validating submitted rate sheets "
        "and flagging inconsistent product identifiers before updating the catalog. "
        "Added a review screen to compare each proposed price with the previous published amount.",
        heading("rates", "Vendor rates", "current"),
        current,
    )
    for key, text in SKILLS.items():
        add(key, text, kind="skill")
    add("school", "Bachelor of Science in Information Systems", kind="education")
    rows["school"]["originals"][0]["date_range"] = "2019"
    return rows


def verified_page(rows):
    # Frozen synthetic edits exercise the same compact page as the historical chooser.
    from app.resume.draft_layout import Page

    active = [
        {
            "kind": "bullet",
            "source_ids": ["languages", "data"],
            "text": "Languages: Python, TypeScript, C#, Java, Ruby "
            "· Database: SQLite, PostgreSQL, Redis, Snowflake",
        },
        {
            "kind": "bullet",
            "source_ids": ["tools"],
            "text": "Backend: Docker, Kubernetes, Terraform, Prometheus, "
            "Elasticsearch, Kibana, RabbitMQ, Jenkins",
        },
        {
            "kind": "bullet",
            "source_ids": ["testing"],
            "text": "Delivery and testing: pytest, Playwright, Cypress, Selenium, "
            "continuous integration and delivery (CI/CD)",
        },
    ]
    return Page([k for k in rows if k != "school"], rows, active, HEADER).fit()


def test_recover_both_examples_with_all_seven_existing_bullets_and_dated_context():
    rows = fixture()
    assert print_height(list(rows.values()), HEADER) > PRINT_LIMIT
    selected, page, active, omissions = verified_page(rows)
    assert set(selected) == set(rows)
    assert not omissions
    assert all(pages.valid_skill_edit(Suggestion(**e), rows) for e in active)
    assert any(len(e["source_ids"]) == 2 for e in active)
    assert print_height(page, HEADER) <= PRINT_LIMIT
    assert sum(section(r) == "skill" for r in page) == 3
    markdown, _ = render(page, HEADER)
    for row in rows.values():
        if section(row) == "experience":
            assert row["originals"][0]["claim_text"] in markdown
    assert "Analyst" in markdown and "2019 – 2021" in markdown
    assert "Example College" in markdown and "morgan@example.test" in markdown
    assert "Vendor rates" in markdown
    assert "## Summary" not in markdown


def test_historical_achievement_stays_dated_without_a_sibling():
    rows = {k: row for k, row in fixture().items() if k in ("latency", "workers")}
    summary = achievement_line(rows["latency"])
    assert summary
    lone = {"latency": rows["latency"]}
    assert not pages.move_into_summary(lone, summary, "latency")
    assert "latency" in lone
    assert pages.move_into_summary(rows, summary, "latency") == "latency"
    markdown, _ = render(list(rows.values()), HEADER, summary)
    assert markdown.count("40%") == 1
    assert "Order portal" in markdown and "2021 – Present" in markdown


@pytest.mark.parametrize(
    "original",
    [
        "Learning: SQL, Ruby",
        "Languages: SQL, Ruby (beginner)",
        "Languages: SQL, Ruby, under supervision",
        "Languages: SQL, Ruby, no production experience",
        "Languages: SQL, currently studying Ruby",
        "Languages: SQL, Ruby, limited to school projects",
        "Languages: SQL, Ruby, personal use only",
    ],
)
def test_replay_never_drops_a_qualifier(original):
    rows = fixture()
    rows["languages"]["originals"][0]["claim_text"] = original
    edit = Suggestion(kind="bullet", source_ids=["languages"], text="Languages: SQL")
    assert not pages.valid_skill_edit(edit, rows)


def test_replay_preserves_cited_labels_entries_and_order():
    rows = fixture()
    item = Suggestion(
        kind="bullet",
        source_ids=["languages", "data"],
        text="Languages: Python, Ruby · Database: Redis, SQL Server",
    )
    assert pages.valid_skill_edit(item, rows)
    for ids in [["languages", "languages"], ["languages", "sql"], ["languages", "unknown"]]:
        assert not pages.valid_skill_edit(item.model_copy(update={"source_ids": ids}), rows)
    for text in [
        "Languages: Python, Rust · Database: Redis, SQL Server",
        "Languages: Python, Ruby · Database: Redis, SQL",
        "Languages: Ruby, Python · Database: SQL Server",
        "Languages: Python, Redis · Database: SQL Server",
        "Languages: Python, Ruby, Redis, SQL Server",
    ]:
        assert not pages.valid_skill_edit(item.model_copy(update={"text": text}), rows)


def test_compact_skills_keep_groups_whole_and_attached_to_their_source():
    rows = fixture()
    rows["tools"]["originals"][0]["claim_text"] = (
        "Cloud: AWS (EC2, S3), Terraform, Azure (Functions, Blob Storage), Docker"
    )
    item = Suggestion(
        kind="bullet",
        source_ids=["tools", "languages"],
        text="Cloud: AWS (EC2, S3), Azure (Functions, Blob Storage) · Languages: Python",
    )
    assert pages.valid_skill_edit(item, rows)
    for text in [
        "Cloud: Terraform, Docker · Languages: Python",
        "Cloud: Azure (Functions, Blob Storage), Docker · Languages: Python",
    ]:
        assert pages.valid_skill_edit(item.model_copy(update={"text": text}), rows)
    for text in [
        "Cloud: AWS · Languages: Python",
        "Cloud: EC2, S3 · Languages: Python",
        "Cloud: AWS (EC2) · Languages: Python",
        "Cloud: AWS (S3, EC2) · Languages: Python",
        "Cloud: AWS (EC2, Blob Storage) · Languages: Python",
        "Cloud: AWS (EC2, S3 · Languages: Python",
        "Cloud: Docker, AWS (EC2, S3) · Languages: Python",
        "Tools: AWS (EC2, S3) · Languages: Python",
        "Cloud: Docker · Languages: Python, AWS (EC2, S3)",
    ]:
        assert not pages.valid_skill_edit(item.model_copy(update={"text": text}), rows)


def test_compact_skills_keep_nested_groups_atomic():
    rows = fixture()
    rows["tools"]["originals"][0]["claim_text"] = (
        "Tools: Git, Python (pytest, Django (ORM, REST)), Docker"
    )
    item = Suggestion(
        kind="bullet", source_ids=["tools"], text="Tools: Python (pytest, Django (ORM, REST))"
    )
    assert pages.valid_skill_edit(item, rows)
    assert not pages.valid_skill_edit(
        item.model_copy(update={"text": "Tools: Django (ORM, REST)"}), rows
    )


@pytest.mark.parametrize(
    "entry",
    [
        "AWS (EC2, S3",
        "AWS (EC2, S3))",
        "AWS )(EC2, S3",
        "AWS ()",
        "AWS (, S3)",
        "AWS (EC2, )",
        "AWS (EC2,, S3)",
        "AWS (EC2; S3)",
        "AWS (EC2, ...)",
        "AWS (EC2, etc.)",
        "AWS (TBD)",
        "AWS (Compute: EC2, Storage: S3)",
        "AWS (EC2, S3) and Azure",
        "AWS (EC2, S3) (IAM)",
        "AWS (EC2, beginner)",
        "AWS (EC2, coursework)",
        "AWS (S3, no production experience)",
        "AWS (EC2, S3 (sandbox))",
    ],
)
def test_ambiguous_or_qualified_group_blocks_even_an_edit_omitting_it(entry):
    rows = fixture()
    rows["tools"]["originals"][0]["claim_text"] = f"Tools: Git, {entry}, Docker"
    item = Suggestion(kind="bullet", source_ids=["tools"], text="Tools: Git, Docker")
    assert not pages.valid_skill_edit(item, rows)


def test_compact_skills_cannot_promote_a_project_stack():
    rows = fixture()
    rows["api"]["originals"][0].update(kind="stack", claim_text="Tools: AWS (EC2, S3), Git")
    item = Suggestion(
        kind="bullet",
        source_ids=["languages", "api"],
        text="Languages: Python · Tools: AWS (EC2, S3)",
    )
    assert not pages.valid_skill_edit(item, rows)


def test_final_page_prints_on_both_papers():
    playwright = pytest.importorskip("playwright.sync_api")
    pdf = pytest.importorskip("pymupdf")
    _, page, active, _ = verified_page(fixture())
    assert not any(e["kind"] == "summary" for e in active)
    with playwright.sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        try:
            tab = browser.new_page(offline=True)
            tab.set_content(render(page, HEADER)[1])
            for paper in ("Letter", "A4"):
                with pdf.open(stream=tab.pdf(format=paper, scale=1), filetype="pdf") as doc:
                    assert len(doc) == 1
                    text = " ".join(doc[0].get_text().split())
                    assert "pricing importer for 12 vendors" in text
                    assert "SQL Server deployments" in text
                    assert "Example College" in text
        finally:
            browser.close()
