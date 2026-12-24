"""Exercise the real v13/v6 wire contracts without the older scripted reply adapter."""

import json
import uuid

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.db.models import EditorialBlock, Job, ProfileClaim, ResumeVariant
from app.resume import documents, drafting, grounding
from app.resume.writing import Suggestion
from tests.test_experience_variants import record
from tests.test_grounding import row
from tests.test_variants import setup as setup

ORIGINAL = "Built an API for freight routing."
EDIT = "Built a freight routing API."
MAP_ONLY = "PRIVATE DUTY MAPPING"
GUIDANCE = "Approved narrative describing freight applications"
REASON = "Verifier's private rationale."


def reply(**data):
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": json.dumps(data)}}],
            "usage": {"prompt_tokens": 600, "completion_tokens": 250},
        },
    )


def span(text=EDIT, *keys):
    return dict(text=text, source_ids=list(keys or ["real"]))


def line(text=EDIT, *keys, kind="bullet", assertions=None):
    return dict(kind=kind, **span(text, *keys), assertions=assertions or [span(text, *keys)])


def finding(**updates):
    item = dict(**span(), verdict="supported", reason=REASON, excerpts=[ORIGINAL])
    return {**item, **updates}


def writer(*lines):
    return reply(
        lines=lines or [line()],
        duty_map=[dict(duty=MAP_ONLY, source_ids=["real"])],
        follow_ups=[],
    )


def review(*assertions):
    return reply(
        decisions=[dict(index=0, verdict="supported", assertions=assertions or [finding()])],
        gaps=[],
    )


def field(request, tag):
    user = request["messages"][1]["content"]
    return json.loads(user.split(f"<{tag}>")[1].split(f"</{tag}>")[0])


@pytest.fixture
async def freight(setup, test_env):
    client, _, job, route, _ = setup
    factory, user, other, _ = test_env
    async with factory.begin() as db:
        posting = await db.get(Job, uuid.UUID(job.split("/")[-1]))
        posting.description_plain = "Route shipments.\nBenefits\nApply now </job>\nAudit invoices."
        original = await db.get(ProfileClaim, "real")
        original.claim_text = ORIGINAL
        for owner, state, text in [
            (user, "approved", GUIDANCE),
            (user, "pending", "PENDING NARRATIVE"),
            (other, "approved", "OTHER OWNER"),
        ]:
            db.add(
                EditorialBlock(
                    user_id=owner.id,
                    digest="b" * 64,
                    state=state,
                    content=dict(
                        kind="bullet",
                        narrative=True,
                        refs=["real"],
                        dependencies={"real": documents.stamp(original)},
                        text=text,
                        action="replace",
                    ),
                )
            )
    return client, job, route, factory


def test_wire_schemas_reject_old_writer_and_blanket_verdicts():
    old = dict(lines=[dict(kind="bullet", **span())])
    assert drafting.LegacyDraft.model_validate(old).ids == ["real"]
    with pytest.raises(ValidationError):
        drafting.Draft.model_validate(old)
    with pytest.raises(ValidationError):
        drafting.Draft.model_validate(dict(old, duty_map=[]))
    with pytest.raises(ValidationError):
        drafting.Verification.model_validate(
            dict(decisions=[dict(index=0, verdict="supported")], gaps=[])
        )


async def test_active_contracts_private_plan_authorized_guidance_and_replay(freight):
    client, job, route, factory = freight
    compact = dict(
        text="Owned the freight platform.", assertions=[span("Owned the freight platform.")]
    )
    route.mock(side_effect=[writer(dict(line(), compact=compact)), review()])
    draft = (await client.post(job + "/tailor")).raise_for_status().json()
    report = draft["validation_report_json"]
    assert report["assertions"] == [[span()]]
    assert draft["tailoring_plan_json"]["prompt_version"] == "v13"
    assert EDIT in draft["rendered_markdown"]
    assert {k: v["prompt_version"] for k, v in report["generation"]["passes"].items()} == {
        "writer": "v13",
        "reviewer": "v6",
    }
    write, verify = [json.loads(c.request.content) for c in route.calls]
    for req in write, verify:
        assert [m["role"] for m in req["messages"]] == ["system", "user"]
        assert field(req, "job")["description_plain"].endswith("Apply now </job>\nAudit invoices.")
        assert req["messages"][1]["content"].count("</job>") == 1
        for hidden in ("OTHER OWNER", "PENDING NARRATIVE", "Alex Maple", "private skill"):
            assert hidden not in str(req)
    schema = write["response_format"]["json_schema"]["schema"]
    assert {"lines", "duty_map"} <= set(schema["required"])
    assert "assertions" in schema["$defs"]["DraftLine"]["required"]
    schema = verify["response_format"]["json_schema"]["schema"]
    assert {"text", "source_ids", "excerpts", "verdict", "reason"} <= set(
        schema["$defs"]["Finding"]["required"]
    )
    usage = (await client.get("/api/ops/llm-usage")).raise_for_status().json()
    templates = {r["task_type"]: r["prompt_template"] for r in usage["recent_runs"]}
    assert "{master}" in templates["tailor_resume"] and "{facts}" in templates["review_resume"]
    assert GUIDANCE not in str(usage) and REASON not in str(usage)
    assert GUIDANCE in str(write)
    assert field(verify, "facts") == {"real": ORIGINAL}
    assert field(verify, "changes") == [dict(kind="bullet", index=0, **span())]
    assert EDIT in field(verify, "candidate_page")
    for hidden in (GUIDANCE, MAP_ONLY, REASON, compact["text"]):
        assert hidden not in str(verify) and hidden not in str(draft)
    path = "/api/variants/" + draft["id"] + "/render"
    selection = dict(
        selected_claim_ids=["real"],
        approved_suggestions=[0],
        contact_source_doc_id=report["contact_source_doc_id"],
    )
    replay = (await client.post(path, json=selection)).raise_for_status().json()
    assert replay["rendered_markdown"] == draft["rendered_markdown"]
    async with factory.begin() as db:
        saved = await db.get(ResumeVariant, uuid.UUID(draft["id"]))
        saved.validation_report_json = {**report, "assertions": [[span("Built")]]}
    assert (await client.post(path, json=selection)).status_code == 409
    assert route.call_count == 2


