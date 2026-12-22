from app.api.variants import library
from app.resume.experience import evidence
from tests.test_variants import setup as setup


async def test_support_is_local_scoped_and_reversible(setup, test_env):
    client, other, _, provider, _ = setup
    factory, user, *_ = test_env
    raw = """# Notes
- Validated vendor feeds
- Validated vendor feeds
- Built Postgres APIs serving 2,000 users in 200ms.
- We developed a prototype
- API_KEY=private-marker
- Call a@example.com
- host.service.internal
## Project library (notes)
- [[Public file]] — omit prose
### More details
- [[Nested file]]
- Internal notes
## Variant log
- Private application [[Private file]]
"""
    preview = (await client.post("/api/support/preview", json={"text": raw})).json()
    for secret in ("private-marker", "a@example.com", "service.internal", "Private application"):
        assert secret not in preview["text"]
    assert "[[Public file]]" in preview["text"] and "Private file" not in preview["text"]
    assert all(t not in preview["text"] for t in ("omit prose", "Nested file", "Internal notes"))
    source = dict(
        scope_id="real",
        filename="Master resume - 2025.pdf",
        text=preview["text"],
        as_of="2025-04-03",
    )
    assert (await other.post("/api/support/review", json=source)).status_code == 404
    assert (
        await client.post("/api/support/review", json=source | {"text": raw})
    ).status_code == 422

    async def compare():
        result = await client.post("/api/support/review", json=source)
        assert result.status_code == 200, result.text
        return result.json()

    report = await compare()
    assert [i["relation"] for i in report["candidates"]] == ["new", "conflict", "clarify"]
    approval = dict(**source, digest=report["digest"], selected=[0], confirmed=True)
    path = "/api/support/accept"
    assert (await client.post(path, json=approval | {"text": "Changed text"})).status_code == 409
    assert (await client.post(path, json=approval | {"selected": [0, 1]})).status_code == 422
    assert (await compare()) == report
    new = (await client.post(path, json=approval)).json()[0]
    assert new["experience"]["use"] == "private" and new["experience"]["anchor"] == "real"
    assert new["as_of"] == "2025-04-03"
    assert (await compare())["candidates"][0]["relation"] == "duplicate"
    async with factory() as db:
        assert new["id"] not in {c.id for c in await evidence(db, user.id)}
        assert new["id"] not in (await library(db, user.id))[0]
    source.update(filename="review.txt", as_of="2026-03-01")
    report = await compare()
    assert report["candidates"][0]["relation"] == "corroborating"
    linked = (
        await client.post(path, json=approval | source | {"digest": report["digest"]})
    ).json()[0]
    assert linked["id"] == new["id"] and len(linked["experience"]["sources"]) == 2
    assert linked["as_of"] == "2026-03-01"
    for digest, citation in sorted(
        linked["experience"]["sources"].items(), key=lambda pair: pair[1]["as_of"], reverse=True
    ):
        url = f"/api/support/{new['id']}/{digest}"
        assert (await other.delete(url)).status_code == 404
        removed = (await client.delete(url)).json()
        if citation["as_of"] == "2026-03-01":
            assert removed["as_of"] == "2025-04-03" and removed["verified_by_user"]
    assert removed["as_of"] is None
    assert not removed["verified_by_user"] and not provider.called


async def test_nested_and_flat_siblings_are_compared_within_their_role(setup):
    client, *_ = setup

    async def create(text, category="role", kind="bullet", parent=None, context="Studio"):
        result = await client.post(
            "/api/claims",
            json=dict(
                category=category,
                kind=kind,
                claim_text=text,
                employer_or_context=context,
                parent_id=parent,
                verified_by_user=True,
            ),
        )
        assert result.status_code == 201, result.text
        return result.json()["id"]

    role = await create("Designer", kind="heading")
    project = await create("Maps", "project", "heading", role, "Studio · Maps")
    nested = await create(
        "Tested customer workflows", "project", "bullet", project, "Studio · Maps"
    )
    flat = await create("Led 4 engineers on the platform")
    check = await client.post(
        "/api/support/review",
        json=dict(scope_id=flat, filename="staff.md", text="Mentored 2 engineers on the platform"),
    )
    assert check.json()["candidates"][0]["relation"] == "new"
    sibling = await create("Managed 400 accounts")
    for scope, expected in [(role, [nested, None]), (flat, [None, sibling])]:
        report = (
            await client.post(
                "/api/support/review",
                json=dict(
                    scope_id=scope,
                    filename=" notes.md ",
                    text="Tested customer workflows\nManaged 400 accounts\n",
                ),
            )
        ).json()
        assert [c["related"] for c in report["candidates"]] == expected


async def test_support_rechecks_scope_and_never_rewrites_owner_facts(setup):
    client, _, _, _, _ = setup
    source = dict(scope_id="different", filename="work.md", text="Used Rust")
    report = (await client.post("/api/support/review", json=source)).json()
    approval = source | dict(selected=[0], confirmed=True, digest=report["digest"])
    assert (
        await client.post("/api/support/accept", json=approval | {"confirmed": False})
    ).status_code == 409
    await client.patch(
        "/api/claims/different",
        json={"claim_text": "Used Rust for builds", "verified_by_user": True},
    )
    assert (await client.post("/api/support/accept", json=approval)).status_code == 409
    assert (await client.get("/api/claims/different")).json()[
        "claim_text"
    ] == "Used Rust for builds"
