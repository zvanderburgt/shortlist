"""Offline fixture for the archived a738bad test harness. See docs/resume-benchmark.md."""

import hashlib
import json
from pathlib import Path

import pymupdf
import respx
from bs4 import BeautifulSoup
from playwright.async_api import async_playwright

from app.db.models import Job, JobScore, ProfileClaim
from app.resume.library import library
from tests.conftest import _make_client_for_user
from tests.test_resume_print import normalize
from tests.test_variants import completion

FACTS = {
    "api": "Built Postgres APIs serving 1,500 users in 200ms.",
    "test": "Added contract tests for compatibility with older clients.",
    "lesson": "Taught volunteers to run emergency response drills.",
    "design": "Tested museum exhibits with visitors who use screen readers.",
    "degree": "Bachelor of Science",
}
JOBS = {
    "gitlab": ("Backend Engineer", "Maintain API compatibility.", ["api", "test"]),
    "design": ("Exhibit Designer", "Design accessible museum exhibits.", ["design"]),
    "trainer": ("Safety Trainer", "Teach emergency response.", ["lesson"]),
}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, data):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2)


async def test_capture_synthetic_control(test_env):
    # Run only in a clean private git archive, with this file copied into tests/.
    backend = Path(__file__).resolve().parents[1]
    control = json.loads((backend / "benchmark_resume_baseline.json").read_bytes())
    app = backend / "app"
    for prompt, expected in control["prompts"].items():
        assert sha(app / "prompts" / f"{prompt}.yaml") == expected
    assert sha(app / "resume/templates/resume.html") == control["template_sha256"]
    root = backend.parent / "synthetic-control"
    root.mkdir(mode=0o700)
    factory, user, _, settings = test_env
    settings.llm_deep_model = "offline-scripted-v1"
    facts = [
        dict(
            id=key,
            claim_text=text,
            category="education" if key == "degree" else "project",
            employer_or_context="Example College" if key == "degree" else "Example Studio",
            verified_by_user=True,
            provenance="owner",
        )
        for key, text in FACTS.items()
    ]
    jobs = {}
    async with factory.begin() as db:
        for fact in facts:
            db.add(ProfileClaim(**fact, user_id=user.id))
        for case, (title, posting, _) in JOBS.items():
            job = Job(
                title=title,
                description_plain=posting,
                user_id=user.id,
                company="Example",
                normalized_company="example",
                canonical_url_hash=hashlib.sha256(case.encode()).hexdigest(),
            )
            db.add(job)
            db.add(JobScore(user_id=user.id, job=job, profile_version=1, passed_hard_rules=True))
            jobs[case] = job
    async with factory() as db:
        rows, *_ = await library(db, user.id)
        revisions = {k: r["evidence_revision"] for k, r in rows.items()}
    assert revisions.keys() == FACTS.keys()
    replies = {}
    for case, (_, _, keys) in JOBS.items():
        lines = [
            dict(kind="bullet", source_ids=[k], text=FACTS[k].replace("Built", "Developed"))
            for k in keys
        ]
        replies[case] = [dict(lines=lines)]
    outline = dict(stories=[dict(focus="delivery", source_ids=["api", "test", "design", "lesson"])])
    replies["gitlab"] = [
        outline,
        *replies["gitlab"],
        dict(decisions=[dict(index=0, verdict="supported")], gaps=[]),
    ]
    async with (
        _make_client_for_user(factory, user, settings) as client,
        respx.mock(assert_all_mocked=True) as router,
        async_playwright() as driver,
    ):
        browser = await driver.chromium.launch()
        page = await browser.new_page(offline=True)
        write(
            root / "inputs.json",
            dict(
                synthetic=True,
                workflow=control,
                jobs=JOBS,
                facts=facts,
                selected_sources=["owner"],
                eligible_revisions=revisions,
                scripted_responses=replies,
                chromium=browser.version,
                generation=settings.model_dump(
                    include={
                        "llm_base_url",
                        "llm_deep_model",
                        "llm_deep_thinking",
                        "llm_max_retries",
                        "llm_timeout_seconds",
                        "llm_tailor_resume_tokens",
                        "max_daily_requests",
                        "max_daily_tokens",
                    }
                ),
            ),
        )
        route = router.post(f"{settings.llm_base_url}/chat/completions")
        for case, job in jobs.items():
            folder = root / case
            folder.mkdir()
            route.reset()
            route.mock(side_effect=[completion(**response) for response in replies[case]])
            result = await client.post(f"/api/jobs/{job.id}/tailor?mode=draft")
            variant = result.raise_for_status().json()
            write(folder / "initial.json", variant)
            audit = variant["validation_report_json"]["generation"]
            assert audit["master_reused"] == (case != "gitlab")
            assert audit["fallback"] is None and len(route.calls) == len(replies[case])
            assert {
                r["id"]: r["evidence_revision"]
                for r in variant["validation_report_json"]["choices"]
            } == revisions
            write(folder / "requests.json", [json.loads(c.request.content) for c in route.calls])
            (folder / "resume.txt").write_text(variant["rendered_markdown"], encoding="utf-8")
            html = variant["rendered_html"]
            await page.set_content(html)
            for paper in ("Letter", "A4"):
                path = folder / f"{paper.lower()}.pdf"
                await page.pdf(format=paper, scale=1, path=path)
                with pymupdf.open(path) as pdf:
                    assert len(pdf) == 1
                    assert normalize(pdf[0].get_text()) == normalize(
                        BeautifulSoup(html, "html.parser").body.get_text()
                    )
        await browser.close()
    write(
        root / "sha256.json",
        {str(p.relative_to(root)): sha(p) for p in root.rglob("*") if p.is_file()},
    )
