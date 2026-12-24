"""Exercise full-page fitting with synthetic, locally rendered evidence."""

import os
from copy import deepcopy

import pytest
from bs4 import BeautifulSoup

from app.resume import draft_layout, responsibilities
from app.resume.assembly import PRINT_LIMIT, print_height
from app.resume.composition import rewritten
from app.resume.draft_layout import fit
from app.resume.export import render
from app.resume.writing import Suggestion
from tests.test_pages import HEADER, fixture
from tests.test_resume_print import normalize


def line(keys, text, kind="bullet"):
    return Suggestion(kind=kind, source_ids=keys, text=text).model_dump()


SKILLS = line(["languages", "data"], "Languages: Python, Ruby · Database: Redis, SQL Server")
WORK = line(
    ["workers", "latency"],
    "Maintained payment workers and reduced request latency by 40% across the customer portal.",
)
INTRO = line(
    ["latency", "analyst"], "Engineer with experience in reporting and payments.", "summary"
)


def test_replay_keeps_every_citation_and_immutable_heading_in_writer_order():
    rows = fixture()
    rows["highlight"] = deepcopy(rows["tools"])
    rows["highlight"].update(id="highlight", group="achievements")
    rows["highlight"]["originals"][0].update(
        id="highlight",
        category="metric",
        employer_or_context="Achievements",
        claim_text="Won award.",
    )
    ids = ["analyst", "api", "workers", "latency", "highlight", "languages", "data"]
    edits = [INTRO, WORK, SKILLS]
    before = deepcopy((ids, rows, edits))
    selected, page, active, omissions = fit(ids, rows, edits, HEADER)
    assert (ids, rows, edits) == before
    assert selected == [*ids, "school"]
    assert active == edits and not omissions
    replay = {k: rows[k] for k in selected}
    for edit in active:
        if edit["kind"] == "bullet":
            primary, *folded = edit["source_ids"]
            replay[primary] = rewritten(rows[primary], edit["text"])
            for key in folded:
                del replay[key]
    assert page == list(replay.values())
    markdown, _ = render(page, HEADER, INTRO["text"])
    assert markdown.index("Engineer · 2021") < markdown.index("Analyst · 2019")
    assert markdown.index("Billing") < markdown.index("Order portal")
    assert "Key Achievements" in markdown and "Won award." in markdown
    assert all(markdown.count(edit["text"]) == 1 for edit in active)
    assert all(rows[k]["originals"][0]["claim_text"] not in markdown for k in ("latency", "data"))
    assert (
        rows["latency"]["originals"][0]["claim_text"]
        in render([rows[k] for k in selected], HEADER)[0]
    )


def test_required_folded_source_and_earlier_role_survive_optional_detail(monkeypatch):
    rows = fixture()
    responsibilities.plan("Requirements: Reduce request latency.", {}, rows, {})
    assert rows["latency"]["demonstrations"] and not rows["workers"]["demonstrations"]
    ids = ["api", "monitor", "workers", "latency", "languages", "data", "analyst"]
    target = [
        rewritten(rows["workers"], WORK["text"]),
        rewritten(rows["languages"], SKILLS["text"]),
        rows["analyst"],
        rows["school"],
    ]
    monkeypatch.setattr(draft_layout, "PRINT_LIMIT", print_height(target, HEADER))
    selected, page, active, omissions = fit(ids, rows, [INTRO, WORK, SKILLS], HEADER)
    assert selected == [*ids[2:], "school"]
    assert page == target and active == [WORK, SKILLS]
    assert omissions == {"api": "Page limit", "monitor": "Page limit"}


def test_lost_folded_source_invalidates_intro_even_when_intro_would_fit(monkeypatch):
    rows = fixture()
    rows["api"]["demonstrations"] = {"required-work-1": 1}
    ids = ["api", "workers", "latency", "analyst"]
    long_work = line(WORK["source_ids"], WORK["text"] + " Added alerts for failed payments." * 8)
    target = [rows[k] for k in ("api", "analyst", "school")]
    limit = print_height(target, HEADER, INTRO["text"])
    monkeypatch.setattr(draft_layout, "PRINT_LIMIT", limit)
    selected, page, active, omissions = fit(ids, rows, [long_work, INTRO], HEADER)
    assert selected == ["api", "analyst", "school"]
    assert page == target and not active
    assert omissions == {"workers": "Page limit", "latency": "Page limit"}


