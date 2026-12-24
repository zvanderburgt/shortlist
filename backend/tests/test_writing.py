"""Synthetic, local checks of first-download wording and saved edit replay."""

import pytest

from app.db.models import ProfileClaim
from app.prompts.loader import load_prompt
from app.resume.composition import admissible
from app.resume.writing import (
    Suggestion,
    achievement_summary,
    automatic,
    polish,
    profile_line,
    supported,
)
from tests.test_drafting import bullet, verdict, warm
from tests.test_experience_variants import record
from tests.test_variants import completion
from tests.test_variants import setup as variant_setup

setup = variant_setup


def example(action, title="Software Developer · Toronto"):
    return {
        "group": "billing",
        "originals": [
            dict(category="project", kind="bullet", claim_text=action),
            dict(category="project", kind="heading", claim_text="Billing"),
            dict(category="role", kind="heading", claim_text=title, date_range="2015 – Present"),
        ],
    }


def test_summary_uses_only_selected_action_and_its_own_heading():
    rows = {
        "activity": example("Built APIs in Python."),
        "result": example("Achieved a 12.5% reduction in median API latency.", "Engineer"),
        "unsent": example("Cut response time by 50%.", "Director"),
    }
    item = achievement_summary(rows, ["activity", "result"])
    assert item == Suggestion(
        kind="summary",
        source_ids=["result"],
        text="Engineer who reduced median API latency by 12.5%.",
    )
    assert automatic(item, rows) and supported(item, rows, []) and admissible(item, rows, [])
    assert not supported(item, rows, ["reduced median API latency"])
    assert not admissible(item, rows, ["reduced median API latency"])
    assert achievement_summary(rows, ["activity"]).text == (
        "Software Developer with experience building APIs in Python."
    )
    rows["result"]["originals"][-1]["claim_text"] = "Analyst"
    assert not automatic(item, rows) and not admissible(item, rows, [])


@pytest.mark.parametrize(
    "fact,summary,unsafe",
    [
        ("Co-designed payment APIs", "who co-designed payment APIs", "who designed payment APIs"),
        (
            "Helped reduce latency from 300 ms to 50 ms",
            "who helped reduce latency from 300 ms to 50 ms",
            "who reduced latency from 300 ms to 50 ms",
        ),
        (
            "Cut storage from 5 MB to 1 MB in a pilot",
            "who cut storage from 5 MB to 1 MB in a pilot",
            "who cut storage from 5 Mb to 1 MB in a pilot",
        ),
        (
            "Built APIs for two teams",
            "with experience building APIs for two teams",
            "with 5 years of experience building APIs for two teams",
        ),
    ],
)
def test_scope_must_replay_exactly(fact, summary, unsafe):
    rows = {"a": example(fact, "Engineer")}
    item = achievement_summary(rows, ["a"])
    assert item.text == f"Engineer {summary}."
    assert automatic(item, rows) and admissible(item, rows, [])
    changed = item.model_copy(update={"text": f"Engineer {unsafe}."})
    assert not automatic(changed, rows) and not admissible(changed, rows, [])


@pytest.mark.parametrize(
    "fact",
    [
        "Built by a vendor for the team",
        "Designed jointly by another department",
        "Planned to reduce API latency by 30%",
        "Built a portal. The team handled deployment.",
        "Built APIs for 5 years",
        "Built APIs for alex@example.test",
        "Built APIs for [REDACTED_NAME]",
        "Built APIs for https://example.test",
        "Built APIs for " + "large " * 35 + "teams",
    ],
)
def test_ambiguous_or_private_actions_do_not_generate_a_summary(fact):
    assert achievement_summary({"a": example(fact)}, ["a"]) is None


def test_never_use_a_project_label_or_a_stack_for_a_role_summary():
    row = example("Implemented invoice validation")
    row["originals"][0]["kind"] = "stack"
    assert achievement_summary({"a": row}, ["a"]) is None
    row["originals"][0]["kind"] = "bullet"
    row["originals"].pop()
    assert achievement_summary({"a": row}, ["a"]) is None


@pytest.mark.parametrize(
    "source,expected",
    [
        (
            "Conducted an analysis of logs in order to trace failures.",
            "Analyzed logs to trace failures.",
        ),
        ("Worked in collaboration with QA to test APIs.", "Collaborated with QA to test APIs."),
        ("Was responsible for testing APIs.", "Responsible for testing APIs."),
        ("Conducted a review of 15 pull requests.", "Reviewed 15 pull requests."),
        ("Achieved a 4% increase in test coverage.", "Increased test coverage by 4%."),
    ],
)
def test_complete_local_edits_also_pass_review(source, expected):
    rows = {"a": example(source)}
    item = Suggestion(kind="bullet", source_ids=["a"], text=expected)
    assert polish(source) == expected
    assert automatic(item, rows) and admissible(item, rows, []) and supported(item, rows, [])


@pytest.mark.parametrize(
    "source",
    [
        "Achieved a 20 percentage point increase in test coverage.",
        "Achieved a 0% reduction in costs.",
        "Achieved an estimated 20% reduction in costs.",
        "Achieved a 20% reduction in costs for a pilot.",
        "The team achieved a 20% reduction in costs.",
        "Achieved a 20% reduction in costs and response time.",
        "Achieved a 20% reduction in costs?",
    ],
)
def test_no_metric_reordering_outside_the_single_measure_grammar(source):
    assert polish(source) == source
    item = Suggestion(kind="bullet", source_ids=["a"], text="Reduced costs by 20%.")
    rows = {"a": example(source)}
    assert not automatic(item, rows) and not admissible(item, rows, [])


