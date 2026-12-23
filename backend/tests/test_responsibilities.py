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


# Frozen positive and negative pairs. Measure the actual demonstrated IDs,
# including spurious attributions, independently of mentions or model ranking.
DUTY_PAIRS = [
    (
        "Implement background work",
        ["Built two background workers for receipt processing", "Created background jobs"],
        [
            "Maintained background workers",
            "Built background worker dashboards",
            "Built a monitor for background workers",
            "Planned to build background workers",
            "The operations team built two background workers",
            "Built scripts and the operations team created background workers",
            "Built background workers?",
        ],
    ),
    (
        "Design distributed queue architecture",
        ["Designed distributed queue architecture for dispatch"],
        ["Built two background workers", "Reviewed distributed queue architecture"],
    ),
    (
        "Add automated tests",
        [
            "Wrote automated unit tests",
            "Wrote 12 automated tests",
            "Created contract tests using pytest",
            "Implemented pytest integration tests",
            "First protected billing endpoints with xUnit contract tests and fixture data",
            "First protected lookup controllers with xUnit contract tests and snapshots so "
            "adding an endpoint would not change the responses existing clients expect.",
            "First protected invoice routes with xUnit contract tests and snapshots so "
            "changes would not break clients.",
            "First protected billing endpoints with xUnit contract tests and snapshots so "
            "changes would not break clients.",
        ],
        [
            "Used existing xUnit contract tests",
            "Covered billing with inherited xUnit contract tests",
            "Never protected invoice routes with xUnit tests so changes would not break clients.",
            "Protected invoices with xUnit tests so changes would not break clients?",
            "Protected invoices with existing xUnit tests so changes would not break clients.",
            "Protected endpoints with tests",
            "Protected APIs with QA’s xUnit tests",
            "Protected APIs with existing xUnit tests so edits would not break existing clients.",
            "Protected APIs with xUnit tests so edits would not break clients, but QA wrote them.",
            "Added QA's xUnit tests",
            "Added existing xUnit tests",
            "Covered billing with xUnit tests and fixtures already in place",
            "Covered billing with xUnit tests and fixtures QA wrote",
            "Protected billing with xUnit tests and fixtures so changes would not break "
            "clients, but did not write the tests.",
            "Wrote manual tests using reports from Jest",
            "Wrote tests using reports from Jest",
            "Wrote manual tests with pytest",
            "Wrote manual contract tests",
            "Added documentation for automated tests",
            "Built a dashboard and QA wrote automated tests",
            "Reviewed mockups, the test team wrote automated tests",
            "Proposed adding automated tests",
            "Added automated tests or fixtures",
            "Ran automated tests",
        ],
    ),
    (
        "Run contract tests in CI",
        [
            "Executed contract tests in CI",
            "Ran contract tests in CI for each release",
            "Ran contract tests with pytest in CI",
        ],
        [
            "Wrote contract tests in CI",
            "Ran contract tests before CI",
            "Ran contract tests in staging before CI",
            "Ran contract tests with pytest before CI",
            "Ran contract tests with pytest and deployed services in CI",
            "Ran contract tests with pytest while QA ran integration tests in CI",
            "Ran contract tests. Deployed services in CI.",
            "Ran contract tests and deployed services in CI",
            "Ran integration tests in CI",
            "Never ran contract tests in CI",
        ],
    ),
    (
        "Write tests for APIs",
        ["Wrote tests for billing APIs", "Wrote integration tests for public APIs"],
        [
            "Wrote tests for API documentation",
            "Wrote tests for documenting APIs",
            "Wrote tests for reports about APIs",
            "Wrote tests for billing while QA wrote tests for APIs",
            "Might write tests for billing APIs",
            "Wrote notes and QA wrote tests for billing APIs",
        ],
    ),
    (
        "Write documentation for APIs",
        ["Wrote API documentation"],
        ["Wrote documentation about API tests", "Wrote API documentation templates"],
    ),
    (
        "Build APIs in Ruby",
        ["Built Ruby APIs", "Built APIs in Ruby", "Built APIs using Ruby"],
        ["Built Ruby dashboards and Go APIs", "Built APIs for Ruby developers"],
    ),
    (
        "Build APIs with Ruby",
        ["Built Ruby APIs", "Built APIs in Ruby"],
        ["Built APIs with reports from Ruby", "Built APIs with Ruby documentation"],
    ),
    (
        "Monitor services in production",
        ["Monitored production services", "Monitored services in production"],
        [
            "Monitored services before production",
            "Monitored production services in staging",
            "Monitored production service dashboards",
        ],
    ),
    (
        "Debug issues in production",
        ["Debugged production issues"],
        ["Debugged issues in staging before production", "QA debugged production issues"],
    ),
    (
        "Design APIs for partners",
        ["Designed partner APIs", "Designed APIs for external partners"],
        ["Designed APIs for partner onboarding", "Designed partner guides for APIs"],
    ),
    (
        "Build dashboards using Grafana",
        ["Built Grafana dashboards", "Built dashboards in Grafana"],
        ["Built dashboards using exports from Grafana", "Built Grafana dashboard templates"],
    ),
    (
        "Optimize queries for performance",
        ["Optimized queries for better performance", "Optimized queries to improve performance"],
        ["Optimized queries for naming consistency", "Optimized queries to measure performance"],
    ),
    (
        "Review indexes for performance",
        ["Reviewed an index for performance", "Reviewed database indices for performance"],
        [
            "Reviewed indexes for naming consistency",
            "Reviewed reports about indexes for performance",
            "Added indexes for performance",
            "Reviewed query plans and documented indexes for performance",
        ],
    ),
    (
        "Reconcile vendor invoices",
        ["Reconciled vendor invoices against purchase orders"],
        [
            "Prepared vendor invoices",
            "Reconciled receipts for vendor invoices",
            "Helped reconcile vendor invoices",
            "Reconciled vendor invoices or credit notes",
            "I would reconcile vendor invoices",
        ],
    ),
]


