"""Offline selection regressions. All postings, evidence and model replies are synthetic."""

import json

import pytest

from app.resume import assembly, responsibilities
from app.resume.composition import Review, assemble
from app.resume.export import layout
from app.resume.schemas import ContactHeaderSchema


def row(key, text, *, skill=False, role="Lake", project=None):
    def fact(cid, label, category, kind, parent=None):
        return dict(
            id=cid,
            claim_text=label,
            category=category,
            kind=kind,
            employer_or_context=role,
            date_range=None if skill else "2021 – Present" if role == "Lake" else "2017 – 2020",
            parent_id=parent,
        )

    if skill:
        records = [fact(key, text, "skill", "bullet")]
    else:
        records = [
            fact(key, text, "project" if project else "role", "bullet", project or role),
            fact(role, "Analyst", "role", "heading"),
        ]
        if project:
            records.insert(1, fact(project, project, "project", "heading", role))
    return dict(
        id=key, group=project or role, supports=[r["id"] for r in records[1:]], originals=records
    )


# Freeze the rubric independently of the parser. Baselines are selected IDs from
# the pre-6A fitter given these exact rankings, review and two-bullet budgets.
POSTINGS = [
    (
        "GitLab. What you'll do • Build Ruby APIs • Investigate production incidents.",
        ["Build Ruby APIs", "Investigate production incidents"],
        "Ruby",
        "Built Ruby APIs for tenant access",
        "Investigated production incidents using traces",
        ["lead", "generic", "skill"],
    ),
    (
        "Billing engineer. Responsibilities: Test payment workflows. Build Python services.",
        ["Test payment workflows", "Build Python services"],
        "Python",
        "Tested payment workflows before release",
        "Built Python services for nightly invoice processing",
        ["lead", "generic", "skill"],
    ),
    (
        "Accounts payable analyst. Duties:\n- Prepare monthly reports\n- Reconcile vendor invoices",
        ["Prepare monthly reports", "Reconcile vendor invoices"],
        "Excel",
        "Prepared monthly reports for finance",
        "Reconciled vendor invoices against receipts",
        ["lead", "generic", "skill"],
    ),
]


@pytest.mark.parametrize("description,rubric,skill,lead,proof,baseline", POSTINGS)
def test_frozen_selection(monkeypatch, description, rubric, skill, lead, proof, baseline):
    category = "Reporting tools" if skill == "Excel" else "Languages"
    requirements = {"required_skills": [skill]}
    rows = {
        "lead": row("lead", lead),
        "generic": row("generic", "Maintained internal tools"),
        "skill": row("skill", f"{category}: {skill}", skill=True),
        "proof": row("proof", proof),
    }
    ranked = assembly.Selection(selected_claim_ids=["lead", "generic", "skill", "proof"])
    review = Review(supported_indices=[], promote_ids=[], gaps=[])
    header = ContactHeaderSchema()
    budget = assembly.print_height([rows[k] for k in baseline], header)
    monkeypatch.setattr(assembly, "PRINT_LIMIT", budget)
    score = assembly.assessment(requirements, {}, rows.values())
    plan = responsibilities.plan(description, requirements, rows, {})
    outbound = assembly.candidates(rows, score, skill)
    assert {item["id"] for item in outbound} == set(rows)
    edits = [ranked.composition[i].model_dump() for i in review.supported_indices]
    ids, display, _ = assemble(ranked.selected_claim_ids, rows, edits, header, {}, requirements, {})
    assert ids == ["lead", "skill", "proof"]
    assert assembly.print_height(display, header) <= budget
    assert all(r["originals"] == rows[r["id"]]["originals"] for r in display)
    assert assembly.assessment(requirements, {}, rows.values()) == score

    def demonstrated(keys):
        report = responsibilities.report(plan, rows, [rows[k] for k in keys], None)
        work = [item for item in report["items"] if item["kind"] == "work"]
        assert [item["label"] for item in work] == rubric, "extraction regression"
        assert all(item["available"] == "demonstrated" for item in work)
        return [item["label"] for item in work if item["displayed"] == "demonstrated"]

    assert demonstrated(baseline) == rubric[:1]
    assert demonstrated(ids) == rubric, "selection regression"