def test_original_summary_replays_with_or_without_an_intro():
    rows = fixture()
    rows["profile"] = deepcopy(rows["tools"])
    rows["profile"].update(id="profile", group="profile")
    original = "Engineer working on customer portals."
    rows["profile"]["originals"][0].update(
        id="profile", category="role", employer_or_context="Profile", claim_text=original
    )
    intro = line(["profile", "latency"], "Engineer focused on customer portal latency.", "summary")
    for edits in ([], [intro]):
        selected, page, active, _ = fit(["profile", "latency"], rows, edits, HEADER)
        assert selected == ["profile", "latency", "school"]
        assert active == edits
        text = render(page, HEADER, intro["text"] if edits else None)[0]
        assert text.count("## Summary") == 1
        assert (original in text) == (not edits)
        assert (intro["text"] in text) == bool(edits)


def test_count_folded_ids_toward_revision_limit_after_local_education():
    rows = fixture()
    ids, edits = ["latency"], []
    for index in range(49):
        key = f"skill-{index}"
        rows[key] = deepcopy(rows["languages"])
        rows[key]["id"] = key
        rows[key]["originals"][0].update(id=key, claim_text=f"Tools: Tool{index}")
        ids.append(key)
    for start in range(1, 50, 5):
        keys = ids[start : start + 5]
        edits.append(line(keys, " · ".join(rows[k]["originals"][0]["claim_text"] for k in keys)))
    selected, page, active, omissions = fit(ids, rows, edits, HEADER)
    assert selected == [*ids[:-4], "school"]
    assert active == edits[:-1]
    assert set(omissions) == set(ids[-4:])
    assert print_height(page, HEADER) <= PRINT_LIMIT
    with pytest.raises(ValueError):
        fit([*ids, "api"], rows, edits, HEADER)


def test_cannot_discard_a_role_or_import_a_different_source_to_fit():
    rows = fixture()
    rows["analyst"]["originals"][0]["claim_text"] *= 50
    with pytest.raises(ValueError, match="one page"):
        fit(["latency", "analyst"], rows, [], HEADER)
    with pytest.raises(ValueError):
        fit(["languages"], rows, [], HEADER)
    with pytest.raises(ValueError):
        fit(["latency"], rows, [WORK], HEADER)


def test_full_draft_prints_all_visible_text_on_letter_and_a4():
    playwright = pytest.importorskip("playwright.sync_api")
    pdf = pytest.importorskip("pymupdf")
    rows = fixture()
    ids = ["languages", "data", *(k for k in rows if k not in ("languages", "data", "school"))]
    tools = line(["tools"], "Backend: Docker, Kubernetes, Terraform, Prometheus, Grafana, Jenkins")
    with playwright.sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        try:
            tab = browser.new_page(offline=True)
            for edits in ([SKILLS, INTRO], [SKILLS, INTRO, WORK, tools]):
                selected, page, active, omissions = fit(ids, rows, edits, HEADER)
                assert {"analyst", "school", "languages", "data"} <= set(selected)
                assert SKILLS in active
                assert bool(omissions) == (WORK not in edits)
                summary = INTRO["text"] if INTRO in active else None
                assert bool(summary) == (WORK in edits)
                assert print_height(page, HEADER, summary) <= PRINT_LIMIT
                html = render(page, HEADER, summary)[1]
                expected = normalize(BeautifulSoup(html, "html.parser").body.get_text())
                tab.set_content(html)
                for paper in ("Letter", "A4"):
                    with pdf.open(stream=tab.pdf(format=paper, scale=1), filetype="pdf") as doc:
                        assert len(doc) == 1
                        assert normalize(doc[0].get_text()) == expected
        finally:
            browser.close()
