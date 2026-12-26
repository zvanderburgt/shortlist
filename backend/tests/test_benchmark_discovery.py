from argparse import Namespace
from unittest.mock import AsyncMock

from sqlalchemy import event, select

import benchmark_discovery as benchmark
from app.db.models import Listing, ListingGap


async def test_repeat_scan_updates_sightings_and_gap_recency_only(test_env, monkeypatch):
    factory, *_ = test_env
    args = Namespace(boards=1, postings=8, runs=2, paced=False)
    reader = benchmark.FixtureReader(args.postings, args.paced)
    monkeypatch.setattr(benchmark.boards, "check_host", AsyncMock())
    monkeypatch.setattr(benchmark.boards, "public_client", reader.client)
    monkeypatch.setattr(benchmark.discovery, "public_client", reader.client)
    updates = []
    scans = []
    snapshot = benchmark.snapshot

    async def capture(db):
        sightings = dict((await db.execute(select(Listing.id, Listing.last_seen_at))).all())
        gaps = {
            (g.group_id, g.skill_key): g.last_observed_at
            for g in await db.scalars(select(ListingGap))
        }
        scans.append((sightings, gaps, updates.copy()))
        updates.clear()
        return await snapshot(db)

    def record(conn, cursor, statement, parameters, context, many):
        if statement.startswith("UPDATE listings SET"):
            updates.append(statement.split(" WHERE ")[0])

    monkeypatch.setattr(benchmark, "snapshot", capture)
    engine = factory.kw["bind"].sync_engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        await benchmark.run(factory, args, reader)
    finally:
        event.remove(engine, "before_cursor_execute", record)

    (first, observed, initial_writes), (second, refreshed, repeat_writes) = scans
    assert all(second[key] > stamp for key, stamp in first.items())
    assert all(refreshed[key] > stamp for key, stamp in observed.items())
    assert any("fit_detail" in query for query in initial_writes)
    assert sum("last_seen_at" in query for query in repeat_writes) == 1
    assert all("posting" not in query and "fit_detail" not in query for query in repeat_writes)