def test_only_skill_requirement_reproduces_controlled_one_slot_case(monkeypatch):
    rows = {
        "lead": row("lead", "Prepared release notes"),
        "generic": row("generic", "Maintained internal tools"),
        "skill": row("skill", "Languages: Python", skill=True),
        "proof": row("proof", "Built Python services for nightly invoice processing"),
    }
    requirements = {"required_skills": ["Python"]}
    plan = responsibilities.plan("Python required.", requirements, rows, {})
    score = assembly.assessment(requirements, {}, rows.values())
    outbound = assembly.candidates(rows, score, "Python")
    assert next(i for i in outbound if i["id"] == "skill")["section"] == "skill"
    limit = assembly.print_height(
        [rows[k] for k in ("lead", "skill", "proof")], ContactHeaderSchema()
    )
    monkeypatch.setattr(assembly, "PRINT_LIMIT", limit)
    assert assembly.fit(["lead", "generic", "skill", "proof"], rows) == ["lead", "skill", "proof"]
    report = responsibilities.report(plan, rows, [rows["skill"]], None)
    assert (report["items"][0]["available"], report["items"][0]["displayed"]) == (
        "demonstrated",
        "mentioned",
    )


def test_reserve_distinct_examples_before_input_cap_without_changing_wire_schema():
    rows = {str(i): row(str(i), f"Built Python services for client {i}") for i in range(110)}
    rows["late"] = row("late", "Reconciled vendor invoices", project="Billing")
    req = {"required_skills": ["Python"]}
    score = assembly.assessment(req, {}, rows.values())
    old = assembly.candidates(rows, score, "Python")
    assert "late" not in {item["id"] for item in old}
    responsibilities.plan("Build Python services. Reconcile vendor invoices.", req, rows, {})
    pool = assembly.candidates(rows, score, "Python")
    assert len(pool) == 90
    assert "late" in {item["id"] for item in pool[:2]}
    assert all(set(item) == {"id", "section", "text", "context"} for item in pool)
    assert json.loads(json.dumps(rows)) == rows


def test_replace_whole_project_under_same_budget_preserving_earlier_employer(monkeypatch):
    rows = {
        "lead": row("lead", "Maintained internal tools", project="Tools"),
        "extra": row("extra", "Used Excel for planning", project="Tools"),
        "old": row("old", "Audited contracts", role="Harbor"),
        "one": row("one", "Reconciled vendor invoices", project="Finance"),
        "two": row("two", "Prepared monthly reports", project="Finance"),
    }
    req = {"preferred_skills": ["Excel"]}
    plan = responsibilities.plan(
        "Required: Reconcile vendor invoices. Prepare monthly reports. Audit contracts.",
        req,
        rows,
        {},
    )
    score = assembly.assessment(req, {}, rows.values())
    assembly.candidates(rows, score, "Excel")
    header = ContactHeaderSchema()
    limit = assembly.print_height([rows[k] for k in ("lead", "extra", "old")], header)
    monkeypatch.setattr(assembly, "PRINT_LIMIT", limit)
    rows["extra"]["promoted"] = True
    omissions = {}
    ids = assembly.fit(["lead", "extra"], rows, omissions=omissions)
    assert set(ids) == {"old", "one", "two"}
    assert omissions == {"lead": "Page limit", "extra": "Page limit"}
    page = [rows[k] for k in ids]
    assert assembly.print_height(page, header) <= limit
    labels = [str(label) for level, label, _ in layout(page, header)[2] if level == 3]
    assert "Lake" in labels[0] and "Harbor" in labels[1]
    result = responsibilities.report(plan, rows, page, None)
    assert [r["displayed"] for r in result["items"]] == ["demonstrated"] * 3 + ["missing"]
    assert result["items"][-1]["priority"] == "optional_tool"


