"""Offline SQLite discovery benchmark. Run from backend with the dev dependencies."""

import argparse
import asyncio
import hashlib
import json
import resource
import sys
import tempfile
import time
from datetime import UTC, datetime
from unittest.mock import patch

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import Settings
from app.db.models import (
    Base,
    CandidateProfile,
    DiscoveryRun,
    Listing,
    ListingGap,
    ProfileClaim,
    User,
)
from app.jobs import boards, discovery
from app.jobs.criteria import SOFTWARE
from app.jobs.sources import Board, Preferences

BODY = "Build reliable products with the team and document new features. " * 32
STACK = ("C# ASP.NET Core REST API React TypeScript SQL Server Azure", "C#", "Java", "C#")


def peak_mib():
    if sys.platform == "linux":
        # An exec can inherit ru_maxrss from the process that launched Python.
        with open("/proc/self/status") as status:
            for line in status:
                if line.startswith("VmHWM:"):
                    return round(int(line.split()[1]) / 1024, 1)
    units = 1024**2 if sys.platform == "darwin" else 1024
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / units, 1)


def posting(index):
    title = "Senior Developer" if index % 4 == 3 else "Software Developer"
    return {
        "jobPostingId": index + 1,
        "jobTitle": f"{title} {index}",
        "jobDescription": f"<p>{BODY}{STACK[index % 4]} AWS Kotlin Kubernetes</p>",
        "postingLocations": [{"isoCountryCode": "CA", "city": "Toronto"}],
    }


class FixtureReader(boards.Boards):
    def __init__(self, count, paced):
        super().__init__()
        self.count, self.paced = count, paced
        self.durations = []
        self.pages = 0

    def respond(self, request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        if request.url.path == "/api/auth/csrf":
            return httpx.Response(200, json={"csrfToken": "fixture"})
        if request.method == "POST":
            self.pages += 1
            start = json.loads(request.content)["paginationStart"]
            rows = [posting(i) for i in range(start, min(start + 25, self.count))]
            return httpx.Response(200, json={"maxCount": self.count, "jobPostings": rows})
        return httpx.Response(200)

    def client(self):
        return httpx.AsyncClient(transport=httpx.MockTransport(self.respond), trust_env=False)

    async def read(self, *args, **kwargs):
        if not self.paced:
            self.ready.clear()
        return await super().read(*args, **kwargs)

    async def fetch(self, *args, **kwargs):
        start = time.perf_counter()
        try:
            return await super().fetch(*args, **kwargs)
        finally:
            self.durations.append(round(time.perf_counter() - start, 3))


async def seed(factory, count):
    targets = [
        Board(name=f"Example {i}", url=f"https://jobs.dayforcehcm.com/en-CA/demo{i}/jobs")
        for i in range(count)
    ]
    async with factory.begin() as db:
        user = User(
            email="fixture@example.invalid",
            discovery_preferences=Preferences(followed_only=True, followed=targets).model_dump(),
        )
        db.add(user)
        await db.flush()
        db.add(
            CandidateProfile(
                user_id=user.id,
                preferences_json={
                    "criteria": SOFTWARE.model_dump(),
                    "target_roles": ["Software Developer"],
                },
                skill_aliases_json={"Kubernetes": ["cluster platform"]},
            )
        )
        db.add(
            ProfileClaim(
                user_id=user.id,
                category="skill",
                employer_or_context="Example",
                claim_text="Managed the cluster platform",
                verified_by_user=True,
            )
        )
        return user.id


async def snapshot(db):
    # Fail on any changed group, first-seen time, decision, evaluation stamp or gap history.
    digest = hashlib.sha256()
    counts = {}
    rows = await db.stream(
        select(
            Listing.id,
            Listing.group_id,
            Listing.first_seen_at,
            Listing.decision,
            Listing.evaluated_at,
            Listing.misses,
        ).order_by(Listing.id)
    )
    async for row in rows:
        digest.update(repr(row).encode())
        counts[row.decision] = counts.get(row.decision, 0) + 1
    gaps = await db.stream(
        select(ListingGap.group_id, ListingGap.skill_key, ListingGap.first_observed_at).order_by(
            ListingGap.group_id, ListingGap.skill_key
        )
    )
    n = 0
    async for gap in gaps:
        digest.update(repr(gap).encode())
        n += 1
    return digest.digest(), counts, n


async def run(factory, args, reader):
    owner = await seed(factory, args.boards)
    ctx = {"factory": factory, "boards": reader, "settings": Settings(_env_file=None)}
    baseline = None
    print(json.dumps(dict(args=vars(args), startup_mib=peak_mib())), flush=True)
    for iteration in range(args.runs):
        reader.durations.clear()
        reader.pages = 0
        async with factory.begin() as db:
            user = await db.get(User, owner, with_for_update=True)
            uid = (await discovery.queue_run(db, user, "manual", datetime.now(UTC))).id
        times = []
        cpu = time.process_time()
        while True:
            start = time.perf_counter()
            async with asyncio.timeout(discovery.JOB_TIMEOUT):
                await discovery.check_sources(ctx, str(uid))
            times.append(round(time.perf_counter() - start, 3))
            async with factory() as db:
                job = await db.get(DiscoveryRun, uid)
                if job.status != "queued":
                    break
        cpu = round(time.process_time() - cpu, 3)
        async with factory() as db:
            state, counts, gaps = await snapshot(db)
        print(
            json.dumps(
                dict(
                    run=iteration + 1,
                    status=job.status,
                    pages=reader.pages,
                    fetch_seconds=reader.durations,
                    worker_seconds=times,
                    cpu_seconds=cpu,
                    ranking_ms=job.report["ranking"].get("elapsed_ms"),
                    peak_mib=peak_mib(),
                    new=job.report["new"],
                    seen=job.report["seen"],
                    decisions=counts,
                    gaps=gaps,
                    errors=[r["error"] for r in job.report["results"] if "error" in r],
                )
            ),
            flush=True,
        )
        if job.status != "completed":
            raise SystemExit("Incomplete snapshot. See the per-source errors above.")
        unit = args.boards * args.postings // 4
        assert counts == {"match": unit, "watch": unit, "reject": unit * 2}
        assert gaps == unit * 6
        assert job.report["new"] == (0 if iteration else unit * 4)
        assert job.report["seen"] == unit * 4
        assert baseline is None or state == baseline
        baseline = state


async def main(args, reader):
    with tempfile.TemporaryDirectory() as folder:
        engine = create_async_engine(f"sqlite+aiosqlite:///{folder}/benchmark.db")
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            await run(
                async_sessionmaker(engine, expire_on_commit=False, autoflush=False), args, reader
            )
        finally:
            await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--boards", type=int, default=1)
    parser.add_argument("--postings", type=int, default=324)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--paced", action="store_true", help="Keep production request delays")
    options = parser.parse_args()
    if min(options.boards, options.runs, options.postings) < 1 or options.postings % 4:
        parser.error("Use positive counts and a multiple of four postings per board.")
    # All HTTP goes to an in-process handler. Skip DNS even for the public host.
    reader = FixtureReader(options.postings, options.paced)
    with (
        patch.object(boards, "check_host"),
        patch.object(boards, "public_client", reader.client),
        patch.object(discovery, "public_client", reader.client),
    ):
        asyncio.run(main(options, reader))