def test_legacy_profile_and_partial_polish_still_replay():
    rows = {
        "a": example("Conducted a review of APIs on a weekly basis."),
        "s": {"originals": [dict(category="skill", claim_text="Backend: Python, Flask")]},
    }
    line = profile_line(rows["a"], rows["s"])
    assert line == "Software Developer with skills in Python and Flask."
    profile = Suggestion(kind="summary", source_ids=["a", "s"], text=line)
    prior = Suggestion(kind="bullet", source_ids=["a"], text="Conducted a review of APIs weekly.")
    assert automatic(profile, rows) and supported(profile, rows, [])
    assert automatic(prior, rows) and admissible(prior, rows, [])
    assert polish(rows["a"]["originals"][0]["claim_text"]) == "Reviewed APIs weekly."


@pytest.mark.parametrize(
    "task,old,new,fields",
    [
        ("tailor_resume", "v8", "v9", ["job", "claims", "budget"]),
        ("review_resume", "v2", "v3", ["job", "claims", "draft", "page"]),
        ("tailor_resume", "v10", "v11", ["job", "master", "budget"]),
        ("review_resume", "v4", "v5", ["job", "master", "changes", "page"]),
    ],
)
def test_new_prompt_preserves_provider_boundary(task, old, new, fields):
    prompt = load_prompt(task, new)
    assert prompt.prompt_hash != load_prompt(task, old).prompt_hash
    assert (prompt.task_type, prompt.version) == (task, new)
    inputs = {k: "untrusted_" + k + "_value" for k in fields}
    system, user = prompt.render_messages(**inputs)
    assert all(
        v not in system["content"] and user["content"].count(v) == 1 for v in inputs.values()
    )


async def test_verified_first_download_and_reversible_replay(setup, test_env):
    client, _, job, route, _ = setup
    factory, user, *_ = test_env
    facts = record("review", "Lake", "2022 – Present")
    original = "Conducted a review of payment APIs on a weekly basis."
    facts["review"]["claim_text"] = original
    facts["skills"] = dict(
        id="skills",
        category="skill",
        kind="bullet",
        employer_or_context="Skills",
        claim_text="Backend: Python, Flask",
    )
    async with factory.begin() as db:
        for fact in facts.values():
            db.add(ProfileClaim(**fact, user_id=user.id, verified_by_user=True, provenance="owner"))
    await warm(client, route)
    edit = bullet("Reviewed payment APIs weekly.", "review")
    skills = bullet(facts["skills"]["claim_text"], "skills")
    intro = dict(
        kind="summary",
        source_ids=["review"],
        text="Engineer with experience reviewing payment APIs weekly.",
    )
    route.mock(
        side_effect=[
            completion(lines=[edit, skills, intro]),
            verdict("supported", "redundant"),
        ]
    )
    draft = (await client.post(job + "/tailor")).raise_for_status().json()
    report = draft["validation_report_json"]
    applied = report["automatic_suggestions"]
    assert applied == report["reviewed_indices"] == [0] and not report["approved_suggestions"]
    assert report["suggestions"] == [edit] and report["generation"]["locally_filtered"] == 0
    assert intro["text"] in route.calls[1].request.content.decode()
    for field in ("rendered_markdown", "rendered_html"):
        assert intro["text"] not in draft[field] and edit["text"] in draft[field]
        assert "Engineer with skills" not in draft[field] and original not in draft[field]
        assert "Python, Flask" in draft[field]
    path = "/api/variants/" + draft["id"] + "/render"
    body = dict(
        selected_claim_ids=draft["tailoring_plan_json"]["selected_claim_ids"],
        contact_source_doc_id=report["contact_source_doc_id"],
    )
    reverted = (await client.post(path, json=body)).raise_for_status().json()
    assert (
        intro["text"] not in reverted["rendered_markdown"]
        and original in reverted["rendered_markdown"]
    )
    assert reverted["validation_report_json"]["reviewed_indices"] == applied
    path = "/api/variants/" + reverted["id"] + "/render"
    restored = (
        (await client.post(path, json=dict(body, approved_suggestions=applied)))
        .raise_for_status()
        .json()
    )
    assert restored["rendered_markdown"] == draft["rendered_markdown"]
    assert restored["rendered_html"] == draft["rendered_html"]
    assert restored["validation_report_json"]["approved_suggestions"] == applied
    # The verifier vetoed the intro, so it cannot return through a manual revision.
    rejected = await client.post(path, json=dict(body, approved_suggestions=[1]))
    assert rejected.status_code == 409 and route.call_count == 2


def test_summary_cannot_turn_earlier_internship_into_current_identity():
    old = example("Improved deployment speed by 20%.", "Student")
    old["originals"][-1]["date_range"] = "2020 – 2021"
    current = example("Architected and built an importer for 12 suppliers.")
    rows = {"old": old, "new": current}
    intro = achievement_summary(rows, ["old", "new"])
    assert intro.source_ids == ["new"]
    assert intro.text == (
        "Software Developer who architected and built an importer for 12 suppliers."
    )
    current["originals"][0]["claim_text"] = "Maintained a service. Deployed on weekdays."
    assert achievement_summary(rows, ["new", "old"]) is None
