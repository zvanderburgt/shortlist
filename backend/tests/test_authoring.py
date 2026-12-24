"""Offline checks of the rendered experience editor requests and their admission rules."""

import json
import uuid
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.prompts.loader import load_prompt
from app.resume import authoring as ai


class Script:
    def __init__(self, *replies):
        self.replies = iter(replies)
        self.calls = []

    async def complete_structured(self, **kwargs):
        assert kwargs["slot"] == "deep"
        assert kwargs["model"] == "selected-model"
        assert await kwargs["still_allowed"]()
        task, version = kwargs["task_type"], kwargs["prompt_version"]
        prompt = load_prompt(task, version)
        assert kwargs["prompt_hash"] == prompt.prompt_hash
        system, user = kwargs["messages"]
        assert system == dict(role="system", content=prompt.system)
        assert user["role"] == "user"
        data = json.loads(user["content"])
        self.calls.append((task, version, data))
        response = next(self.replies)
        if callable(response):
            response = response(data)
        return SimpleNamespace(parsed=kwargs["response_schema"].model_validate(response))


def options(*replies):
    async def allowed():
        return True

    return dict(
        client=Script(*replies),
        uid=uuid.uuid4(),
        still_allowed=allowed,
        cfg=SimpleNamespace(llm_deep_model="selected-model", llm_timeout_seconds=30),
    )


def fact(key, text, **extras):
    return dict(
        dict(id=key, category="project", kind="bullet", source="primary", text=text, quote=text),
        **extras,
    )


def assertion(text, *ids):
    return dict(text=text, source_ids=list(ids))


def support(data):
    decisions = []
    for candidate in data["candidates"]:
        ids = [e["id"] for e in candidate["evidence"]]
        quotes = [e["quote"] for e in candidate["evidence"]]
        check = dict(
            assertion(candidate["text"], *ids),
            quotes=quotes,
            verdict="supported",
            reason="Direct evidence.",
        )
        decisions.append(
            dict(
                id=candidate["id"],
                parent_id=candidate["parent_id"],
                scope_supported=True,
                verdict="supported",
                assertions=[check],
                reason="Attribution matches.",
            )
        )
    return dict(decisions=decisions)


ORIGINAL = "Built an API for freight routing."
REWRITE = "Built a freight routing API."


async def test_three_fresh_requests_and_checkpoints_preserve_structure_and_unused_work():
    passages = {
        "primary": "## Projects\n### Parcel\n- Built an API for\nfreight routing.\n"
        "- Tested clients.\nUnplaced detail.",
        "n0": "Recorded incidents.",
    }
    extraction = dict(
        blocks=[
            fact("p", "Parcel", kind="heading", quote="### Parcel", context="Parcel"),
            fact(
                "a",
                ORIGINAL,
                parent_id="p",
                context="Parcel",
                quote="- Built an API for\nfreight routing.",
            ),
            fact("b", "Tested clients.", parent_id="p", context="Parcel"),
            fact("n", "Recorded incidents.", source="n0"),
        ]
    )
    draft = dict(
        blocks=[dict(id="a", assertions=[assertion(REWRITE, "a")])],
        unplaced=["n"],
        overview=[assertion(REWRITE, "a")],
    )
    opts = options(extraction, draft, support)
    blocks = await ai.extract(passages, "multiple", **opts)
    assert blocks[-1].quote == "Unplaced detail."
    assert blocks[-1].reason and not blocks[-1].verified
    assert passages["primary"][blocks[1].start :].startswith(blocks[1].quote)
    written = await ai.write(blocks, **opts)
    assert all(not b.verified for b in written)
    restored = [ai.Block.model_validate_json(b.model_dump_json()) for b in written]
    verified = await ai.verify(restored, **opts)
    by_id = {b.id: b for b in verified}
    assert len(by_id) == len(blocks) + 1
    assert by_id["overview"].source_ids == ["a"]
    assert by_id["overview"].verified
    assert by_id["a"].text == ORIGINAL and by_id["a"].wording == REWRITE
    assert by_id["a"].parent_id == "p"
    assert by_id["p"].kind == "heading"
    assert by_id["b"].wording is None
    assert all(by_id[k].verified for k in ("p", "a", "b", "n"))
    calls = opts["client"].calls
    assert [(t, v) for t, v, _ in calls] == [
        ("extract_claims", "v5"),
        ("build_master", "v3"),
        ("verify_master", "v1"),
    ]
    assert calls[0][2] == dict(passages=passages, destination="multiple")
    assert calls[1][2]["facts"][1]["quote"] == blocks[1].quote
    assert "Unplaced detail" not in json.dumps(calls[2][2])