def test_merge_excerpt_summary_and_revert_recompute_from_rendered_words():
    from app.resume.composition import rewritten

    rows = {
        "a": row("a", "Built dashboards"),
        "b": row("b", "Tested payment APIs"),
    }
    plan = responsibilities.plan("Test payment APIs.", {}, rows, {})
    merged = {"a": rewritten(rows["a"], "Built dashboards and tested payment APIs.")}
    responsibilities.refresh(merged)
    assert merged["a"]["demonstrations"] == rows["b"]["demonstrations"]
    assert not rows["a"]["demonstrations"]
    item = responsibilities.report(plan, rows, list(merged.values()), None)["items"][0]
    assert item["evidence_ids"] == ["b"] and item["displayed_ids"] == ["a"]
    assert item["displayed"] == "demonstrated"
    cut = {"b": rewritten(rows["b"], "Tested workflows")}
    responsibilities.refresh(cut)
    assert not cut["b"]["demonstrations"]
    item = responsibilities.report(plan, rows, list(cut.values()), "Payment APIs")["items"][0]
    assert item["displayed"] == "mentioned" and item["omission_reason"] == "wording"
    item = responsibilities.report(plan, rows, list(rows.values()), None)["items"][0]
    assert item["displayed"] == "demonstrated" and item["omission_reason"] is None


def test_no_credit_for_headings_stacks_other_actions_or_unattributed_highlights():
    rows = {
        "title": row("title", "Maintained forms", project="Build Python services"),
        "stack": row("stack", "Stack: Python services", project="Portal"),
        "other": row("other", "Built dashboards and tested Python services"),
        "highlight": row("highlight", "Built Python services"),
        "unclear": row("unclear", "Built Python services or dashboards"),
        "direct": row("direct", "Built Python services for invoicing"),
        "alt": row("alt", "Developed Python services"),
    }
    rows["stack"]["originals"][0]["kind"] = "stack"
    rows["highlight"]["originals"] = [
        dict(
            rows["highlight"]["originals"][0],
            employer_or_context="Achievements",
            date_range=None,
            parent_id=None,
        )
    ]
    plan = responsibilities.plan("Responsibilities: Build Python services.", {}, rows, {})
    for key in ("title", "stack", "other", "highlight"):
        item = responsibilities.report(plan, rows, [rows[key]], "Python services")["items"][0]
        assert item["available"] == "demonstrated" and item["displayed"] == "mentioned"
        assert item["primary_id"] == "direct" and item["alternate_ids"] == ["alt"]
    report = responsibilities.report(plan, rows, [rows["unclear"]], None)
    assert report["items"][0]["displayed"] == "unresolved"
    assert "invoicing" not in json.dumps(report)


def test_unparseable_and_ambiguous_clauses_keep_fallback_and_report_incomplete():
    rows = {"a": row("a", "Prepared reports"), "b": row("b", "Maintained internal tools")}
    before = assembly.fit(["b", "a"], rows)
    for text in ["Welcome to our company.", "Responsibilities: Maybe prepare reports."]:
        plan = responsibilities.plan(text, {}, rows, {})
        assert assembly.fit(["b", "a"], rows) == before
        report = responsibilities.report(plan, rows, list(rows.values()), None)
        assert report["version"] == 1 and not report["complete"]
        if plan:
            assert report["items"][0]["available"] == "unresolved"
    assert not any(r.get("demonstrations") for r in rows.values())


def test_shared_verbs_named_objects_and_separate_actions_skip_employer_prose():
    posting = (
        "About us: We build and maintain scheduling tools. Design your future with us. "
        "What you’ll do • Design and maintain application programming interfaces (APIs), "
        "background jobs, integrations, and services with clearly defined responsibilities. "
        "• Design and maintain data models, implement database migrations, and optimize queries. "
        "Preferred: Review migration plans. Benefits: Develop your skills on paid training days."
    )
    rows = {
        "api": row("api", "Designed and maintained APIs for a payments team"),
        "model": row("model", "Maintained data models, implemented database migrations"),
        "partial": row("partial", "Maintained services"),
        "indirect": row("indirect", "Designed guides for background jobs"),
    }
    plan = responsibilities.plan(posting, {}, rows, {})
    report = responsibilities.report(plan, rows, list(rows.values()), None)
    labels = {item["label"].casefold(): item for item in report["items"]}
    assert set(labels) == {
        f"{verb} {obj}"
        for verb in ("design", "maintain")
        for obj in (
            "application programming interfaces (apis)",
            "background jobs",
            "integrations",
            "services with clearly defined responsibilities",
            "data models",
        )
    } | {"implement database migrations", "optimize queries", "review migration plans"}
    assert labels["review migration plans"]["priority"] == "preferred"
    for task in (
        "design application programming interfaces (apis)",
        "maintain application programming interfaces (apis)",
        "maintain data models",
        "implement database migrations",
    ):
        assert labels[task]["displayed"] == "demonstrated"
    assert labels["design background jobs"]["displayed"] == "mentioned"
    assert (
        labels["maintain services with clearly defined responsibilities"]["displayed"]
        != "demonstrated"
    )
    start, end = labels["implement database migrations"]["reference"]
    assert "implement database migrations" in posting[start:end]


