from datetime import date
from math import log2

from sqlalchemy import select

from app.db.models import DiscoveryExtraction, Listing, ListingReview, ProfileClaim
from app.jobs.discovery import store_board
from app.jobs.feeds import FEEDS
from app.jobs.ranking import estimate, rank, terms
from app.jobs.schemas import ManualJob
from app.jobs.sources import CATALOG, SavedSearch
from app.resume.schemas import ProfilePreferencesSchema
from tests.conftest import _make_client_for_user

URL = "/api/sources/listings"


async def test_overlapping_searches_show_each_posting_destination_once(test_env):
    factory, owner, _, settings = test_env
    url = "https://example.com/apply?id=42"
    alternate = "https://other.example/jobs/123"
    for query, link in [
        ("Dispatcher", url),
        ("Dispatcher Toronto", url),
        ("Dispatcher Ontario", url + "&utm_source=google"),
        ("Fleet", alternate),
    ]:
        job = ManualJob(
            title="Dispatcher", company="Pine", description="Coordinate trucks", url=link
        )
        async with factory.begin() as db:
            await store_board(db, owner.id, SavedSearch(query=query), {"a": job})

    async with factory() as db:
        first = await db.scalar(
            select(Listing.id).where(Listing.board_url == SavedSearch(query="Dispatcher").url)
        )
    async with _make_client_for_user(factory, owner, settings) as client:
        [item] = (await client.get(URL, params={"listing_id": first})).json()["items"]
        assert item["links"] == [
            {"source": "Google Jobs", "url": url},
            {"source": "Google Jobs", "url": alternate},
        ]


async def test_clear_discovery_scoped_confirmed_and_idle(test_env):
    factory, owner, other, settings = test_env
    board = CATALOG[0]
    posting = ManualJob(
        title="Dispatcher",
        company="Pine",
        description="Coordinate trucks",
        url=board.url + "/jobs/123",
    )
    async with factory.begin() as db:
        for user in (owner, other):
            await store_board(db, user.id, board, {"a": posting})
            db.add(DiscoveryExtraction(user_id=user.id, input_hash="a" * 64, facts={}))
    async with _make_client_for_user(factory, owner, settings) as client:
        item = (await client.get(URL)).json()["items"][0]
        await client.put(f"{URL}/{item['id']}/review", json={"state": "saved"})
        assert (await client.delete(URL)).status_code == 422
        assert (await client.get(URL + "?view=saved")).json()["items"]
        assert (await client.delete(URL + "?confirm=all")).status_code == 204
        async with factory() as db:
            for model in (Listing, DiscoveryExtraction):
                assert (await db.scalars(select(model.user_id))).all() == [other.id]
            assert not await db.scalar(select(ListingReview))
        async with factory.begin() as db:
            await store_board(db, owner.id, board, {"a": posting})
        assert (await client.get(URL)).json()["items"]
        assert (await client.post("/api/sources/rank")).status_code == 202
        assert (await client.delete(URL + "?confirm=all")).status_code == 409
        assert (await client.get(URL)).json()["items"]


async def test_group_review_survives_expiry_and_scoring(test_env):
    factory, owner, other, settings = test_env
    board, feed = CATALOG[0], FEEDS[0]

    def posting(url):
        return ManualJob(
            title="Dispatcher",
            company="Pine",
            work_mode="remote",
            description="Coordinate trucks",
            url=url,
        )

    a = posting(board.url + "/jobs/123")
    b = posting(feed.url.split("/remote-jobs")[0] + "/remote-jobs/pine")

    async def save(source, jobs):
        async with factory.begin() as db:
            await store_board(db, owner.id, source, jobs)

    await save(board, {"a": a})
    async with (
        _make_client_for_user(factory, owner, settings) as client,
        _make_client_for_user(factory, other, settings) as second,
    ):

        async def page(view="inbox"):
            return (await client.get(URL, params={"view": view})).json()["items"]

        item = (await page())[0]
        path = f"{URL}/{item['id']}/review"
        focused = f"{URL}?listing_id={item['id']}"
        assert (await second.get(focused)).status_code == 404
        assert (await client.get(focused)).json()["focused_view"] == "inbox"
        assert (await second.put(path, json={"state": "saved"})).status_code == 404
        assert (await client.put(path, json={"state": "invalid"})).status_code == 422
        for _ in range(2):
            assert (await client.put(path, json={"state": "dismissed"})).is_success
        await save(feed, {"b": b})
        assert not await page()
        current = (await client.get(focused)).json()
        assert current["focused_view"] == "dismissed"
        assert len(current["items"]) == 1 and current["items"][0]["id"] == item["id"]
        assert len((await page("dismissed"))[0]["links"]) == 2
        assert (await rank(factory, owner.id))["count"] == 0
        assert not (await second.get(URL + "?view=dismissed")).json()["items"]
        await client.put(path, json={"state": "inbox"})
        assert len(await page()) == 1
        await client.put(path, json={"state": "saved"})
        assert (await rank(factory, owner.id))["count"] == 1
        for _ in range(3):
            await save(board, {})
            await save(feed, {})
        assert (await page("saved"))[0]["expired"]
        assert (await client.get(focused)).json()["items"][0]["expired"]
        await save(feed, {"b": b})
        row = (await page("saved"))[0]
        assert not row["expired"] and row["source"] == feed.name
        current = (await client.get(focused)).json()
        assert current["focused_view"] == "saved"
        assert current["items"][0]["id"] == row["id"]
        assert not await page()
        await client.put("/api/profile", json={"preferences": {"blocked_companies": ["Pine"]}})
        job = (await client.post("/api/jobs/manual", json=row["posting"])).json()
        assert (await page("saved"))[0]["job_id"] == job["id"]
        await client.put(path, json={"state": "inbox"})
        assert not await page() and not await page("saved")
        assert (await client.get(focused)).json()["items"][0]["job_id"] == job["id"]
        assert (await client.delete(URL + "?confirm=all")).status_code == 204
        assert (await client.get(focused)).status_code == 404
        assert len((await client.get("/api/jobs")).json()) == 1


