"""Offline session contract, including durable checkpoints and owner boundaries."""

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from sqlalchemy import event, select, update

from app.api import sessions
from app.db.models import EditorialBlock, ExperienceSession, LlmRun, ProfileClaim, SourceDocument
from app.resume import authoring
from tests.conftest import _make_client_for_user

API = "/api/experience"
RUN = API + "/sessions"
EXCERPT = "Built the reconciliation queue."
EXTRACTED = dict(
    id="a",
    source="n0",
    text=EXCERPT,
    quote=EXCERPT,
    category="project",
    kind="bullet",
    actor="applicant",
)
RESUME = """Alex Maple
alex@example.test
# Master Resume
## Experience
### Engineer — Pine
Remote · 2021–2023
- Tested account recovery
  under simulated load only
#### Payments · 2022–2023 · shared
- Improved reconciliation
Stack: Python
## Education
BSc Science, Maplewood College, 2019
## Skills
- Languages: Python
"""


def note(text=EXCERPT, filename="notes.md", kind="project_notes"):
    return dict(filename=filename, text=text, kind=kind)


def reply(**data):
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": json.dumps(data)}}],
            "usage": {"prompt_tokens": 310, "completion_tokens": 120},
        },
    )


@pytest.fixture
async def clients(test_env, tmp_path):
    factory, owner, other, cfg = test_env
    cfg.provider_key_dir = tmp_path
    async with (
        _make_client_for_user(factory, owner, cfg) as client,
        _make_client_for_user(factory, other, cfg) as second,
        respx.mock(assert_all_called=False) as router,
    ):
        route = router.post(cfg.llm_base_url + "/chat/completions")
        yield client, second, route


async def source(client):
    doc = (
        (
            await client.post(
                "/api/intake/scrub-preview",
                json={
                    "full_name": "Alex Maple",
                    "filename": "resume.md",
                    "raw_text": RESUME,
                },
            )
        )
        .raise_for_status()
        .json()
    )
    return dict(source_doc_id=doc["source_doc_id"], redacted_sha256=doc["redacted_sha256"])


async def review(client, body):
    preview = (await client.post(API + "/preview", json=body)).raise_for_status().json()
    return body | {"authorization": preview["authorization"]}, preview


async def status(client):
    return (await client.get(RUN)).raise_for_status().json()[0]


async def test_mixed_submission_and_actual_gateway_requests(clients, test_env):
    factory, owner, *_ = test_env
    client, other, provider = clients
    notes = [
        note(
            "## Public facts\n"
            + EXCERPT
            + "\n## Private\nHidden payload\n## Do not claim\n- Sole designer"
            "\n## Open questions\n- Unresolved outcome",
            kind="agent_report",
        ),
        note(EXCERPT, "duplicate.txt"),
        note("Sole designer at Pine\n- Added checks\nAlex Maple\nAPI_KEY=never-print-this"),
        note(
            "# Project index\n| Project | Author of record |"
            "\n| --- | --- |\n| Hidden account | Person |"
        ),
        note("Hidden job requirement", "job-posting.md"),
        note("Hidden source", "strange.bin"),
    ]
    body, preview = await review(
        client, dict(destination="multiple", notes=notes, **await source(client))
    )
    assert not provider.called and not (await client.get(RUN)).json()
    assert preview["calls"] == 3 and len(preview["sources"]) == 7
    assert preview["sources"][2]["text"] == ""
    assert "Duplicate" in str(preview["warnings"])
    assert (await other.post(RUN, json=body)).status_code == 404
    provider.mock(
        side_effect=[
            reply(
                blocks=[
                    dict(
                        id="a",
                        source="n0",
                        text=EXCERPT,
                        quote=EXCERPT,
                        category="project",
                        kind="bullet",
                        actor="applicant",
                    )
                ]
            ),
            reply(blocks=[]),
            reply(
                decisions=[
                    dict(
                        id="a",
                        parent_id=None,
                        verdict="supported",
                        scope_supported=True,
                        reason="Exact source.",
                        assertions=[
                            dict(
                                text=EXCERPT,
                                source_ids=["a"],
                                quotes=[EXCERPT],
                                verdict="supported",
                                reason="Exact source.",
                            )
                        ],
                    )
                ]
            ),
        ]
    )
    result = (await client.post(RUN, json=body)).raise_for_status().json()
    info = await status(client)
    assert info["state"] == "completed", info
    assert provider.call_count == 3 and info["id"] == result["id"]
    for call in provider.calls:
        assert call.request.extensions["timeout"]["read"] is None
        assert call.request.extensions["timeout"]["connect"] == 60
    prompt = json.loads(provider.calls[0].request.content)["messages"][-1]["content"]
    for expected in (
        "Engineer",
        "Payments",
        "under simulated load only",
        "Stack: Python",
        "Added checks",
        EXCERPT,
    ):
        assert expected in prompt
    outgoing = str(preview) + str([json.loads(c.request.content) for c in provider.calls])
    for secret in (
        "Hidden",
        "Unresolved outcome",
        "Sole designer",
        "Maplewood",
        "never-print-this",
        "Alex Maple",
        "alex@example",
    ):
        assert secret not in outgoing
    assert (await client.post(RUN, json=body)).json()["id"] == result["id"]
    assert provider.call_count == 3
    async with factory() as db:
        row = await db.get(ExperienceSession, result["id"])
        assert row.payload == {} and not row.ticket
        records = (await db.scalars(select(EditorialBlock))).all()
        assert any(r.content["agent"] and r.content["verified"] for r in records)
        assert any(r.content["category"] == "education" for r in records)
        assert all(r.state == "pending" and r.user_id == owner.id for r in records)
        assert "Sole designer" not in str([r.content for r in records])
        assert not await db.scalar(select(ProfileClaim))


