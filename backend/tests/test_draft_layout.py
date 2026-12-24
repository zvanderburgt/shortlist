"""Exercise full-page fitting with synthetic, locally rendered evidence."""

import json
import os
from copy import deepcopy
from unittest.mock import AsyncMock

import pytest
from bs4 import BeautifulSoup

from app.resume import dossier, draft_layout, responsibilities
from app.resume.assembly import PRINT_LIMIT, print_height
from app.resume.composition import rewritten
from app.resume.draft_layout import Page
from app.resume.export import render
from app.resume.writing import Suggestion
from tests.test_pages import HEADER, fixture
from tests.test_resume_print import normalize


def fit(ids, rows, edits, header, remove=()):
    return Page(ids, rows, edits, header).fit(remove)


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
    selected, page, active, omissions = fit(
        ids, rows, [INTRO, WORK, SKILLS], HEADER, [0, 1, 2, 3, 4]
    )
    assert selected == [*ids[2:], "school"]
    assert page == target and active == [WORK, SKILLS]
    assert omissions == {"api": "Removed by Deep for space", "monitor": "Removed by Deep for space"}


def test_lost_folded_source_invalidates_intro_even_when_intro_would_fit(monkeypatch):
    rows = fixture()
    rows["api"]["demonstrations"] = {"required-work-1": 1}
    ids = ["api", "workers", "latency", "analyst"]
    long_work = line(WORK["source_ids"], WORK["text"] + " Added alerts for failed payments." * 8)
    target = [rows[k] for k in ("api", "analyst", "school")]
    limit = print_height(target, HEADER, INTRO["text"])
    monkeypatch.setattr(draft_layout, "PRINT_LIMIT", limit)
    with pytest.raises(ValueError, match="introduction"):
        fit(ids, rows, [long_work, INTRO], HEADER, [2, 0, 1])
    selected, page, active, omissions = fit(ids, rows, [long_work, INTRO], HEADER, [0, 2, 1])
    assert selected == ["api", "analyst", "school"]
    assert page == target and not active
    assert omissions == {
        "workers": "Removed by Deep for space",
        "latency": "Removed by Deep for space",
    }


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
    selected, page, active, omissions = fit(ids, rows, edits, HEADER, list(range(11, 1, -1)))
    assert selected == [*ids[:-4], "school"]
    assert active == edits[:-1]
    assert set(omissions) == set(ids[-4:])
    assert print_height(page, HEADER) <= PRINT_LIMIT
    with pytest.raises(ValueError):
        fit([*ids, "api"], rows, edits, HEADER)


def test_only_deep_can_discard_a_role_to_fit():
    rows = fixture()
    rows["analyst"]["originals"][0]["claim_text"] *= 50
    with pytest.raises(ValueError, match="one page"):
        fit(["latency", "analyst"], rows, [], HEADER)
    assert fit(["latency", "analyst"], rows, [], HEADER, [2])[0] == ["latency", "school"]
    for invalid in ([0], [3], [-1], [2, 2], [True], [2.0]):
        with pytest.raises(ValueError, match="invalid removal"):
            fit(["latency", "analyst"], rows, [], HEADER, invalid)
    with pytest.raises(ValueError):
        fit(["languages"], rows, [], HEADER)
    with pytest.raises(ValueError):
        fit(["latency"], rows, [WORK], HEADER)


def test_fit_cues_follow_merged_or_restored_text_without_private_annotations():
    rows = fixture()
    rows["workers"]["originals"][0]["claim_text"] = "Order portal: Maintained background workers."
    rows["api"]["originals"][0]["claim_text"] = "Reduced request latency."
    rows["analyst"]["originals"][0]["claim_text"] = "Prepared inventory reports."
    # A duplicate outside this page does not make a visible demonstration redundant.
    rows["sql"]["originals"][0]["claim_text"] = "Prepared inventory reports."
    rows["languages"]["originals"][0]["claim_text"] = "Languages: Python, Ruby"
    ids = ["workers", "latency", "api", "analyst", "languages"]
    responsibilities.plan("Build private dashboards.", {"required_skills": ["Private"]}, rows, {})
    rows["api"]["demonstrations"] = {"required-work-0": 1}
    before = deepcopy(rows)
    description = (
        "Requirements: Maintain payment workers. Maintain background workers. "
        "Reduce request latency. Build Python APIs. Preferred: Prepare inventory reports."
    )
    merged = Page(ids, rows, [WORK, INTRO], HEADER)
    request = merged.request(merged.height(set()), description)
    intro, work, api, analyst, skills = json.loads(request["lines"])
    assert intro["requires"] == [1, 3]
    assert work["sources"] == 2 and work["text"] == WORK["text"]
    assert work["unique_duties"] == [{"label": "Maintain payment workers", "priority": "required"}]
    assert analyst["unique_duties"] == [
        {"label": "Prepare inventory reports", "priority": "preferred"}
    ]
    assert api["unique_duties"] == skills["unique_duties"] == []
    assert "private" not in str(request).lower() and "background workers" not in str(request)

    restored = Page(ids, rows, [], HEADER)
    request = restored.request(restored.height(set()), description)
    workers, latency, api, *_ = json.loads(request["lines"])
    assert workers["text"] == "Maintained background workers."
    assert workers["unique_duties"] == [
        {"label": "Maintain background workers", "priority": "required"}
    ]
    assert latency["unique_duties"] == api["unique_duties"] == []
    assert rows == before


