"""Exercise the real layout with synthetic evidence. Browser dependencies are optional."""

import os
import re
from datetime import datetime
from types import SimpleNamespace

import pytest
from bs4 import BeautifulSoup

from app.resume.assembly import eligible, fit, section
from app.resume.export import render
from app.resume.schemas import ContactHeaderSchema
from tests.test_experience_variants import record


def example(stress, earlier_last=False):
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
    if earlier_last:
        ids.sort(key=lambda k: k in ("6", "7"))
    selected = fit(ids, rows, header)
    assert [k for k in selected if k in ids] == [k for k in ids if k in selected]
    result = [rows[k] for k in selected]
    assert len({r["supports"][-1] for r in result if r["supports"]}) == 2
    assert sum(section(r) == "experience" for r in result) >= (5 if stress else 6)
    assert sum(section(r) == "skill" for r in result) >= 3
    assert "s4" in selected
    return render(result, header)[1]


@pytest.mark.parametrize("stress", [False, True])
def test_fit(stress):
    example(stress)


@pytest.mark.parametrize("stress", [False, True])
def test_print(stress):
    html = example(stress)
    playwright = pytest.importorskip("playwright.sync_api")
    pdf = pytest.importorskip("pymupdf")

    def normalize(text):
        return re.sub(r"[\s•\u200b]+", "", text)

    with playwright.sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = browser.new_page()
        page.set_content(html)
        for paper in ("Letter", "A4"):
            with pdf.open(stream=page.pdf(format=paper), filetype="pdf") as doc:
                assert len(doc) == 1
                sheet = doc[0]
                assert normalize(sheet.get_text()) == normalize(
                    BeautifulSoup(html, "html.parser").body.get_text()
                )
                words = sheet.get_text("words")
                bottom = sheet.rect.height - max(w[3] for w in words)
                assert all(
                    40 < w[0] < w[2] < sheet.rect.width - 40
                    and 40 < w[1] < w[3] < sheet.rect.height - 40
                    for w in words
                )
                if paper == "Letter" and not stress:
                    assert bottom <= 155
        browser.close()


def test_earlier_role_survives_page_pressure_when_ranked_last():
    example(True, earlier_last=True)
