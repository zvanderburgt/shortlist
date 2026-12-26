from uuid import UUID, uuid4

import respx

from app.db.models import ResumeVariant
from tests.conftest import _make_client_for_user
from tests.test_jobs import BASE, POST, completion


async def test_application_tracks_exact_export_across_revisions_and_archive(test_env):
    factory, owner, guest, settings = test_env
    async with (
        _make_client_for_user(factory, owner, settings) as client,
        _make_client_for_user(factory, guest, settings) as other,
        respx.mock() as router,
    ):
        model = router.post(f"{settings.llm_base_url}/chat/completions").mock(
            return_value=completion()
        )
        job = (await client.post(POST, json=BASE)).raise_for_status().json()
        second = (await client.post(POST, json=BASE | {"title": "Analyst"})).json()
        path = "/api/jobs/" + job["id"]
        endpoint = path + "/outcomes"

        def variant(version, source=job, user=owner, kind="export"):
            return ResumeVariant(
                id=uuid4(),
                user_id=user.id,
                job_id=UUID(source["id"]),
                version_num=version,
                profile_version=1,
                tailoring_plan_json={"kind": kind},
                rendered_markdown="# Synthetic",
            )

        draft, sent, wrong_job, wrong_user = (
            variant(1, kind="draft"),
            variant(2),
            variant(2, second),
            variant(2, user=guest),
        )
        async with factory.begin() as db:
            db.add_all([draft, sent, wrong_job, wrong_user])
        dates = {"applied": "2025-04-01"}
        body = {
            "tracking_revision": 0,
            "original": {},
            "outcomes": dates,
            "submitted_variant_id": str(sent.id),
        }
        assert (await other.put(endpoint, json=body)).status_code == 404
        for invalid in [draft, wrong_job, wrong_user]:
            changed = body | {"submitted_variant_id": str(invalid.id)}
            assert (await client.put(endpoint, json=changed)).status_code == 404
        for invalid in [{"outcomes": {}}, {"external_resume": True}, {"tracking_revision": None}]:
            assert (await client.put(endpoint, json=body | invalid)).status_code == 422
        saved = (await client.put(endpoint, json=body)).raise_for_status().json()
        assert saved["submitted_version"] == 2 and saved["tracking_revision"] == 1
        async with factory.begin() as db:
            db.add(variant(3))
        (await client.put(path + "/application", json={"state": "completed"})).raise_for_status()
        result = (await client.get(path)).raise_for_status().json()
        assert result["application_state"] == "completed"
        assert result["submitted_variant_id"] == str(sent.id)
        assert result["submitted_version"] == 2
        assert result["outcomes"] == dates
        edit = {
            "original": dates,
            "outcomes": dates,
            "external_resume": True,
            "tracking_revision": 1,
        }
        revised = (await client.put(endpoint, json=edit)).raise_for_status().json()
        assert revised["external_resume"] and revised["submitted_variant_id"] is None
        assert (await client.put(endpoint, json=edit)).status_code == 409
        removed = await client.put(endpoint, json={"original": dates, "outcomes": {}})
        assert not removed.json()["external_resume"]
        assert model.call_count == 2


async def test_next_actions_are_private_versioned_and_independent_of_past_events(test_env):
    factory, owner, guest, settings = test_env
    async with (
        _make_client_for_user(factory, owner, settings) as client,
        _make_client_for_user(factory, guest, settings) as other,
        respx.mock() as router,
    ):
        model = router.post(f"{settings.llm_base_url}/chat/completions").mock(
            return_value=completion()
        )
        job = (await client.post(POST, json=BASE)).raise_for_status().json()
        endpoint = "/api/jobs/" + job["id"] + "/outcomes"
        action = {"title": "Interview", "due": "2999-02-14", "note": "Sensitive notes"}
        body = {"original": {}, "outcomes": {}, "tracking_revision": 0, "next_action": action}
        for bad in [{"title": " "}, {"due": "not a date"}, {"note": "x" * 1001}]:
            invalid = body | {"next_action": action | bad}
            assert (await client.put(endpoint, json=invalid)).status_code == 422
        saved = (await client.put(endpoint, json=body)).raise_for_status().json()
        assert saved["next_action"] == action and saved["outcomes"] == {}
        assert (await client.get("/api/jobs")).json()[0]["next_action"] == action
        assert not (await other.get("/api/jobs")).json()
        assert not (await client.get("/api/jobs/feedback")).json()["totals"]
        assert "Sensitive notes" not in (await client.get("/api/digests")).raise_for_status().text
        assert (await client.put(endpoint, json=body)).status_code == 409
        revised = body | {"tracking_revision": 1, "next_action": action | {"due": "2999-02-17"}}
        (await client.put(endpoint, json=revised)).raise_for_status()
        finished = body | {"tracking_revision": 2, "next_action": None}
        result = (await client.put(endpoint, json=finished)).raise_for_status().json()
        assert result["next_action"] is None and not result["outcomes"]
        assert model.call_count == 1


async def test_filter_before_pagination_and_agenda_membership(test_env):
    factory, owner, guest, settings = test_env
    async with (
        _make_client_for_user(factory, owner, settings) as client,
        _make_client_for_user(factory, guest, settings) as outsider,
        respx.mock() as router,
    ):
        model = router.post(f"{settings.llm_base_url}/chat/completions").mock(
            return_value=completion()
        )
        ids = []
        for title in ("Developer A", "Developer B", "Scientist C", "Analyst D", "Designer E"):
            record = (await client.post(POST, json=BASE | {"title": title})).raise_for_status()
            ids.append(record.json()["id"])
        dates = {"applied": "2025-01-02"}
        for index, day in ((0, "2999-02-15"), (3, "2999-02-12"), (4, "2999-02-13")):
            update = {
                "tracking_revision": 0,
                "original": {},
                "outcomes": dates,
                "next_action": {"title": "Call", "due": day},
            }
            (await client.put(f"/api/jobs/{ids[index]}/outcomes", json=update)).raise_for_status()
        (
            await client.put(f"/api/jobs/{ids[4]}/application", json={"state": "completed"})
        ).raise_for_status()
        responded = {"original": {}, "outcomes": dates | {"screen": "2025-01-04"}}
        (await client.put(f"/api/jobs/{ids[2]}/outcomes", json=responded)).raise_for_status()

        async def page(**params):
            response = await client.get("/api/jobs/page", params={"view": "in_progress"} | params)
            return response.raise_for_status().json()

        result = await page(status="awaiting", sort="due", limit=1, offset=1)
        assert result["in_progress"] == 4 and result["total"] == 2
        assert [row["id"] for row in result["items"]] == [ids[0]]
        assert (await page(status="unapplied"))["items"][0]["id"] == ids[1]
        assert (await page(status="applied"))["total"] == 3
        assert (await page(sort="recent"))["items"][0]["id"] == ids[2]
        assert (await page(search="aNaLyST"))["total"] == 1
        assert (await page(search="lake LABS"))["total"] == 4
        assert (await page(search="%"))["total"] == 0
        assert (await page(view="archive", status="awaiting"))["total"] == 1
        assert (await page(limit=0)) == {"items": [], "total": 4, "in_progress": 4}
        agenda = (await client.get("/api/jobs/agenda")).raise_for_status().json()
        assert {j["id"] for j in agenda} == {ids[0], ids[3]}
        assert not (await outsider.get("/api/jobs/agenda")).raise_for_status().json()
        assert model.call_count == 5
