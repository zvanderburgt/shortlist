from sqlalchemy import select

from app.db.models import DiscoveryExtraction, Listing, ListingReview, LlmRun
from app.jobs import extraction, local_model
from benchmark_screening import Item, preview, queue
from tests.conftest import _make_client_for_user
from tests.test_ranking import profile, seed


async def test_preview_queue_is_owner_scoped_and_skips_cached_and_filtered(test_env):
    factory, owner, other, settings = test_env
    await seed(factory, owner)
    await seed(factory, other)
    async with _make_client_for_user(factory, owner, settings) as client:
        await profile(client)
    async with factory.begin() as db:
        row = await db.scalar(
            select(Listing).where(Listing.user_id == owner.id, Listing.external_id == "0")
        )
        key = extraction.input_hash(row.posting, settings.llm_fast_model)
        db.add(DiscoveryExtraction(user_id=owner.id, input_hash=key, facts={}))
        saved = await db.scalar(
            select(Listing.group_id).where(Listing.user_id == owner.id, Listing.external_id == "1")
        )
        db.add(ListingReview(user_id=owner.id, group_id=saved, state="saved"))
    async with factory() as db:
        roles, items, counts, _ = await queue(db, owner.id, settings)
        assert roles == {"Warehouse Supervisor": 1, "Logistics Coordinator": 0.8}
        assert counts == dict(
            active_groups=4, rejected=1, repeated_inputs=0, cached_inputs=1, uncached_inputs=2
        )
        assert [item.title for item in items if item.saved] == ["Warehouse Supervisor"]
        assert not (db.new or db.dirty or db.deleted)
        assert await db.scalar(select(LlmRun)) is None


def test_preview_rescues_ambiguous_title_without_promoting_watch(monkeypatch):
    def encode(texts):
        return [[1, 0] if text in {"Developer", "Writes software"} else [0, 1] for text in texts]

    monkeypatch.setattr(local_model, "encode", encode)
    result = preview(
        {"Developer": 1},
        [
            Item("Analyst", "Finance", 60, False, False),
            Item("Analyst", "Writes software", 45, False, True),
            Item("Developer", "", 99, True, False),
        ],
        budget=1,
    )
    assert result["unique_titles"] == 2
    assert result["methods"]["rules"]["saved_recall"] == 0
    assert result["methods"]["title"]["saved_recall"] == 0
    assert result["methods"]["hybrid"]["saved_recall"] == 1
    assert result["changed"] == 1
    assert result["deferred"] == 2
