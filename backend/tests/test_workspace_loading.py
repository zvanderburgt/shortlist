from uuid import uuid4

from app.db.models import CandidateProfile, Job, JobScore, LlmRun, ProfileClaim
from app.prompts.loader import load_prompt
from tests.conftest import _make_client_for_user


async def test_digest_summary_scopes_counts_and_uses_latest_preferences(test_env):
    factory, owner, guest, settings = test_env
    async with factory.begin() as db:
        for user, verified in [(owner, True), (owner, False), (guest, False)]:
            db.add(
                ProfileClaim(
                    user_id=user.id,
                    category="skill",
                    employer_or_context="",
                    claim_text="Private",
                    verified_by_user=verified,
                )
            )
        db.add_all(
            [
                CandidateProfile(user_id=owner.id, version=1),
                CandidateProfile(user_id=owner.id, version=2, preferences_json={"criteria": {}}),
            ]
        )
    async with _make_client_for_user(factory, owner, settings) as client:
        response = (await client.get("/api/me/summary")).raise_for_status().json()
        assert response == {"claims": 2, "unconfirmed": 1, "has_criteria": True}
    async with _make_client_for_user(factory, guest, settings) as other:
        response = (await other.get("/api/me/summary")).raise_for_status().json()
        assert response == {"claims": 1, "unconfirmed": 1, "has_criteria": False}


async def test_application_pages_filter_and_rank_before_paging(test_env):
    factory, owner, guest, settings = test_env
    async with factory.begin() as db:
        for i in range(26):
            user = guest if i == 25 else owner
            job = Job(
                id=uuid4(),
                user_id=user.id,
                canonical_url_hash=str(i),
                title=f"Developer {i:02}",
                company="Example",
                normalized_company="example",
                description_plain="Long text",
                extracted_json={},
                application_state="in_progress" if i == 0 else "completed",
                outcomes={"applied": "2025-01-01"} if i == 23 else {},
            )
            db.add(job)
            db.add(
                JobScore(
                    user_id=user.id,
                    job_id=job.id,
                    profile_version=1,
                    passed_hard_rules=True,
                    final_score=50,
                )
            )

    async with _make_client_for_user(factory, owner, settings) as client:
        path = "/api/jobs/page?view=archive"
        page = (await client.get(path)).raise_for_status().json()
        assert page["in_progress"] == 1 and page["total"] == 24
        assert len(page["items"]) == 20
        assert page["items"][0]["title"] == "Developer 01"
        assert "description_plain" not in page["items"][0]
        last = (await client.get(path + "&offset=20")).raise_for_status().json()
        assert len(last["items"]) == 4
        assert last["items"][0]["title"] == "Developer 21"
        filtered = (
            (await client.get(path + "&search=LOPER&status=awaiting&limit=1"))
            .raise_for_status()
            .json()
        )
        assert filtered["total"] == 1
        assert filtered["items"][0]["title"] == "Developer 23"
        assert (await client.get(path + "&limit=0")).json()["items"] == []
        assert (await client.get(path + "&limit=101")).status_code == 422
        assert (await client.get(path + "&offset=-1")).status_code == 422


async def test_prompt_details_on_demand_are_hash_checked_and_user_scoped(test_env):
    factory, owner, guest, settings = test_env
    prompt = load_prompt("extract_claims", "v1")
    valid, obsolete = uuid4(), uuid4()
    async with factory.begin() as db:
        for run_id, digest in [(valid, prompt.prompt_hash), (obsolete, "old")]:
            db.add(
                LlmRun(
                    id=run_id,
                    user_id=owner.id,
                    task_type="extract_claims",
                    model_id="test",
                    prompt_version="v1",
                    prompt_hash=digest,
                    status="success",
                )
            )
    path = "/api/ops/llm-usage"
    async with _make_client_for_user(factory, owner, settings) as client:
        summary = (await client.get(path + "?limit=0")).raise_for_status().json()
        assert summary["recent_runs"] == []
        response = (await client.get(path + "?templates=false")).raise_for_status().json()
        runs = {item["id"]: item for item in response["recent_runs"]}
        assert runs[str(valid)]["prompt_available"] and not runs[str(valid)]["prompt_template"]
        assert not runs[str(obsolete)]["prompt_available"]
        template = (await client.get(f"{path}/{valid}/prompt")).raise_for_status().json()
        assert template == {"template": f"{prompt.system}\n\n{prompt.user_template}"}
        assert (await client.get(f"{path}/{obsolete}/prompt")).status_code == 404
    async with _make_client_for_user(factory, guest, settings) as other:
        assert (await other.get(f"{path}/{valid}/prompt")).status_code == 404
