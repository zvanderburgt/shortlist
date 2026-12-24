"""Exercise the real layout with synthetic evidence. Browser dependencies are optional."""

import os
import re
from datetime import datetime
from types import SimpleNamespace

import pytest
from bs4 import BeautifulSoup

from app.resume.assembly import PRINT_LIMIT, eligible, print_height, section
from app.resume.export import render
from app.resume.schemas import ContactHeaderSchema
from tests.test_experience_variants import record

PRICING = "Built a Python pricing engine that reconciled vendor rates across 18 markets."
CASES = ("standard", "stress", "earlier-last", "a4", "long", "pricing-before", "pricing-swap")


def example(case):
    stress = case not in ("standard", "long", "a4")
    facts = record("a", "Cedar Systems", "2023 – Present") | record(
        "b", "Pine Analytics", "2019 – 2023"
    )
    facts.update(record("c", "Cedar Systems", "2023 – Present"))
    del facts["crole"]
    facts["cproject"].update(parent_id="arole", claim_text="Reports · contributor")
    for key in ("c", "cproject", "cstack"):
        facts[key]["employer_or_context"] = "Cedar Systems · Reports"
    texts = [
        "Implemented subscription renewal and refund workflows in Python "
        "with tests for duplicate and delayed payment events.",
        "Collaborated with support engineers to trace incidents across "
        "services and document recovery procedures.",
        "Added request validation and integration tests for recurring "
        "payments and account changes in the customer portal.",
        "Developed scheduled reports with finance analysts and automated "
        "reconciliation of nightly invoice imports.",
        "Maintained background workers and added structured logs for failed "
        "imports and unexpected file formats.",
        "Created an accessible React interface for browsing reports and "
        "saving frequently used filters.",
        "Designed reusable TypeScript components for responsive reporting "
        "screens in collaboration with design.",
        "Developed dashboards and role-based access controls for internal "
        "analytics and account reporting.",
    ]
    # Exercise the expanded shortlist with more candidates than a single page can fit.
    texts.extend(
        [
            "Protected the public search API with contract tests in continuous integration "
            "before adding a second endpoint.",
            "Introduced schema migrations and incremental ingestion for nightly vendor "
            "catalog updates, skipping unchanged records.",
            "Added a retry policy to the integration worker and documented how to recover "
            "failed messages without duplicating updates.",
            "Replaced a manual import process with configurable mapping templates and "
            "validated incoming records before deployment.",
        ]
    )
    if case == "a4":
        # Several one-line Letter bullets wrap only on the narrower sheet.
        texts[4] = texts[4].replace("file formats", "data formats")
        texts[6] = texts[6].replace("with design", "with product")
        texts[7] = texts[7].replace("account reporting", "monthly account reporting")
    ids = []
    for i, (project, text) in enumerate(zip("aaacccbbaacc", texts, strict=True)):
        key = str(i)
        ids.append(key)
        facts[key] = facts[project] | dict(
            id=key, claim_text=text + (" Added automated regression checks." if stress else "")
        )
    for key in "abc":
        del facts[key]
        facts[key + "stack"]["claim_text"] = (
            "Stack: Python, Flask, SQLAlchemy, PostgreSQL, Docker, pytest, Redis"
        )
    for i, text in enumerate(
        [
            "Languages: Python, SQL, TypeScript, JavaScript",
            "Backend: Flask, PostgreSQL, SQLAlchemy, Redis",
            "Tools: Docker, pytest, GitHub Actions, Playwright",
            "Frontend: React, CSS Grid, HTML",
            "Bachelor of Science",
        ]
    ):
        key = "s" + str(i)
        if i < 4:
            ids.append(key)
        facts[key] = dict(
            id=key,
            category="skill" if i < 4 else "education",
            kind="bullet",
            parent_id=None,
            employer_or_context="Skills" if i < 4 else "Lake College",
            date_range=None if i < 4 else "May 2019",
            claim_text=text
            + (
                ", deployment automation, integration testing, performance analysis"
                if stress and i < 4
                else ""
            ),
        )
    if case == "long":
        facts["arole"].update(
            claim_text="Principal Engineer for Subscription Operations and Customer Reporting "
            "Services · North American Platform Team",
            date_range="September 2023 – Present",
        )
        facts["aproject"].update(
            claim_text="Account Portal Modernization and Reconciliation for International "
            "Subscription Renewals · Lead Contributor",
            date_range="October 2023 – December 2024",
        )
        for fact in facts.values():
            if fact["parent_id"] == "aproject":
                fact["date_range"] = facts["aproject"]["date_range"]
        facts["s4"]["claim_text"] += (
            " in Computational Statistics and Information Systems Management"
        )
    if case.startswith("pricing"):
        # Freeze a full ranking. A new project costs a heading as well as its proof.
        facts["pricing-project"] = facts["aproject"] | dict(
            id="pricing-project",
            claim_text="Regional pricing · developer",
            employer_or_context="Cedar Systems · Regional pricing",
        )
        facts["price"] = facts["0"] | dict(
            id="price",
            parent_id="pricing-project",
            claim_text=PRICING,
            employer_or_context="Cedar Systems · Regional pricing",
        )
        facts["5"]["claim_text"] = texts[5]
        facts["10"]["claim_text"] = "Added a retry policy to the integration worker."
    rows = eligible(
        [
            SimpleNamespace(**c, source_doc_id=None, provenance="owner", updated_at=datetime.now())
            for c in facts.values()
        ],
        {},
        {},
        [],
        set(),
    )
    header = ContactHeaderSchema(
        full_name="Jordan Example",
        emails=["jordan.example@example.test"],
        phones=["+1 416 555 0110"],
        urls=[
            "https://example.test/portfolio",
            "https://example.test/projects/selected-application-work",
        ],
    )
    summary = None
    if case == "long":
        header.urls.extend(["example.test/portfolio/", "https://example.test/" + "reports" * 20])
    if case in ("long", "a4"):
        summary = "Software engineer building subscription and reconciliation systems in Python."
    if case == "earlier-last":
        ids.sort(key=lambda k: k in ("6", "7"))
    # Preserve the original print calibration cases across workflow changes.
    omit = {
        "pricing-before": {"price"},
        "pricing-swap": {"11", "s3"},
        "long": {"s3"},
        "stress": {"11"},
        "earlier-last": {"7"},
    }.get(case, set())
    selected = [k for k in ids if k not in omit] + ["s4"]
    if case == "pricing-swap":
        selected.append("price")
    if case in ("standard", "a4"):
        selected.extend(["astack", "bstack", "cstack"])
    assert [k for k in selected if k in ids] == [k for k in ids if k in selected]
    result = [rows[k] for k in selected]
    assert len({r["supports"][-1] for r in result if r["supports"]}) == 2
    assert sum(section(r) == "experience" for r in result) >= (5 if stress else 6)
    assert sum(section(r) == "skill" for r in result) >= 3
    assert {"0", "s4"} <= set(selected)
    assert print_height(result, header, summary) <= PRINT_LIMIT
    return result, header, summary