async def test_inbox_filters_and_live_verified_evidence(test_env):
    factory, owner, _, settings = test_env
    board = next(b for b in CATALOG if "greenhouse.io" in b.url)
    async with factory.begin() as db:
        claim = ProfileClaim(
            user_id=owner.id,
            category="skill",
            employer_or_context="Depot",
            claim_text="Dispatch and fleet management",
            verified_by_user=True,
        )
        db.add(claim)
        await store_board(
            db,
            owner.id,
            board,
            {
                str(i): ManualJob(
                    title="Driver" if i == 0 else "Dispatcher",
                    company=f"Company {12 - i:02}",
                    work_mode="hybrid" if i else "onsite",
                    location="Toronto",
                    description="Fleet logistics",
                    url=board.url + f"/jobs/{i}",
                )
                for i in range(12)
            },
        )
    async with _make_client_for_user(factory, owner, settings) as client:

        async def page(**params):
            return (await client.get(URL, params=params)).raise_for_status().json()

        assert (await page(fit="pending"))["total"] == 12
        await client.put(
            "/api/profile",
            json={
                "preferences": {"target_roles": ["Dispatcher"], "work_modes": ["hybrid"]},
                "skill_aliases": {"dispatch": ["logistics"]},
            },
        )
        await rank(factory, owner.id)
        result = await page(
            fit="eligible",
            min_fit=50,
            work_mode="hybrid",
            q="Toronto",
            source="Greenhouse",
            sort="company",
        )
        assert result["total"] == 11 and result["more"]
        assert result["items"][0]["posting"]["company"] == "Company 01"
        evidence = result["items"][0]["evidence"]
        assert evidence["fleet"]["text"] == claim.claim_text
        assert evidence["logistics"]["alias"]
        assert (await page(fit="filtered"))["total"] == 1
        assert len((await page(offset=10))["items"]) == 2
        assert not (await page(source="Lever"))["items"]
        assert not (await page(min_fit=100))["items"]
        async with factory.begin() as db:
            (await db.get(ProfileClaim, claim.id)).verified_by_user = False
        assert not (await page())["items"][0]["evidence"]
        assert (await client.get(URL + "?min_fit=101")).status_code == 422


def test_known_posting_ranking():
    # Abbreviated examples from the discovery run. Grades fixed on a 0–3 scale.
    prefs = ProfilePreferencesSchema(
        target_roles=["Full Stack Developer", "Software Developer"],
        target_locations=["Toronto"],
        max_seniority="intermediate",
    )
    ctx = (
        prefs,
        ["Backend Engineer", "AI Developer"],
        terms("Python React SQL TypeScript Azure database"),
        "",
        1,
    )
    examples = [
        ("Enterprise Sales Engineer", "Worldwide", "B2B sales", 0, True),
        ("Staff Nurse", "Canada", "Patient care", 0, True),
        ("AI Creative Engineer", "Worldwide", "Social media campaigns", 0, False),
        ("Software Engineer", "USA Only", "Python React SQL TypeScript database", 0, True),
        ("Software Engineer, Security", "Toronto", "Python Azure", 1, False),
        ("Intermediate Backend Engineer", "Worldwide", "Python database", 2, False),
        ("Senior React Full-stack Developer", "Worldwide", "React SQL", 0, True),
        ("Graphic Designer", "Worldwide", "Graphic design", 0, True),
        ("Full-Stack Developer", "Worldwide", "React TypeScript", 3, False),
        ("Staff Software Engineer", "Worldwide", "SQL Python", 0, True),
        ("Front-End Developer", "Worldwide", "TypeScript React", 1, False),
        (
            "Intermediate Backend Engineer, Pipeline Authoring",
            "Worldwide",
            "Python database SQL",
            2,
            False,
        ),
        (
            "Software Engineer Position - React and Rest",
            "Worldwide",
            "React database SQL TypeScript",
            2,
            False,
        ),
    ]
    ranked = []
    for title, location, description, grade, blocked in examples:
        detail = estimate(
            dict(
                title=title,
                location=location,
                description=description,
                company="Example",
                work_mode="remote",
            ),
            ctx,
            date.today(),
        )
        assert bool(detail["filters"]) == blocked, title
        if not blocked:
            ranked.append((detail["rules"], grade))

    def dcg(grades):
        return sum((2**g - 1) / log2(i + 2) for i, g in enumerate(grades[:5]))

    grades = [g for _, g in sorted(ranked, key=lambda row: -row[0])]
    ndcg = dcg(grades) / dcg(sorted(grades, reverse=True))
    print(f"NDCG@5 {ndcg:.3f}")
    assert ndcg >= 0.80
    for title, location in [("Developer", "Worldwide"), ("Developer", "USA, Canada")]:
        assert not estimate(
            dict(
                title=title,
                company="Example",
                description="Role",
                location=location,
                work_mode="remote",
            ),
            ctx,
            date.today(),
        )["filters"]