async def test_support_only_uses_its_own_prompt_and_never_promotes_an_agent_observation():
    passage = "The system retries failed imports."
    opts = options(dict(blocks=[fact("n", passage, source="n0", actor="system")]), support)
    blocks = await ai.extract({"n0": passage}, "project", **opts)
    assert opts["client"].calls[0][:2] == ("extract_support", "v1")
    assert blocks[0].reason
    assert not (await ai.verify(blocks, **opts))[0].verified


@pytest.mark.parametrize(
    "bad",
    [
        fact("a", ORIGINAL, source="n0"),
        fact("a", ORIGINAL.lower()),
        fact("a", ORIGINAL, parent_id="missing"),
    ],
)
async def test_quotes_must_be_verbatim_in_the_named_passage(bad):
    with pytest.raises(ValueError):
        await ai.extract(
            {"primary": ORIGINAL, "n0": "Other work."}, "detail", **options(dict(blocks=[bad]))
        )


@pytest.mark.parametrize(
    "source,proposal",
    [
        ("Helped test the release.", "Owned the release."),
        ("Built APIs for a pilot.", "Built APIs."),
        ("Developed APIs.", "Developed Python APIs."),
        ("Deployed in staging.", "Deployed in production."),
        ("Used C++.", "Used C."),
        ("Built APIs.", "Built APIs for five years."),
        ("Built APIs.", "Tested databases."),
        ("Reduced latency from 400 ms to 120 ms.", "Reduced latency from 120 ms to 400 ms."),
        ("Reduced storage by 2 MB.", "Reduced storage by 2 Mb."),
        ("Cut downtime by up to 30%.", "Cut downtime by 30%."),
        ("Processed 400 files.", "Processed 400 queues."),
    ],
)
async def test_even_a_positive_verdict_cannot_override_local_checks(source, proposal):
    block = ai.Block(**fact("a", source))
    draft = dict(blocks=[dict(id="a", assertions=[assertion(proposal, "a")])])
    written = await ai.write([block], **options(draft))
    assert written[0].text == source and written[0].wording is None
    assert written[0].reason
    # Recheck independently of the writer, including a restored checkpoint.
    block.wording = proposal
    assert not (await ai.verify([block], **options(support)))[0].verified


@pytest.mark.parametrize(
    "mutation",
    [
        lambda d: d.clear(),
        lambda d: d.append(d[0]),
        lambda d: d[0].update(id="other"),
        lambda d: d[0].update(scope_supported=False),
        lambda d: d[0].update(parent_id="other"),
        lambda d: d[0].update(verdict="conflict"),
        lambda d: d[0].update(assertions=[]),
        lambda d: d[0]["assertions"][0].update(text="Built"),
        lambda d: d[0]["assertions"][0].update(quotes=["Built"]),
        lambda d: d[0]["assertions"][0].update(quotes=[ORIGINAL.lower()]),
        lambda d: d[0]["assertions"][0].update(source_ids=["other"]),
        lambda d: d[0]["assertions"][0].update(source_ids=["a", "a"], quotes=[ORIGINAL] * 2),
        lambda d: d[0]["assertions"][0].update(verdict="unclear"),
    ],
)
async def test_verification_requires_complete_exact_scoped_support(mutation):
    def response(data):
        result = support(data)
        mutation(result["decisions"])
        return result

    candidate = ai.Block(**fact("a", ORIGINAL), verified=True, wording=REWRITE)
    (reviewed,) = await ai.verify([candidate], **options(response))
    assert not reviewed.verified and reviewed.reason


async def test_verdict_cannot_be_inferred_from_missing_fields():
    def response(data):
        result = support(data)
        del result["decisions"][0]["assertions"][0]["verdict"]
        return result

    with pytest.raises(ValidationError):
        await ai.verify([ai.Block(**fact("a", ORIGINAL))], **options(response))


