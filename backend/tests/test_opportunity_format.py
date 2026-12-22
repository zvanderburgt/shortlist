import json

import pytest

from app.jobs import opportunity
from app.llm import codex, plan
from app.llm.ledger import LlmBudgetLedger
from app.llm.openai_compat import OpenAICompatClient
from app.llm.pricing import estimate_input_tokens

JOBS = [
    dict(title="Developer", company="Example", description="Build Go services."),
    dict(title="Analyst", company="Example", description="Write SQL queries."),
]
CLAIMS = [("private-id", "Used SQL daily"), ("id2", "Built Go services"), ("id3", "Rust")]


@pytest.mark.parametrize("full", [False, True])
async def test_request_format_reaches_provider_routes(test_env, full):
    factory, _, _, cfg = test_env
    jobs = JOBS[:1] if full else JOBS
    prompt, messages, saved, _ = opportunity.request_payload(jobs, CLAIMS, full, nonce="test")
    assert not saved and prompt.version == "v1"
    assert prompt.prompt_hash == "d2791cb51faa81b8cf8b596426de925ff8bd46d2bd4f4d15901bd98f15816e6a"
    schema = opportunity.review_schema(len(jobs), len(CLAIMS), full)
    client = OpenAICompatClient(cfg, LlmBudgetLedger(factory, cfg))
    _, _, chat, tokens, _ = client._chat_request(
        cfg, cfg.llm_fast_model, messages, schema, "default", prompt.task_type, False
    )
    assert tokens == estimate_input_tokens(messages)
    raw = chat["response_format"]["json_schema"]["schema"]
    body = plan.request_body(cfg.llm_fast_model, messages, schema, "default")
    assert json.dumps(raw) in body["instructions"]
    content = chat["messages"][-1]["content"]
    assert body["input"][-1]["content"] == content
    assert "private-id" not in content
    assert (
        content.splitlines()[1]
        == 'Evidence: {"0": "Used SQL daily", "1": "Built Go services", "2": "Rust"}'
    )
    rules = content.split("\n", 2)[2].split("<job-test>")[0]
    assert f"exactly {len(jobs)} review" in rules and "one per job" in rules
    assert ("job index (0)" if full else "job index (0 through 1)") in rules
    assert "Evidence key (0 through 2)" in rules
    assert "-1 only for weak or unclear" in rules and 'evidence=""' in rules
    assert "continuous verbatim" in rules and "surrounding words" in rules
    assert "never the title or another job" in rules and "only the cited claim" in rules
    assert ("2-3 short sentences" if full else "one short sentence") in rules
    assert ("verdict" in rules) == full
    assert "500 characters" in rules and "hard limit 800" in rules
    for wire in (raw, codex.strict_schema(raw)):
        assert wire["properties"]["reviews"]["description"] in rules
        fields = wire["$defs"]["Recommendation"]["properties"]
        for field in ("index", "claim", "reason"):
            assert fields[field]["description"] in rules
        for field in ("passage", "evidence"):
            assert "continuous verbatim" in fields[field]["description"]


def test_shared_format_uses_same_rules_and_rendered_savings():
    common = "Build production services with robust monitoring and automated incident response. "
    jobs = [dict(job, description=common * 15 + job["description"]) for job in JOBS]
    _, plain, _, _ = opportunity.request_payload(jobs, CLAIMS, False, nonce="test", share=False)
    prompt, shared, saved, _ = opportunity.request_payload(jobs, CLAIMS, False, nonce="test")
    assert prompt.version == "v2"
    assert prompt.prompt_hash == "e28e222af77301a92682f835ce684a5048162ecbe9cbc22b8c8c06585a9734ed"
    prefix = shared[-1]["content"].split("<shared-test>")[0]
    assert prefix == plain[-1]["content"].split("<job-test>")[0]
    assert saved == estimate_input_tokens(plain) - estimate_input_tokens(shared) >= 120


def test_request_descriptions_are_independent_and_do_not_constrain_parsing():
    base = opportunity.Reviews.model_json_schema()
    initial = opportunity.review_schema(3, 1, False)
    before = initial.model_json_schema()
    full = opportunity.review_schema(1, 8, True).model_json_schema()
    assert "Evidence key (0 through 7)" in json.dumps(full)
    assert initial.model_json_schema() == before and opportunity.Reviews.model_json_schema() == base
    reviews = before["properties"]["reviews"]
    assert "minItems" not in reviews and reviews["maxItems"] == opportunity.MAX_BATCH
    fields = before["$defs"]["Recommendation"]["properties"]
    for field in ("index", "claim"):
        assert not {"enum", "minimum", "maximum"}.intersection(fields[field])
    item = dict(
        index=0,
        tier="good",
        reason="x" * 800,
        concern="",
        passage="Go services",
        claim=0,
        evidence="Built Go",
    )
    parsed = initial.model_validate({"reviews": [item, dict(item, index=1, reason="x" * 801)]})
    assert [r.index for r in parsed.reviews] == [0]
    assert parsed._malformed == {1}
    valid = parsed.reviews[0]
    claims = CLAIMS[1:2]
    assert opportunity.validated([valid], JOBS, claims, set(), [])[0]["claim_id"] == "id2"
    for short in (dict(passage="Go"), dict(evidence="Go")):
        review = valid.model_copy(update=short)
        assert not opportunity.validated([review], JOBS, claims, set(), [])