async def test_decision_filter_before_pagination_and_independent_reviews(test_env):
    from sqlalchemy import select

    from app.db.models import Listing
    from app.jobs.sources import Board

    factory, owner, other, settings = test_env
    board = Board(name="Lake", url="https://jobs.eu.lever.co/lake")
    async with factory.begin() as db:
        await store_board(
            db,
            owner.id,
            board,
            {
                str(i): ManualJob(
                    title=f"Developer {i}",
                    company="Lake",
                    description="React",
                    url=f"{board.url}/{i}",
                )
                for i in range(25)
            },
        )
        await db.flush()
        for row in await db.scalars(select(Listing)):
            index = int(row.external_id)
            row.decision = "match" if index < 12 else "watch" if index < 24 else "reject"
            row.fit = 90 if index < 12 else 30 if index < 24 else -1
    async with (
        _make_client_for_user(factory, owner, settings) as client,
        _make_client_for_user(factory, other, settings) as outsider,
    ):
        query = dict(decision="watch", source="Lever")
        first = (await client.get(URL, params=query)).json()
        assert first["total"] == 12 and len(first["items"]) == 10 and first["more"]
        assert all(row["decision"] == "watch" for row in first["items"])
        assert len((await client.get(URL, params=dict(query, offset=10))).json()["items"]) == 2
        assert not (await client.get(URL, params=dict(query, min_fit=50))).json()["total"]
        assert (await client.get(URL, params=dict(decision="reject", fit="filtered"))).json()[
            "total"
        ] == 1
        assert (await client.get(URL, params=dict(decision="saved"))).status_code == 422
        assert not (await outsider.get(URL, params=query)).json()["total"]
        ids = [row["id"] for row in first["items"][:2]]
        bulk = f"{URL}/reviews"
        body = dict(ids=ids, state="dismissed", dismissal={"note": "Too far"})
        assert (await outsider.put(bulk, json=body)).status_code == 404
        missing = "00000000-0000-0000-0000-000000000000"
        assert (await client.put(bulk, json=dict(body, ids=[*ids, missing]))).status_code == 404
        assert (await client.get(URL, params=query)).json()["total"] == 12
        assert (await client.put(bulk, json=dict(ids=ids, state="saved"))).is_success
        saved = (await client.get(URL, params=dict(query, view="saved"))).json()
        assert {row["id"] for row in saved["items"]} == set(ids)
        assert (await client.get(URL, params=query)).json()["total"] == 10
        assert (await client.put(bulk, json=dict(ids=ids, state="inbox"))).is_success
        assert (await client.get(URL, params=query)).json()["total"] == 12
        assert (await client.put(bulk, json=body)).is_success
        dismissed = (await client.get(URL, params=dict(query, view="dismissed"))).json()
        assert {row["id"] for row in dismissed["items"]} == set(ids)
        assert all(row["dismissal"]["note"] == "Too far" for row in dismissed["items"])
        assert (await client.put(bulk, json=dict(ids=ids, state="inbox"))).is_success
        assert (await client.get(URL, params=query)).json()["total"] == 12
        uid = first["items"][0]["id"]
        for state in ("saved", "dismissed", "inbox"):
            assert (await client.put(f"{URL}/{uid}/review", json={"state": state})).is_success
            result = (await client.get(URL, params=dict(query, view=state))).json()
            assert any(row["id"] == uid and row["decision"] == "watch" for row in result["items"])
            assert (await client.get(URL, params=dict(decision="match"))).json()["total"] == 12