def test_qualifiers_and_optional_tools_are_not_required_work():
    rows = {
        "proof": row("proof", "Built Python services for invoice processing"),
        "other": row("other", "Built Python services for reporting"),
        "tool": row("tool", "Tools: Docker", skill=True),
    }
    description = "Build Python services for invoice processing. Optional tools: Docker."
    plan = responsibilities.plan(description, {}, rows, {})
    report = responsibilities.report(plan, rows, list(rows.values()), None)
    work, tool = report["items"]
    assert work["evidence_ids"] == ["proof"]
    assert tool["priority"] == "optional_tool" and tool["displayed"] == "mentioned"


def test_ties_review_reasons_and_bounded_extraction_are_deterministic():
    rows = {
        "b": row("b", "Built secure APIs"),
        "a": row("a", "Built secure APIs"),
    }
    description = "Build secure APIs. " + " ".join(f"Review checklist {i}." for i in range(50))
    plan = responsibilities.plan(description, {}, rows, {})
    assert len(plan) == 40
    assert assembly.strongest(rows) == assembly.strongest(dict(reversed(rows.items()))) == ["a"]
    for omission, code in [
        ("Page limit", "page_fit"),
        ("Outside candidate limit", "truncation"),
        ("Not ranked by model", "ranking"),
        ("Similar accomplishment already included", "duplicate"),
    ]:
        rows["a"]["omission"] = omission
        report = responsibilities.report(plan, rows, [], None)
        assert not report["complete"]
        item = report["items"][0]
        assert item["primary_id"] == "a" and item["alternate_ids"] == ["b"]
        assert item["omission_reason"] == code
        assert report["items"][1]["omission_reason"] == "no_eligible_evidence"
    revised = responsibilities.plan(description + " Review inventory.", {}, rows, {})
    assert plan[0]["posting_revision"] != revised[0]["posting_revision"]


def test_aliases_keep_attribution_and_negative_claims_do_not_count():
    rows = {
        "proof": row("proof", "Built JS modules"),
        "title": row("title", "Prepared notes for JS developers"),
        "declined": row("declined", "Never used JS"),
    }
    plan = responsibilities.plan(
        "Required skills: JavaScript.",
        {"required_skills": ["JavaScript"]},
        rows,
        {"JavaScript": ["JS"]},
    )
    report = responsibilities.report(plan, rows, [rows["declined"]], None)
    assert len(report["items"]) == 1
    item = report["items"][0]
    assert item["evidence_ids"] == ["proof"] and item["displayed"] == "missing"


def test_markdown_headings_shared_actions_and_attributes_keep_meaning():
    posting = (
        "## **About us**\nDesign your future.\n## **Responsibilities**\n"
        "* Design, implement, test, and ship payment services, using Python or Go.\n"
        "* Write readable, robust, and secure code. "
        "Review code for clarity, safety and performance.\n"
        "* Investigate build, test, and runtime failures.\n"
        "* Add and improve automated tests, including contract and integration tests.\n"
        "* Optional experience with Docker, Go, or Ruby.\n"
        "## **Benefits**\nUse company discounts."
    )
    rows = {"delivery": row("delivery", "Shipped payment services")}
    items = responsibilities.plan(posting, {}, rows, {})
    tasks = {it["label"].lower() for it in items if it["kind"] == "work"}
    assert tasks == {f"{v} payment services" for v in ("design", "implement", "test", "ship")} | {
        "write readable, robust, and secure code",
        "review code for clarity, safety and performance",
        "investigate build, test, and runtime failures",
        "add automated tests",
        "improve automated tests",
    }
    assert {it["label"] for it in items if it["priority"] == "optional_tool"} == {
        "Docker",
        "Go",
        "Ruby",
    }
    assert len(rows["delivery"]["demonstrations"]) == 1