async def test_local_with_no_connection_or_token(clients, test_env):
    factory, _, _, cfg = test_env
    cfg.llm_api_key = ""
    client, _, provider = clients
    body = dict(
        destination="multiple",
        notes=[note("Created release notes.", kind="owner")],
        **await source(client),
    )
    _, preview = await review(client, body)
    assert not preview["provider"] and preview["calls"] == 0
    assert (await client.post(RUN, json=body)).status_code == 409
    result = (await client.post(RUN, json=body | {"local": True})).raise_for_status().json()
    assert result["state"] == "completed" and not provider.called
    async with factory() as db:
        assert not await db.scalar(select(LlmRun))
        assert not (await db.get(SourceDocument, uuid.UUID(body["source_doc_id"]))).confirmed_at
        data = {r.content["text"]: r for r in await db.scalars(select(EditorialBlock))}
        project = data["Payments · shared"]
        assert project.content["parent"] == data["Engineer · Remote"].id
        assert data["Stack: Python"].content["parent"] == project.id
        assert (
            data["Tested account recovery under simulated load only"].content["dates"]
            == "2021–2023"
        )
        assert data["Created release notes."].content["source"] == "owner"


async def test_provider_rejection_does_not_discard_checkpoint(clients):
    client, _, provider = clients
    body, _ = await review(client, dict(destination="role", **await source(client)))
    provider.mock(return_value=httpx.Response(401, text="private provider details"))
    created = (await client.post(RUN, json=body)).raise_for_status().json()
    info = await status(client)
    assert "connection" in info["error"] and info["can_resume"]
    assert "private provider details" not in str(info)
    response = await client.post(f"{RUN}/{created['id']}/resume")
    assert response.status_code == 428
    assert (await status(client))["can_resume"] and provider.call_count == 1


async def test_resume_reuses_checkpoint_after_provider_failure(clients, test_env):
    factory, _, _, cfg = test_env
    cfg.llm_max_retries = 5
    client, other, provider = clients
    body, _ = await review(client, dict(destination="detail", notes=[note()]))
    provider.mock(
        side_effect=[reply(blocks=[EXTRACTED]), httpx.ReadTimeout("private failure text")]
    )
    created = (await client.post(RUN, json=body)).raise_for_status().json()
    assert provider.call_count == 2
    key = created["id"]
    url = f"{RUN}/{key}"
    info = await status(client)
    assert info["state"] == "failed" and info["can_resume"] and "charged" in info["error"]
    assert "private failure" not in str(info)
    assert (await other.get(RUN)).json() == []
    for action in ("/resume", "/cancel"):
        assert (await other.post(url + action)).status_code == 404
    async with factory() as db:
        data = (await db.get(ExperienceSession, key)).payload
        assert data["step"] == 1 and data["blocks"][0]["quote"] == EXCERPT
    provider.mock(side_effect=[reply(blocks=[]), reply(decisions=[])])
    (await client.post(url + "/resume")).raise_for_status()
    assert (await status(client))["state"] == "completed"
    assert provider.call_count == 4
    assert (await client.post(url + "/resume")).status_code == 409


