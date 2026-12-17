from datetime import UTC, datetime, timedelta

from pydantic import HttpUrl

from app.jobs import digest, mail
from app.jobs.discovery import store_board
from app.jobs.ranking import rank
from app.jobs.schemas import ManualJob
from app.jobs.sources import CATALOG
from tests.conftest import _make_client_for_user

API = "/api/sources/handled"


async def test_external_review_scope_and_suppression(test_env):
    factory, owner, other, settings = test_env
    a, b = CATALOG[:2]
    item = ManualJob(
        title="Software Developer",
        company="Blue Lake",
        description="React",
        url=a.url + "/jobs/123",
    )
    async with factory.begin() as db:
        await store_board(db, owner.id, a, {"123": item})
        await db.flush()
        await store_board(
            db,
            owner.id,
            b,
            {
                "copy": item,
                "123": item.model_copy(
                    update={"company": "Pine", "url": HttpUrl(b.url + "/jobs/123")}
                ),
            },
        )
    async with (
        _make_client_for_user(factory, owner, settings) as client,
        _make_client_for_user(factory, other, settings) as stranger,
    ):

        async def inbox():
            return (await client.get("/api/sources/listings")).json()["items"]

        async def summary():
            now = datetime.now(UTC)
            async with factory() as db:
                return await digest.summary(
                    db,
                    owner.id,
                    mail.Preferences(min_fit=0),
                    now - timedelta(days=1),
                    now + timedelta(seconds=1),
                )

        async def add(*entries):
            body = {"entries": entries}
            review = (await client.post(API, json=body)).json()
            count = len((await client.get(API)).json())
            body["confirmation"] = review["confirmation"]
            assert (await stranger.post(API, json=body)).status_code == 409
            assert (await client.post(API, json=body)).json()["added"] == len(review["entries"])
            assert (await client.post(API, json=body)).json() == {"added": 0}
            assert len((await client.get(API)).json()) == count + len(review["entries"])
            return review

        await rank(factory, owner.id)
        before = await inbox()
        phrase = {"kind": "company", "value": "  LAKE "}
        assert (await add(phrase, phrase))["duplicates"] == 1
        assert len(await inbox()) == 2
        assert sum(row["possible_package"] for row in await inbox()) == 1
        assert [row["fit"] for row in await inbox()] == [row["fit"] for row in before]
        assert (await summary())["matches"] == 2
        await add(dict(kind="posting_id", board_url=a.url, value="123"))
        assert (await rank(factory, owner.id))["count"] == 1
        assert [x["posting"]["company"] for x in await inbox()] == ["Pine"]
        assert (await summary())["matches"] == 1
        records = (await client.get(API)).json()
        assert (await stranger.get(API)).json() == []
        path = API + "/" + next(r["id"] for r in records if r["kind"] == "posting_id")
        assert (await stranger.delete(path)).status_code == 404
        assert (await client.delete(path)).status_code == 204
        assert len(await inbox()) == 2
        await add(dict(kind="url", value=str(item.url) + "?utm_source=new#top"))
        assert len(await inbox()) == 1
        for entry in [
            dict(kind="posting_id", value="1"),
            dict(kind="url", value="https://a:b@example.com/"),
            dict(kind="title", value="  "),
        ]:
            assert (await client.post(API, json={"entries": [entry]})).status_code == 422
