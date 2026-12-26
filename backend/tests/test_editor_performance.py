"""Guard the number of evidence reads as well as the contents of an editor save."""

from sqlalchemy import event

from tests.conftest import _make_client_for_user
from tests.test_editor_workspace import REWRITE, approval, decide, draft, view


async def test_one_library_read_per_distinct_editor_state(test_env):
    factory, owner, _, cfg = test_env
    await draft(test_env)
    engine = factory.kw["bind"].sync_engine
    reads = []

    def trace(conn, cursor, sql, params, context, many):
        if sql.startswith("SELECT"):
            reads.append(sql)

    def check_reads(expected):
        for table in ("source_documents", "profile_claims"):
            assert sum(f"FROM {table}" in sql for sql in reads) == expected
        assert not any("source_documents.raw_text" in sql for sql in reads)
        reads.clear()

    event.listen(engine, "before_cursor_execute", trace)
    try:
        async with _make_client_for_user(factory, owner, cfg) as client:
            ws = await view(client)
            check_reads(1)
            saved = await decide(client, ws, *(approval(b) for b in ws["blocks"]))
            assert REWRITE in saved["markdown"]
            check_reads(2)
            fact = next(b for b in saved["blocks"] if b["kind"] == "bullet")
            revoked = await decide(client, saved, approval(fact, action="dispute"))
            assert REWRITE not in revoked["markdown"]
            check_reads(2)
            assert await view(client) == revoked
            check_reads(1)
            (await client.get("/api/intake/documents")).raise_for_status()
            assert not any("redacted_text" in sql or "raw_text" in sql for sql in reads)
    finally:
        event.remove(engine, "before_cursor_execute", trace)