@pytest.mark.parametrize("test_env", ["concurrent"], indirect=True)
async def test_long_import_renews_ticket_until_cancelled(clients, test_env, monkeypatch):
    factory, *_ = test_env
    client, _, provider = clients
    body, _ = await review(client, dict(destination="project", notes=[note()]))
    started, stopped = asyncio.Event(), asyncio.Event()

    async def extract(*args, **kwargs):
        started.set()
        try:
            await asyncio.Future()
        finally:
            stopped.set()

    monkeypatch.setattr(authoring, "extract", extract)
    monkeypatch.setattr(sessions, "HEARTBEAT_SECONDS", 0.05)
    running = asyncio.create_task(client.post(RUN, json=body))
    try:
        async with asyncio.timeout(5):
            await started.wait()
            key = (await status(client))["id"]
            async with factory.begin() as db:
                await db.execute(
                    update(ExperienceSession).values(
                        updated_at=datetime.now(UTC) - timedelta(hours=1)
                    )
                )
            async with factory() as db:
                while not await db.scalar(
                    select(ExperienceSession.id).where(
                        ExperienceSession.updated_at > datetime.now(UTC) - timedelta(minutes=1)
                    )
                ):
                    await asyncio.sleep(0.02)
            await sessions.cleanup_sessions({"factory": factory})
            assert (await status(client))["state"] == "running"
            (await client.post(f"{RUN}/{key}/cancel")).raise_for_status()
            await stopped.wait()
            await running
            assert (await status(client))["state"] == "cancelled"
            assert not provider.called
    finally:
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)


async def test_changed_preview_provider_budget_and_target(clients, test_env):
    client, _, provider = clients
    factory, owner, _, cfg = test_env
    async with factory.begin() as db:
        db.add(
            ProfileClaim(
                id="dest",
                user_id=owner.id,
                claim_text="Engineer",
                category="role",
                employer_or_context="Pine",
                provenance="owner",
                kind="heading",
                verified_by_user=True,
            )
        )
    body, _ = await review(client, dict(destination="detail", notes=[note()], target_id="dest"))
    for edit in [dict(notes=[note("Changed")]), dict(authorization="wrong"), dict(target_id=None)]:
        assert (await client.post(RUN, json=body | edit)).status_code == 409
    cfg.llm_deep_model = "other-model"
    assert (await client.post(RUN, json=body)).status_code == 409
    cfg.llm_deep_model = "gpt-4o"
    async with factory.begin() as db:
        await db.execute(update(ProfileClaim).values(claim_text="Architect"))
    assert (await client.post(RUN, json=body)).status_code == 409
    cfg.max_daily_requests = 2
    _, preview = await review(client, body)
    assert not preview["provider"] and "budget" in str(preview["warnings"])
    assert not provider.called


@pytest.mark.parametrize("test_env", ["concurrent"], indirect=True)
@pytest.mark.parametrize("change", ["cancel", "redaction", "expire", "provider"])
async def test_inflight_revocation_prevents_next_request(test_env, clients, change, monkeypatch):
    factory, _, _, cfg = test_env
    client, _, provider = clients
    body, _ = await review(client, dict(destination="role", **await source(client)))
    started, release = asyncio.Event(), asyncio.Event()

    async def extract(*args, still_allowed, **kwargs):
        assert await still_allowed()
        started.set()
        await release.wait()
        assert not await still_allowed()
        return []

    monkeypatch.setattr(authoring, "extract", extract)
    running = asyncio.create_task(client.post(RUN, json=body))
    try:
        await asyncio.wait_for(started.wait(), 5)
        key = (await status(client))["id"]
        if change == "cancel":
            (await client.post(f"{RUN}/{key}/cancel")).raise_for_status()
        elif change == "redaction":
            (
                await client.patch(
                    "/api/intake/documents/" + body["source_doc_id"] + "/redaction",
                    json={"redacted_text": "Changed the source."},
                )
            ).raise_for_status()
        elif change == "expire":
            async with factory.begin() as db:
                await db.execute(
                    update(ExperienceSession).values(
                        expires_at=datetime.now(UTC) - timedelta(minutes=1)
                    )
                )
            await sessions.cleanup_sessions({"factory": factory})
        else:
            cfg.llm_api_key = "new-key"
    finally:
        release.set()
        await running
    info = await status(client)
    assert info["state"] == {"cancel": "cancelled", "expire": "expired"}.get(change, "failed")
    assert not provider.called and not info["can_resume"]
    async with factory() as db:
        assert (await db.get(ExperienceSession, key)).payload == {}
        assert not await db.scalar(select(EditorialBlock))