def selected(key="a", text=ORIGINAL, parent="p"):
    return ai.Block(
        **fact(key, text, source=key, parent_id=parent, context="Parcel"), source_ids=[key]
    )


def edit_response(**overrides):
    def response(data):
        target = data["targets"][0]
        change = dict(
            id="a",
            base=target["base"],
            action="replace",
            source_ids=["a"],
            assertions=[assertion(REWRITE, "a")],
            reason="Remove filler.",
        )
        return dict(changes=[dict(change, **overrides)])

    return response


@pytest.mark.parametrize("action", ["replace", "add", "move", "remove"])
async def test_edits_are_only_proposals_and_verify_against_selected_originals(action):
    change = dict(action=action)
    if action in {"move", "remove"}:
        change["assertions"] = []
    if action == "move":
        change["parent_id"] = "q"
    opts = options(edit_response(**change), support)
    targets = [selected(), selected("b", "Tested helpers.", "q")]
    proposals = await ai.edit(targets, "Make this more concise.", **opts)
    (proposal,) = proposals
    assert proposal.action == action and not proposal.verified
    assert proposal.source_ids == ["a"] and proposal.quote == ORIGINAL
    assert proposal.rationale and not proposal.reason
    assert (proposal.id == "a") == (action != "add")
    assert proposal.parent_id == ("q" if action == "move" else "p")
    (verified,) = await ai.verify(proposals, **opts)
    assert verified.verified
    first, second = opts["client"].calls
    assert first[:2] == ("edit_master", "v1")
    assert "instruction" not in second[2]
    assert second[2]["candidates"][0]["evidence"][0]["quote"] == ORIGINAL
    assert targets[0].wording is None and targets[0].parent_id == "p"


@pytest.mark.parametrize(
    "change",
    [
        dict(id="other"),
        dict(base="stale"),
        dict(source_ids=["a", "other"]),
        dict(source_ids=["a", "a"]),
        dict(parent_id="q"),
        dict(action="move", parent_id="other", assertions=[]),
        dict(action="remove"),
        dict(assertions=[assertion(REWRITE, "other")]),
    ],
)
async def test_edit_rejects_stale_and_out_of_scope_changes(change):
    with pytest.raises(ValueError):
        await ai.edit([selected()], "Improve.", **options(edit_response(**change)))


async def test_multi_source_edit_requires_actual_shared_scope_and_exact_citations():
    proposal = "Built a Python portal and tested the API with pytest."
    response = edit_response(
        source_ids=["a", "b"],
        assertions=[
            assertion("Built a Python portal", "a"),
            assertion("and tested the API with pytest.", "b"),
        ],
    )
    targets = [
        selected("a", "Developed a portal in Python."),
        selected("b", "Tested the API with pytest."),
    ]
    changes = await ai.edit(targets, "Combine.", **options(response))
    assert changes[0].wording == proposal
    assert changes[0].quote == targets[0].quote
    # A blanket verdict misses the separate attribution of the second action.
    assert not (await ai.verify(changes, **options(support)))[0].verified

    def separate(data):
        result = support(data)
        decision = result["decisions"][0]
        decision["assertions"] = [
            dict(span.model_dump(), quotes=[source.quote], verdict="supported", reason="Matches.")
            for span, source in zip(changes[0].assertions, targets, strict=True)
        ]
        return result

    assert (await ai.verify(changes, **options(separate)))[0].verified
    targets[1].parent_id = "other"
    assert (await ai.edit(targets, "Combine.", **options(response)))[0].reason


async def test_instruction_and_education_stay_local_when_unscreened():
    opts = options()
    with pytest.raises(ValueError):
        await ai.edit([selected()], "Please add private@example.com.", **opts)
    with pytest.raises(ValueError):
        await ai.write([ai.Block(**fact("a", "Degree", category="education"))], **opts)
    assert not opts["client"].calls