@pytest.mark.parametrize("case", CASES)
def test_fit(case):
    rows, header, summary = example(case)
    for output in render(rows, header, summary):
        assert output.count("example.test/portfolio") == 1
        assert (PRICING in output) == (case == "pricing-swap")
        assert "Bachelor of Science" in output and "Pine Analytics" in output
        if case == "long":
            assert header.urls[-1] in output
            assert "North American Platform Team" in output
            assert "Subscription Renewals · Lead Contributor" in output


def test_a4_can_exhaust_its_budget_first():
    args = example("a4")
    letter = print_height(*args, paper="Letter")
    a4 = print_height(*args, paper="A4")
    assert print_height(*args) > letter
    assert print_height(*args) == pytest.approx(a4 * (279.4 - 32) / (297 - 32))


def test_swap_replaces_detail_under_page_pressure():
    before, header, _ = example("pricing-before")
    after, _, _ = example("pricing-swap")
    added = next(r for r in after if r["id"] == "price")
    assert print_height([*before, added], header) > PRINT_LIMIT
    assert {r["id"] for r in before} - {r["id"] for r in after}


@pytest.fixture(scope="module")
def page():
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        try:
            yield browser.new_page(offline=True)
        finally:
            browser.close()


def normalize(text):
    return re.sub(r"[\s•\u200b]+", "", text)


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("font", ["default", "serif"])
def test_print(page, case, font):
    pdf = pytest.importorskip("pymupdf")
    rows, header, summary = example(case)
    html = render(rows, header, summary)[1]
    body = BeautifulSoup(html, "html.parser").body
    page.set_content(html)
    if font == "serif":
        page.add_style_tag(
            content='body { font-family: "Times New Roman", "Liberation Serif", serif; }'
        )
    for paper in ("Letter", "A4"):
        with pdf.open(stream=page.pdf(format=paper, scale=1), filetype="pdf") as doc:
            assert len(doc) == 1
            sheet = doc[0]
            assert normalize(sheet.get_text()) == normalize(body.get_text())
            for block in sheet.get_text("dict")["blocks"]:
                for line in block["lines"]:
                    assert all(span["size"] >= 10.4 for span in line["spans"])
            words = sheet.get_text("words")
            margin = 16 * 72 / 25.4 - 1  # Allow CSS pixel rounding.
            assert all(
                margin <= w[0] < w[2] <= sheet.rect.width - margin
                and margin <= w[1] < w[3] <= sheet.rect.height - margin
                for w in words
            )
            dates = body.select(".dates")
            assert len(dates) == len(body.select("h3, h4")) + 1  # Include education.
            for date in dates:
                matches = sheet.search_for(date.text)
                assert matches
                for rect in matches:
                    assert any(w[2] < rect.x0 and abs(w[1] - rect.y0) < 2 for w in words)
            measured = max(w[3] for w in words) - min(w[1] for w in words)
            estimate = print_height(rows, header, summary, paper=paper)
            error = estimate - measured
            print(
                f"{case} {font} {paper} estimated {estimate:.2f}, measured {measured:.2f}, "
                f"error {error:+.2f} pt"
            )
            # Default font measurements differed by <1 pt here. Allow one wrap
            # for pixel rounding on another machine, covered by the 18 pt reserve.
            if font == "default":
                assert abs(error) <= 15
                assert measured >= 620
            else:
                # Forced serif substitution may leave extra space, but must
                # not exceed the reserved line in the other direction.
                assert error >= -15