async def test_reset_during_extraction_prevents_late_save(clients, monkeypatch):
    client, _, provider = clients
    body, _ = await review(client, dict(destination="project", notes=[note()]))

    async def extract(*args, still_allowed, **kwargs):
        assert await still_allowed()
        (await client.post(API + "/reset", json={"confirmation": "DELETE"})).raise_for_status()
        assert not await still_allowed()
        return []

    monkeypatch.setattr(authoring, "extract", extract)
    (await client.post(RUN, json=body)).raise_for_status()
    assert (await client.get(RUN)).json() == []
    assert not provider.called


async def test_oversize_and_missing_inputs_and_batch_boundaries(clients, test_env):
    client, _, provider = clients
    *_, cfg = test_env
    cfg.max_daily_tokens = 500_000
    body = {"destination": "multiple"}
    for notes in ([], [note("x" * 200_001)], [note("x" * 12001)]):
        assert (
            await client.post(API + "/preview", json=body | {"notes": notes})
        ).status_code == 422
    missing, preview = await review(
        client, body | {"notes": [note("## Project library\n- [[Missing file]]")]}
    )
    assert preview["calls"] == 0 and "missing" in str(preview["warnings"]).lower()
    assert (await client.post(RUN, json=missing)).status_code == 422
    text = "\n".join(f"Measured service {i} and checked its behaviour." for i in range(151))
    submission, preview = await review(client, body | {"notes": [note(text)]})
    assert preview["calls"] == 6 and preview["characters"] == len(text)
    provider.mock(return_value=reply(blocks=[]))
    (await client.post(RUN, json=submission)).raise_for_status()
    assert (await status(client))["state"] == "completed"
    assert provider.call_count == 2  # No writer or verifier for unplaced passages.
    requests = [
        json.loads(provider.calls[i].request.content)["messages"][-1]["content"] for i in (0, 1)
    ]
    assert "service 0 " in requests[0] and "service 150 " in requests[1]


async def test_provider_change_blocks_schema_repair_and_clears_payload(clients, test_env):
    factory, _, _, cfg = test_env
    client, _, provider = clients
    submission, _ = await review(client, dict(destination="project", notes=[note()]))

    def switch(request):
        cfg.llm_deep_model = "another-model"
        return reply(invalid="malformed")

    provider.mock(side_effect=switch)
    result = (await client.post(RUN, json=submission)).raise_for_status().json()
    info = await status(client)
    assert provider.call_count == 1 and info["state"] == "failed" and not info["can_resume"]
    async with factory() as db:
        assert (await db.get(ExperienceSession, result["id"])).payload == {}
        assert not await db.scalar(select(EditorialBlock))


@pytest.mark.parametrize("test_env", ["concurrent"], indirect=True)
async def test_abandoned_ticket_and_concurrent_resume(clients, test_env, monkeypatch):
    factory, _, _, _ = test_env
    client, _, provider = clients
    submission, _ = await review(client, dict(destination="project", notes=[note()]))
    provider.mock(side_effect=[reply(blocks=[EXTRACTED]), httpx.ReadTimeout("timeout")])
    key = (await client.post(RUN, json=submission)).raise_for_status().json()["id"]
    async with factory.begin() as db:
        row = await db.get(ExperienceSession, key)
        row.state, row.ticket, row.error = "running", "interrupted", None
        row.updated_at = datetime.now(UTC) - timedelta(minutes=2)
    await sessions.cleanup_sessions({"factory": factory})
    assert (await status(client))["can_resume"] and provider.call_count == 2
    started, release = asyncio.Event(), asyncio.Event()

    async def write(blocks, **kwargs):
        started.set()
        await release.wait()
        return blocks

    monkeypatch.setattr(authoring, "write", write)
    provider.mock(return_value=reply(decisions=[]), side_effect=None)
    url = f"{RUN}/{key}/resume"
    task = asyncio.create_task(client.post(url))
    try:
        await asyncio.wait_for(started.wait(), 5)
        assert (await client.post(url)).status_code == 409
        assert (await client.post(RUN, json=submission)).json()["id"] == key
    finally:
        release.set()
        await task
    assert provider.call_count == 3 and (await status(client))["state"] == "completed"


