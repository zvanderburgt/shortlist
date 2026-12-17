"""Exercise migrations and restore on isolated synthetic databases. Run from backend/."""

import argparse
import asyncio
import os
import subprocess
import sys
import tempfile
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import select
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.models import CandidateProfile, DiscoveryRun, Listing, ListingGap, User
from app.jobs import boards, digest, discovery, gaps, mail, ranking, workspace
from app.jobs.criteria import SOFTWARE
from app.jobs.discovery import pending, store_board
from app.jobs.schemas import ManualJob
from app.jobs.sources import CATALOG
from benchmark_discovery import FixtureReader, run

BASE = "0012_digests"
OWNER = uuid.UUID(int=1)
FIRST = datetime(2024, 1, 2, tzinfo=UTC)


def invoke(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def migrate(*args):
    invoke(sys.executable, "-m", "alembic", *args)


def sql(database, script):
    invoke("psql", "-X", "-v", "ON_ERROR_STOP=1", "-d", database, input=script.encode())


async def benchmark():
    """Run the paced fixture against the fresh schema, before seeding legacy data."""
    args = argparse.Namespace(postings=400, boards=1, paced=True, runs=1)
    reader = FixtureReader(args.postings, args.paced)
    engine = create_async_engine(os.environ["DATABASE_URL"])
    try:
        with (
            patch.object(boards, "check_host"),
            patch.object(boards, "public_client", reader.client),
            patch.object(discovery, "public_client", reader.client),
        ):
            await run(
                async_sessionmaker(engine, expire_on_commit=False, autoflush=False), args, reader
            )
    finally:
        await engine.dispose()


async def verify():
    engine = create_async_engine(os.environ["DATABASE_URL"])
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    now = datetime.now(UTC)
    try:
        async with factory.begin() as db:
            profile = await db.scalar(select(CandidateProfile))
            profile.preferences_json = {"criteria": SOFTWARE.model_dump()}
            assert (await db.scalar(select(Listing))).first_seen_at == FIRST
            posting = ManualJob(
                company="Pine",
                title="Software Developer",
                description="C# AWS",
                url=CATALOG[0].url + "/jobs/1",
            )
            for board in CATALOG[:2]:
                await store_board(db, OWNER, board, {"1": posting})
                await db.flush()
        for _ in range(3):
            assert (await ranking.rank(factory, OWNER))["count"] == 2
        async with factory.begin() as db:
            assert (
                await db.scalar(select(Listing).where(Listing.external_id == "legacy"))
            ).first_seen_at == FIRST
            assert len(list(await db.scalars(select(ListingGap)))) == 1
            assert (await gaps.report(db, OWNER, None, None, 10, True))[0]["count"] == 1
            result = await workspace.page(
                db, OWNER, "inbox", "", "", None, "all", None, "fit", 0, "watch"
            )
            assert result["total"] == 1
            report = await digest.summary(
                db, OWNER, mail.Preferences(), now - timedelta(days=1), datetime.now(UTC)
            )
            assert report["watch_count"] == 1 and report["matches"] == 0
            assert await pending(db, datetime.now(UTC))
            run = await db.scalar(select(DiscoveryRun))
            assert run.report["targets"] == [CATALOG[0].url]
            assert (await db.get(User, OWNER)).next_discovery_at is None
    finally:
        await engine.dispose()


def main():
    # Never accept the application's DATABASE_URL or a caller-supplied database name.
    host = os.environ["PGHOST"]
    user = os.environ["PGUSER"]
    os.environ["POSTGRES_USER"] = user
    if not Path(host).is_absolute():
        raise ValueError("Use a local PostgreSQL socket directory for PGHOST.")
    if not __debug__:
        raise RuntimeError("Enable Python assertions for this drill.")
    database = "shortlist_verify_" + uuid.uuid4().hex
    os.environ["DATABASE_URL"] = URL.create(
        "postgresql+asyncpg",
        username=user,
        database=database,
        query={"host": host, "port": os.getenv("PGPORT", "5432")},
    ).render_as_string()
    invoke("createdb", "-T", "template0", database)
    try:
        migrate("upgrade", "head")
        migrate("check")
        asyncio.run(benchmark())
        sql(database, "DELETE FROM users WHERE email='fixture@example.invalid';")
        migrate("downgrade", BASE)
        sql(
            database,
            f"""
            INSERT INTO users(id,email) VALUES (gen_random_uuid(),'two@example.test');
            INSERT INTO candidate_profiles(id,user_id) VALUES(gen_random_uuid(),'{OWNER}');
            INSERT INTO jobs(id,user_id,canonical_url_hash,title,company,normalized_company,
                             description_plain)
            VALUES(gen_random_uuid(),'{OWNER}','manual','Analyst','Lake','lake','Manual job');
            INSERT INTO listings(id,user_id,board_url,external_id,canonical_url_hash,
                                 search_text,posting,group_id,first_seen_at)
            VALUES (gen_random_uuid(),'{OWNER}','{CATALOG[0].url}','legacy','legacy','legacy',
                '{{"company":"Lake","title":"Analyst","description":"Legacy","url":"https://example.test/legacy"}}',
                gen_random_uuid(),'{FIRST.isoformat()}');
            INSERT INTO listing_reviews SELECT user_id,group_id,'saved' FROM listings;
            INSERT INTO daily_digests(id,user_id,created_at,report,status,version,
                                      attempts,digest_date)
            VALUES(gen_random_uuid(),'{OWNER}',now(),'{{"matches":0}}','in_app',0,0,'2024-01-02');
        """,
        )
        for iteration in range(2):
            migrate("upgrade", "head")
            sql(
                database,
                f"""
                DO $$ BEGIN
                  IF (SELECT count(*) FROM listings WHERE decision IS NULL
                      AND first_seen_at='{FIRST.isoformat()}') <> 1
                      OR (SELECT application_state FROM jobs) IS DISTINCT FROM 'in_progress'
                      OR (SELECT state FROM listing_reviews) IS DISTINCT FROM 'saved'
                      OR (SELECT report FROM daily_digests)
                         IS DISTINCT FROM '{{"matches":0}}'::jsonb
                  THEN RAISE EXCEPTION 'Legacy snapshot changed'; END IF;
                END $$;
                INSERT INTO criteria_presets(id,user_id,name,name_key,criteria)
                SELECT gen_random_uuid(),id,'Test','test','{{}}' FROM users;
                DO $$ BEGIN
                  BEGIN
                    INSERT INTO criteria_presets(id,user_id,name,name_key,criteria)
                    VALUES (gen_random_uuid(),'{OWNER}','Test','test','{{}}');
                    RAISE EXCEPTION 'Duplicate owner key accepted';
                  EXCEPTION WHEN unique_violation THEN NULL; END;
                  BEGIN
                    INSERT INTO pending_targets VALUES(gen_random_uuid(),'invalid',now(),false);
                    RAISE EXCEPTION 'Missing owner accepted';
                  EXCEPTION WHEN foreign_key_violation THEN NULL; END;
                END $$;
                INSERT INTO source_schedules(user_id,target,enabled,recurrence,at,timezone,next_at)
                VALUES('{OWNER}','{CATALOG[0].url}',true,'daily','07:00','UTC',
                       now()-interval '1 hour');
            """,
            )
            if iteration == 0:
                migrate("downgrade", BASE)
        migrate("check")
        asyncio.run(verify())
        with tempfile.TemporaryFile() as dump:
            invoke("pg_dump", "-Fc", database, stdout=dump)
            dump.seek(0)
            invoke("sh", "../scripts/test-restore.sh", stdin=dump)
    finally:
        invoke("dropdb", database)


if __name__ == "__main__":
    main()