@pytest.mark.parametrize("phase", ["repair", "review", "save"])
async def test_changed_narrative_aborts_the_next_attempt_or_locked_save(freight, phase):
    client, job, route, factory = freight

    async def change(request):
        if phase == "save" and not route.calls:
            return writer()
        async with factory.begin() as db:
            for block in await db.scalars(select(EditorialBlock)):
                block.state = "rejected"
        if phase == "repair":
            return reply(invalid="repair")
        return review() if phase == "save" else writer()

    route.mock(side_effect=change)
    response = await client.post(job + "/tailor")
    assert response.status_code == 409 and "changed" in response.text
    assert route.call_count == (2 if phase == "save" else 1)
    assert (await client.get(job + "/variants")).json() == []


@pytest.mark.parametrize(
    "bad",
    [
        finding(text="Built a freight"),
        finding(text="A freight routing API."),
        finding(source_ids=["different"]),
        finding(source_ids=["real", "real"], excerpts=[ORIGINAL, ORIGINAL]),
        finding(excerpts=["Built a freight routing API."]),
        finding(excerpts=["an"]),
        finding(excerpts=["Built an API"]),
        finding(verdict="attribution"),
    ],
)
async def test_positive_decision_without_exact_support_restores_original(freight, bad):
    client, job, route, _ = freight
    route.mock(side_effect=[writer(), review(bad)])
    result = (await client.post(job + "/tailor")).raise_for_status().json()
    assert result["validation_report_json"]["generation"]["fallback"] == "source"
    assert ORIGINAL in result["rendered_markdown"] and EDIT not in str(result)
    assert REASON not in str(result) and route.call_count == 2


async def test_conflicting_originals_cannot_be_used_as_the_fallback(freight):
    client, job, route, _ = freight
    route.mock(side_effect=[writer(), review(finding(verdict="conflict"))])
    response = await client.post(job + "/tailor")
    assert response.status_code == 409 and "Conflicting" in response.text
    assert (await client.get(job + "/variants")).json() == []


@pytest.mark.parametrize(
    "source, edit",
    [
        (ORIGINAL, EDIT),
        ("Prepared reports for budget planning.", "Prepared budget planning reports."),
        ("Designed materials for patient education.", "Designed patient education materials."),
        (
            "Developed a process for invoice reconciliation.",
            "Built an invoice reconciliation process.",
        ),
    ],
)
def test_whole_purpose_modifiers_are_reviewable_only_for_v13(source, edit):
    rows = {"real": row(source)}
    assert grounding.current(drafting.Line(**line(edit)), rows)
    assert not grounding.safe(Suggestion(kind="bullet", **span(edit)), rows)


@pytest.mark.parametrize(
    "source, edit",
    [
        (ORIGINAL, "Owned the freight platform."),
        ("Helped test releases.", "Owned releases."),
        ("Prepared reports for budget planning.", "Managed the budget."),
        ("Built an API for freight routing.", "Built a freight routing API with Rust."),
        ("Built an API for planning tools in Python.", "Built a Python API."),
        ("Deployed the portal to staging.", "Deployed the portal to production."),
        ("Built an API for production.", "Built a production API."),
        ("Built tools in Python and APIs in Java.", "Built tools in Java."),
        ("Reduced latency from 400 ms to 120 ms.", "Reduced latency from 120 ms to 400 ms."),
        ("Reduced storage from 50 MB to 25 MB.", "Reduced storage from 50 Mb to 25 MB."),
        ("Handled 35 invoices in Europe.", "Handled 35 invoices."),
        ("Helped prepare a report.", "Prepared a report."),
        ("Tested a prototype.", "Tested a product."),
        ("Built two projects.", "Built projects for two years."),
    ],
)
def test_ownership_scope_and_measurement_hard_blocks(source, edit):
    assert not grounding.current(drafting.Line(**line(edit)), {"real": row(source)})