async def test_supplemental_master_preserves_structure_and_existing_work(clients, test_env):
    client, _, provider = clients
    factory, owner, *_ = test_env
    async with factory.begin() as db:
        db.add(
            ProfileClaim(
                id="prior",
                user_id=owner.id,
                category="role",
                provenance="owner",
                employer_or_context="Oak",
                claim_text="Tested payments.",
                verified_by_user=True,
            )
        )
    body, preview = await review(
        client,
        dict(
            destination="multiple",
            local=True,
            notes=[note(RESUME, "old-resume.md", "master_resume")],
        ),
    )
    assert "Payments" in preview["sources"][0]["text"]
    assert "Alex Maple" not in str(preview)
    (await client.post(RUN, json=body)).raise_for_status()
    ws = (await client.get(API + "/workspace")).raise_for_status().json()
    selected = [b for b in ws["blocks"] if b["status"] == "pending"]
    assert len(selected) >= 6
    assert not provider.called and "Tested payments." in ws["markdown"]
    response = await client.post(
        API + "/decisions",
        json=dict(
            revision=ws["revision"],
            decisions=[dict(id=b["id"], action="approve", use="resume") for b in selected],
        ),
    )
    assert response.status_code == 200, response.text
    text = response.json()["markdown"]
    assert "Tested payments." in text and "Improved reconciliation" in text


async def test_status_poll_is_read_only_and_keeps_old_actionable_drafts(test_env, clients):
    factory, owner, *_ = test_env
    client, second, _ = clients
    now = datetime.now(UTC)
    async with factory.begin() as db:
        for index, state in enumerate(
            ["completed"] * (sessions.HISTORY_LIMIT + 5) + ["running", "failed", "pending"]
        ):
            db.add(
                ExperienceSession(
                    user_id=owner.id,
                    state=state,
                    stage="write",
                    ticket="queued" if state == "running" else None,
                    created_at=now - timedelta(minutes=index),
                    updated_at=now,
                    expires_at=now + timedelta(hours=1),
                    payload={} if state == "completed" else {"private": "draft notes"},
                )
            )
    engine = factory.kw["bind"].sync_engine
    queries = []

    def capture(conn, cursor, sql, params, context, many):
        if "experience_sessions" in sql:
            queries.append(sql)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        response = (await client.get(RUN)).raise_for_status()
        rows = response.json()
        assert len(queries) == 1 and queries[0].startswith("SELECT")
        assert "experience_sessions.payload," not in queries[0]
        assert "draft notes" not in response.text
        assert len(rows) == sessions.HISTORY_LIMIT + 3
        assert [r["state"] for r in rows[-3:]] == ["running", "failed", "pending"]
        assert [r["can_resume"] for r in rows[-3:]] == [False, True, True]
        assert (await second.get(RUN)).json() == []
    finally:
        event.remove(engine, "before_cursor_execute", capture)


async def test_status_recovers_lost_call_and_expires_payload_without_worker(test_env, clients):
    factory, owner, *_ = test_env
    client, _, provider = clients
    now = datetime.now(UTC)
    async with factory.begin() as db:
        for key, expiry in [("lost", now + timedelta(hours=1)), ("expired", now)]:
            db.add(
                ExperienceSession(
                    id=key,
                    user_id=owner.id,
                    state="running",
                    stage="write",
                    ticket="call-interrupted",
                    payload={"private": "notes"},
                    updated_at=now - timedelta(minutes=21),
                    expires_at=expiry,
                )
            )
    rows = {r["id"]: r for r in (await client.get(RUN)).raise_for_status().json()}
    assert rows["lost"]["can_resume"] and rows["lost"]["error"] == sessions.UNCERTAIN
    assert rows["expired"]["state"] == "expired" and not rows["expired"]["can_resume"]
    assert provider.call_count == 0
    async with factory() as db:
        assert (await db.get(ExperienceSession, "expired")).payload == {}
        assert (await db.get(ExperienceSession, "lost")).ticket is None