@pytest.mark.parametrize(
    "passage,facts",
    [
        ("Helped test releases.", [fact("a", "test releases.")]),
        ("Built APIs.\nOnly in staging.", [fact("a", "Built APIs.")]),
        ("- Built APIs.\n- Built APIs.", [fact("a", "Built APIs.")]),
        ("Stack: Python", [fact("a", "Stack: Python", category="skill")]),
        ("Built APIs.", [fact("a", "Built APIs.", context="Wrong employer")]),
        (
            "Cut file size by 2 MB.",
            [fact("a", "Cut file size by 2 Mb.", quote="Cut file size by 2 MB.")],
        ),
        (
            "Cut file size by 2 MB.\nCut file size by 2 Mb.",
            [fact("a", "Cut file size by 2 MB."), fact("b", "Cut file size by 2 Mb.")],
        ),
    ],
)
async def test_ambiguous_and_conflicting_excerpts_stay_available_for_correction(passage, facts):
    blocks = await ai.extract({"primary": passage}, "multiple", **options(dict(blocks=facts)))
    assert all(b.reason and not b.verified for b in blocks)
    assert all(b.quote in passage for b in blocks)
    assert all(not b.verified for b in await ai.verify(blocks, **options(support)))


async def test_cross_document_attribution_needs_confirmation_even_if_the_words_match():
    blocks = await ai.extract(
        {"primary": "# Parcel", "n0": ORIGINAL},
        "multiple",
        **options(
            dict(
                blocks=[
                    fact("p", "Parcel", context="Parcel", kind="heading"),
                    fact("a", ORIGINAL, source="n0", parent_id="p", context="Parcel"),
                ]
            )
        ),
    )
    assert blocks[1].reason
    checked = await ai.verify(blocks, **options(support))
    assert checked[0].verified and not checked[1].verified


async def test_verify_rechecks_corrupt_source_even_for_a_verbatim_copy():
    original = ai.Block(**fact("a", ORIGINAL, quote="Used a routing API."))
    assert not (await ai.verify([original], **options(support)))[0].verified


@pytest.mark.parametrize("reason", [None, "What problem did the change address?"])
async def test_unanswered_edit_question_cannot_be_approved(reason):
    (proposal,) = await ai.edit(
        [selected()],
        "Explain why.",
        **options(edit_response(reason=reason, assertions=[assertion(ORIGINAL, "a")])),
    )
    assert proposal.reason
    assert not (await ai.verify([proposal], **options(support)))[0].verified


async def test_rejected_heading_suspends_child_and_derived_summary():
    blocks = await ai.extract(
        {"primary": "# Parcel\n" + ORIGINAL},
        "multiple",
        **options(
            dict(
                blocks=[
                    fact("p", "Parcel", context="Parcel", kind="heading"),
                    fact("a", ORIGINAL, parent_id="p", context="Parcel"),
                ]
            )
        ),
    )
    written = await ai.write(blocks, **options(dict(blocks=[], overview=[assertion(REWRITE, "a")])))

    def conflict(data):
        response = support(data)
        heading = next(d for d in response["decisions"] if d["id"] == "p")
        heading.update(verdict="conflict", reason="Which project was this?")
        return response

    assert all(b.reason and not b.verified for b in await ai.verify(written, **options(conflict)))


async def test_unextracted_heading_still_stops_the_previous_scope():
    passages = {"primary": "# Parcel\n# Shipping\n" + ORIGINAL}
    facts = [
        fact("p", "Parcel", context="Parcel", kind="heading"),
        fact("a", ORIGINAL, parent_id="p", context="Parcel"),
    ]
    blocks = await ai.extract(passages, "multiple", **options(dict(blocks=facts)))
    assert blocks[1].reason
    assert blocks[2].quote == "# Shipping" and blocks[2].reason


async def test_scope_change_stays_unverified_under_a_different_employer():
    targets = [selected(), selected("b", "Tested helpers.", "q")]
    targets[1].context = "Other"
    opts = options(edit_response(action="move", parent_id="q", assertions=[]), support)
    moved = await ai.edit(targets, "Move this.", **opts)
    assert moved[0].parent_id == "q" and moved[0].reason
    assert not (await ai.verify(moved, **opts))[0].verified


@pytest.mark.parametrize("label,personal", [("Skills", True), ("Parcel", False)])
async def test_project_tool_cannot_be_reclassified_as_a_personal_skill(label, personal):
    blocks = await ai.extract(
        {"primary": f"# {label}\n- Python"},
        "multiple",
        **options(dict(blocks=[fact("a", "Python", category="skill")])),
    )
    assert (blocks[0].reason is None) == personal