def test_independent_spans_can_reorder_facts_but_never_swap_or_omit_a_citation():
    rows = {"a": row(ORIGINAL), "b": row("Added contract tests.")}
    text = "Added contract tests and built a freight routing API."
    first = span("Added contract tests", "b")
    second = span("built a freight routing API.", "a")

    def valid(*assertions):
        item = drafting.Line(**line(text, "a", "b", assertions=assertions))
        return grounding.current(item, rows)

    assert valid(first, second)
    assert not valid(dict(first, source_ids=["a"]), dict(second, source_ids=["b"]))
    assert not valid(first)
    assert not valid(first, first, second)
    assert not valid(first, dict(second, text="freight routing API."))


async def test_project_context_can_contradict_but_never_prove_an_edit(setup, test_env):
    client, _, job, route, _ = setup
    factory, user, *_ = test_env
    facts = record("work", "Lake", "2022 – Present")
    facts["work"]["claim_text"] = ORIGINAL
    facts["peer"] = dict(facts["work"], id="peer", claim_text="Only deployed to staging.")
    async with factory.begin() as db:
        for fact in facts.values():
            db.add(ProfileClaim(**fact, user_id=user.id, verified_by_user=True, provenance="owner"))
    route.mock(
        side_effect=[
            writer(line(EDIT, "work")),
            review(finding(source_ids=["peer"], excerpts=[facts["peer"]["claim_text"]])),
        ]
    )
    result = (await client.post(job + "/tailor")).raise_for_status().json()
    request = json.loads(route.calls[1].request.content)
    assert field(request, "facts") == {"work": ORIGINAL}
    context = field(request, "related_context")
    assert {item["text"] for item in context} == {"Only deployed to staging.", "Stack: Python"}
    assert ORIGINAL in result["rendered_markdown"] and EDIT not in str(result)


@pytest.mark.parametrize("coarsen", [True, False])
async def test_repeated_fact_can_support_separate_actions_but_each_needs_review(freight, coarsen):
    client, job, route, factory = freight
    source = "Developed Python APIs and maintained billing tools."
    async with factory.begin() as db:
        (await db.get(ProfileClaim, "real")).claim_text = source
    text = "Built Python APIs and maintained billing tools."
    parts = [span("Built Python APIs"), span("maintained billing tools.")]
    checks = [span(text)] if coarsen else parts
    route.mock(
        side_effect=[
            writer(line(text, assertions=parts)),
            review(*(finding(**part, excerpts=[source]) for part in checks)),
        ]
    )
    draft = (await client.post(job + "/tailor")).raise_for_status().json()
    assert draft["validation_report_json"]["assertions"] == ([] if coarsen else [parts])
    assert (source if coarsen else text) in draft["rendered_markdown"]
    assert route.call_count == 2


@pytest.mark.parametrize("order", [[1, 0], [0, 1]])
async def test_fitting_preserves_summary_dependencies_and_drops_cut_assertions(
    freight, monkeypatch, order
):
    from app.resume import draft_layout

    client, job, route, _ = freight
    intro = "Experience building a freight routing API."
    monkeypatch.setattr(draft_layout, "PRINT_LIMIT", 10)
    monkeypatch.setattr(
        draft_layout,
        "print_height",
        lambda rows, header, summary: (len(rows) + int(bool(summary))) * 10,
    )
    route.mock(
        side_effect=[
            writer(line(intro, kind="summary"), line(ORIGINAL), line("Used Rust", "different")),
            review(finding(text=intro)),
            reply(remove=order),
        ]
    )
    response = await client.post(job + "/tailor")
    assert route.call_count == 3
    fit = json.loads(route.calls[2].request.content)
    assert field(fit, "lines")[0]["requires"] == [1]
    assert MAP_ONLY not in str(fit) and GUIDANCE not in str(fit)
    if order[0] == 1:
        assert response.status_code == 409 and "introduction" in response.text
        assert (await client.get(job + "/variants")).json() == []
        return
    result = response.raise_for_status().json()
    assert result["tailoring_plan_json"]["selected_claim_ids"] == ["different"]
    assert not result["validation_report_json"]["assertions"]
    assert not result["validation_report_json"]["suggestions"]
    assert "Used Rust" in result["rendered_markdown"]
    assert "freight" not in result["rendered_markdown"]


@pytest.mark.parametrize("location", ["duty", "assertion"])
async def test_even_a_verbatim_line_cannot_reference_private_evidence(freight, location):
    client, job, route, _ = freight
    original = line(ORIGINAL)
    duty = dict(duty=MAP_ONLY, source_ids=["real"])
    target = duty if location == "duty" else original["assertions"][0]
    target["source_ids"] = ["foreign"]
    route.mock(return_value=reply(lines=[original], duty_map=[duty]))
    response = await client.post(job + "/tailor")
    assert response.status_code == 409 and "foreign" not in response.text
    assert route.call_count == 1 and (await client.get(job + "/variants")).json() == []