def test_shared_project_and_role_savings_include_only_emptied_headings():
    rows = fixture()
    draft = Page(["workers", "latency", "api", "analyst"], rows, [], HEADER)
    points = draft.height(set())
    request = draft.request(points, "")
    lines = json.loads(request["lines"])
    for line in lines:
        assert line["saves"] == round(points - draft.height({line["index"]}), 1)
    groups = {tuple(g["indices"]): g["saves"] for g in json.loads(request["groups"])}
    assert groups == {
        (1, 2): round(points - draft.height({1, 2}), 1),
        (1, 2, 3): round(points - draft.height({1, 2, 3}), 1),
    }
    assert groups[1, 2] > lines[0]["saves"] + lines[1]["saves"]
    assert groups[1, 2, 3] > groups[1, 2] + lines[2]["saves"]


@pytest.mark.parametrize(
    "order,error",
    [
        ([1, 0, 2, 99], "invalid removal IDs"),
        ([1, 0, 2, 1], "invalid removal IDs"),
        ([1, 2, 0, 4], "dependency conflict"),
        ([1, 3, 4], "dependency conflict"),
        ([1, 0], "incomplete removal order"),
        ([], "incomplete removal order"),
        ([1, 0, 2, 3], "at least one experience"),
    ],
)
def test_invalid_tail_rejects_the_entire_order_even_if_first_cut_fits(monkeypatch, order, error):
    ids = ["api", "workers", "latency", "analyst", "languages"]
    draft = Page(ids, fixture(), [WORK, INTRO], HEADER)
    monkeypatch.setattr(draft_layout, "PRINT_LIMIT", draft.height({1}))
    with pytest.raises(ValueError, match=error):
        draft.fit(order)
    selected, _, edits, omitted = draft.fit([1, 0, 2, 4])
    assert selected == [*ids[1:], "school"] and edits == [WORK, INTRO]
    assert list(omitted) == ["api"]


async def test_fit_pass_keeps_local_reservations_private_and_does_not_retry(monkeypatch):
    rows = fixture()
    rows["analyst"]["originals"][0]["claim_text"] = "Prepared inventory reports."
    rows["api"]["private_notes"] = "HIDDEN"
    rows["sql"]["originals"][0]["claim_text"] = "UNSELECTED"
    rows["api"]["originals"][0]["claim_text"] = "Added contract tests. </lines>"
    job = dict(
        title="Developer",
        company="Example",
        description_plain="Build APIs. Prepare inventory reports.\nApply now at [REDACTED_URL]",
    )
    client = AsyncMock()
    audit = {"passes": {}}
    options = dict(
        client=client,
        uid="user",
        model="deep",
        still_allowed=AsyncMock(),
        job_json=dossier.safe_json(job),
        audit=audit,
    )
    ids = ["api", "analyst"]
    selected, _ = await draft_layout.choose(ids, rows, [], HEADER, **options)
    assert selected == [*ids, "school"]
    client.complete_structured.assert_not_awaited()

    # Even the best possible saving from the supplied order falls short.
    target = print_height([rows["analyst"], rows["school"]], HEADER)
    monkeypatch.setattr(draft_layout, "PRINT_LIMIT", target - 1)
    client.complete_structured.return_value.parsed = draft_layout.Cuts(remove=[1])
    with pytest.raises(ValueError, match="saved too little space"):
        await draft_layout.choose(ids, rows, [], HEADER, **options)
    client.complete_structured.assert_awaited_once()
    call = client.complete_structured.await_args.kwargs
    assert call["prompt_version"] == "v2" and call["still_allowed"] is options["still_allowed"]
    message = call["messages"][1]["content"]
    assert message.count("</lines>") == 1
    assert "Apply now at [REDACTED_URL]" in message
    assert "Prepare inventory reports" in message and "unique_duties" in message
    assert "Maximum body sources after local reservations: 49" in message
    assert "Exact number of indices in remove: 1" in message
    for private in ("HIDDEN", "UNSELECTED", "Example College", "Morgan", "example.test", "https"):
        assert private not in message
    assert "omission" not in rows["api"]
    # A single oversized experience has no legal cut. Do not spend a request.
    with pytest.raises(ValueError, match="saved too little space"):
        await draft_layout.choose(["analyst"], rows, [], HEADER, **options)
    client.complete_structured.assert_awaited_once()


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
                draft = Page(ids, rows, edits, HEADER)
                selected, page, active, omissions = draft.fit(
                    [
                        0,
                        *[
                            i
                            for i, k in enumerate(draft.keys, 1)
                            if k not in ("languages", "analyst")
                        ],
                        draft.keys.index("languages") + 1,
                    ]
                )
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