def test_labeled_evidence_precision_and_recall():
    false_positives, misses = [], []
    for duty, positives, negatives in DUTY_PAIRS:
        expected = set(positives)
        rows = {
            label: row(label, label, role="Harbor" if i % 2 else "Lake")
            for i, label in enumerate(positives + negatives)
        }
        plan = responsibilities.plan(duty, {}, rows, {})
        (item,) = responsibilities.report(plan, rows, list(rows.values()), None)["items"]
        actual = set(item["evidence_ids"]) if item["available"] == "demonstrated" else set()
        assert actual == {key for key, evidence in rows.items() if evidence["demonstrations"]}
        false_positives.extend((duty, extra) for extra in actual - expected)
        misses.extend((duty, missing) for missing in expected - actual)
    assert (false_positives, misses) == ([], [])


def test_qualified_proof_outranks_mentions_before_candidate_limit():
    duty = "Run contract tests in CI"
    rows = {
        str(i): row(str(i), f"Ran contract tests in staging before CI for release {i}")
        for i in range(100)
    }
    rows["proof"] = row("proof", "Ran contract tests with pytest in CI")
    assert "proof" not in {item["id"] for item in assembly.candidates(rows, {}, duty)}
    responsibilities.plan(duty, {}, rows, {})
    assert assembly.strongest(rows) == ["proof"]
    pool = assembly.candidates(rows, {}, duty)
    assert len(pool) == 90 and pool[0]["id"] == "proof"


def test_no_cross_role_qualifier_or_unattributed_demonstration_after_rewrite():
    from app.resume.composition import rewritten

    rows = {
        "local": row("local", "Ran contract tests", role="Harbor"),
        "other": row("other", "Ran integration tests in CI"),
        "tool": row("tool", "CI/CD", skill=True),
        "stack": row("stack", "Ran contract tests in CI", project="Core"),
        "tentative": row("tentative", "Might run contract tests in CI"),
    }
    rows["stack"]["originals"][0]["kind"] = "stack"
    plan = responsibilities.plan("Run contract tests in CI.", {}, rows, {})
    assert not any(evidence.get("demonstrations") for evidence in rows.values())
    (item,) = responsibilities.report(plan, rows, list(rows.values()), "Ran contract tests in CI")[
        "items"
    ]
    assert item["available"] == item["displayed"] == "unresolved"
    assert item["evidence_ids"] == ["tentative"]

    source = {"proof": row("proof", "Built two background workers")}
    plan = responsibilities.plan("Implement background jobs.", {}, source, {})
    changed = {"proof": rewritten(source["proof"], "Maintained two background workers.")}
    responsibilities.refresh(changed)
    assert not changed["proof"]["demonstrations"]
    (item,) = responsibilities.report(plan, source, list(changed.values()), None)["items"]
    assert item["available"] == "demonstrated"
    assert item["displayed"] != "demonstrated" and item["omission_reason"] == "wording"


