"""Synthetic, offline comparisons of fitted pages and their reversible edits."""

import os
from copy import deepcopy

import pytest

from app.resume import pages, responsibilities
from app.resume.assembly import PRINT_LIMIT, assessment, candidates, print_height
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


def compare(rows, requirements=None, aliases=None, *, allowed=lambda item: True):
    requirements, aliases = requirements or {}, aliases or {}
    ids = [k for k in rows if k != "school"]
    description = requirements.get("description_plain", "")
    responsibilities.plan(description, requirements, rows, aliases)
    candidates(rows, assessment(requirements, aliases, rows.values()), description)
    edits = [dict(kind="summary", source_ids=["latency"], text=achievement_line(rows["latency"]))]
    before = deepcopy(rows)
    result = pages.choose(ids, rows, edits, HEADER, requirements, aliases, allowed=allowed)
    assert before == rows
    return result


def test_recover_both_examples_with_all_seven_existing_bullets_and_dated_context():
    rows = fixture()
    assert print_height(list(rows.values()), HEADER) > PRINT_LIMIT
    selected, page, _, omissions, active, diagnostics = compare(rows)
    assert set(selected) == set(rows)
    assert not omissions
    assert diagnostics["summary_source"] is None and diagnostics["page_options"] > 1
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


def test_restricted_sources_cannot_be_used_even_in_a_folded_skill():
    rows = fixture()
    _, page, _, omissions, active, _ = compare(rows, allowed=lambda item: False)
    assert all(e["kind"] != "bullet" for e in active)
    for row in page:
        assert row["originals"] == rows[row["id"]]["originals"]
    assert omissions == {"pricing": "Page limit"}


def test_job_specific_tools_take_priority_over_otherwise_identical_page():
    rows = fixture()
    _, _, _, _, default, _ = compare(rows)
    assert not any("Bamboo" in edit["text"] for edit in default)
    requirements = {
        "required_skills": ["Build automation", "SQL Server"],
        "description_plain": "Maintain Cucumber tests and implement a pricing importer.",
    }
    aliases = {"Build automation": ["Bamboo"]}
    selected, page, _, _, _, _ = compare(rows, requirements, aliases)
    assert {"sql", "pricing", "testing", "data"} <= set(selected)
    text = " ".join(r["originals"][0]["claim_text"] for r in page if section(r) == "skill")
    assert "Bamboo" in text and "Cucumber" in text and "SQL Server" in text
    assert print_height(page, HEADER) <= PRINT_LIMIT


def test_achievement_earns_its_space_without_repeating_or_losing_the_project():
    rows = {k: row for k, row in fixture().items() if k in ("latency", "workers", "school")}
    selected, page, _, _, active, diagnostics = compare(rows)
    assert set(selected) == set(rows)
    assert diagnostics["summary_source"] == "latency"
    assert [e["kind"] for e in active] == ["summary"]
    summary = active[0]["text"]
    markdown, _ = render(page, HEADER, summary)
    assert "Engineer who reduced request latency" in markdown
    assert markdown.count("40%") == 1
    assert "Order portal" in markdown and "2021 – Present" in markdown
    assert print_height(page, HEADER, summary) <= PRINT_LIMIT

    # Losing a demonstrated duty to a summary mention costs more than the introduction earns.
    _, page, _, _, active, diagnostics = compare(
        rows, {"description_plain": "Requirements: Reduce request latency."}
    )
    assert not active and not diagnostics["summary_source"]
    assert "Reduced request latency" in render(page, HEADER)[0]

    del rows["workers"]
    _, page, _, _, active, diagnostics = compare(rows)
    assert not active and not diagnostics["summary_source"]
    assert "Order portal" in render(page, HEADER)[0]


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


def test_final_page_prints_on_both_papers():
    playwright = pytest.importorskip("playwright.sync_api")
    pdf = pytest.importorskip("pymupdf")
    _, page, _, _, active, _ = compare(fixture())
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


def test_one_active_edit_per_moved_achievement_and_no_literal_duplicate():
    rows = {k: row for k, row in fixture().items() if k in ("latency", "workers")}
    source = rows["latency"]["originals"][0]
    source["claim_text"] = "Conducted a review of payment APIs weekly."
    polish = dict(kind="bullet", source_ids=["latency"], text="Reviewed payment APIs weekly.")
    intro = dict(kind="summary", source_ids=["latency"], text=achievement_line(rows["latency"]))
    _, page, _, _, active, diagnostics = pages.choose(
        list(rows), rows, [polish, intro], HEADER, {}, {}, allowed=lambda item: True
    )
    assert active == [intro] and diagnostics["summary_source"] == "latency"
    assert [r["id"] for r in page] == ["workers"]
    literal = dict(intro, text=polish["text"].rstrip("."))
    _, page, _, _, active, diagnostics = pages.choose(
        list(rows), rows, [polish, literal], HEADER, {}, {}, allowed=lambda item: True
    )
    assert active == [polish] and diagnostics["summary_source"] is None
    assert [r["id"] for r in page] == ["latency", "workers"]


def test_original_page_beats_an_approved_edit_losing_a_required_duty():
    rows = {"workers": fixture()["workers"]}
    lead = "Built a portal for processing receipts."
    rows["workers"]["originals"][0]["claim_text"] = lead + " Added automated tests."
    posting = "Add automated tests."
    responsibilities.plan(posting, {}, rows, {})
    candidates(rows, assessment({}, {}, rows.values()), posting)
    assert rows["workers"]["demonstrations"]
    edits = [dict(kind="bullet", source_ids=["workers"], text=lead)]
    _, page, _, _, active, _ = pages.choose(
        ["workers"], rows, edits, HEADER, {}, {}, allowed=lambda item: True
    )
    assert not active
    assert "Added automated tests." in render(page, HEADER)[0]


def test_wrapped_skill_list_drops_duplicate_before_unique_tool():
    rows = fixture()
    tools = "Docker, Kubernetes, Terraform, Prometheus, Grafana, Jenkins, Buildkite, OpenTelemetry"
    rows["tools"]["originals"][0]["claim_text"] = "Backend: Redis, " + tools
    assert not pages.single_skill_line(rows["tools"]["originals"][0]["claim_text"])
    assert pages.single_skill_line("Backend: " + tools)
    ids = ["tools", "data"]
    options = list(pages._skill_options(ids, rows, [rows[k] for k in ids], {}, {}, lambda _: True))
    assert options[0][0]["text"] == "Backend: " + tools


def test_moved_result_is_priced_once_before_optional_stack(monkeypatch):
    from app.resume import assembly

    rows = {k: row for k, row in fixture().items() if k in ("latency", "workers")}
    stack = deepcopy(rows["workers"])
    stack["id"] = "stack"
    stack["originals"][0].update(id="stack", kind="stack", claim_text="Stack: RabbitMQ")
    rows["stack"] = stack
    intro = achievement_line(rows["latency"])
    limit = print_height([rows["workers"]], HEADER, intro)
    assert print_height(list(rows.values()), HEADER) <= limit
    monkeypatch.setattr(assembly, "PRINT_LIMIT", limit)
    monkeypatch.setattr(pages, "PRINT_LIMIT", limit)
    selected, page, _, _, active, details = compare(rows)
    assert details["summary_source"] == "latency"
    assert set(selected) == {"latency", "workers"}
    assert [r["id"] for r in page] == ["workers"]
    assert print_height(page, HEADER, active[0]["text"]) <= limit