def test_shared_objects_preserve_conditions_and_references():
    text = (
        "Review indexes and queries for performance. "
        "Add unit, integration and contract tests. Build APIs and background jobs."
    )
    rows = {
        "index": row("index", "Reviewed indexes and queries for performance"),
        "tests": row("tests", "Wrote integration and contract tests"),
        "job": row("job", "Built two background workers"),
        "other": row("other", "Reviewed indexes"),
    }
    plan = responsibilities.plan(text, {}, rows, {})
    items = responsibilities.report(plan, rows, list(rows.values()), None)["items"]
    assert {i["label"]: i["evidence_ids"] for i in items} == {
        "Review indexes for performance": ["index"],
        "Review queries for performance": ["index"],
        "Add unit tests": [],
        "Add integration tests": ["tests"],
        "Add contract tests": ["tests"],
        "Build APIs": [],
        "Build background jobs": ["job"],
    }
    for item in items[:2]:
        start, end = item["reference"]
        assert text[start:end] == "Review indexes and queries for performance"


def test_structured_duty_extraction_against_labeled_postings(record_property):
    # Synthetic provider replies include mistakes and omissions. Each expected
    # set is labeled separately from the reply and the local fallback.
    cases = [
        (
            "Responsibilities: Build APIs Add contract tests. Review indexes.",
            ["Add contract tests", "Build APIs", "Design a queue"],
            {"Build APIs", "Add contract tests", "Review indexes"},
        ),
        (
            "Duties: Reconcile invoices Prepare reports. Benefits: Use our gym.",
            ["Use our gym", "Reconcile invoices", "Prepare reports"],
            {"Reconcile invoices", "Prepare reports"},
        ),
        (
            "Our team will Review contracts. Do not Audit accounts. Monitor deliveries.",
            ["Review contracts", "Audit accounts", "Monitor deliveries"],
            {"Monitor deliveries"},
        ),
        (
            "Preferred: Document migrations Run tests in CI.",
            ["Document migrations", "Run tests in CI"],
            {"Document migrations", "Run tests in CI"},
        ),
        (
            "Build secure services for staff. Maintain client portals.",
            ["Build secure services", "Maintain", "Invented duty"],
            {"Build secure services for staff", "Maintain client portals"},
        ),
    ]
    errors = {}
    for mode in ("local", "structured"):
        extras, misses = [], []
        for description, reply, labeled in cases:
            hints = [{"quote": q, "priority": "required"} for q in reply]
            requirements = {"duties": hints} if mode == "structured" else {}
            plan = responsibilities.plan(description, requirements, {}, {})
            actual = {item["label"] for item in plan}
            extras.extend(actual - labeled)
            misses.extend(labeled - actual)
            for item in plan:
                start, end = item["reference"]
                assert description[start:end] == item["label"]
                assert item["priority"] == (
                    "preferred" if description.startswith("Preferred") else "required"
                )
        errors[mode] = (len(extras), len(misses))
        record_property(mode + "_false_positives", len(extras))
        record_property(mode + "_false_negatives", len(misses))
    assert errors["structured"] == (0, 0)
    # Let the local parser improve without pinning its current mistakes.
    assert errors["local"][0] <= 3 and errors["local"][1] <= 6


def test_partial_untrusted_or_unusable_duties_leave_local_evidence_intact():
    description = "Run contract tests in CI. Do not deploy services."
    rows = {"local": row("local", "Ran contract tests")}
    for duties in [
        None,
        "bad shape",
        [{"quote": 0}, None, {}],
        [{"quote": "Run contract tests", "priority": "required"}],
        [{"quote": "deploy services", "priority": "preferred"}],
    ]:
        plan = responsibilities.plan(description, {"duties": duties}, rows, {})
        (item,) = responsibilities.report(plan, rows, list(rows.values()), None)["items"]
        assert item["label"] == "Run contract tests in CI"
        assert item["available"] == "mentioned" and not rows["local"]["demonstrations"]
