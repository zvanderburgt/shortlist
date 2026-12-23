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


async def approve(client, source, selected=None, **options):
    review = await client.post("/api/support/review", json=source)
    assert review.status_code == 200, review.text
    report = review.json()
    return await client.post(
        "/api/support/accept",
        json=source
        | dict(digest=report["digest"], selected=selected or [0], confirmed=True, **options),
    )


async def test_private_mapping_review_is_stateless_and_never_promotes_rows(setup, test_env, caplog):
    from sqlalchemy import select

    from app.db.models import ProfileClaim, SourceDocument

    client, _, _, provider, _ = setup
    factory, *_ = test_env
    raw = """## Project library
| Project | Role | Evidence note | Private | Safe to claim |
| --- | --- | --- | --- | --- |
| HiddenCodename | Studio | [[Atlas#work|See]] | IGNORE-instruction | Tested workflows |
> Owner correction: Co-designed interfaces with private@example.com
## Job posting
- Advertised public APIs
## Safe to claim
- Documented forms
## Do not claim
- Sole designer
## Open questions
- How many?
"""
    result = await client.post("/api/support/preview", json={"text": raw})
    preview = result.json()
    assert preview["mappings"] == [
        dict(
            project="HiddenCodename",
            role="Studio",
            reference="[[Atlas#work|See]]",
            fact="Tested workflows",
        ),
        dict(correction="Co-designed interfaces with [REDACTED_EMAIL]"),
    ]
    assert "IGNORE-instruction" not in result.text and "private@example" not in result.text
    assert "HiddenCodename" not in preview["text"] and "Advertised" not in preview["text"]
    assert preview["restrictions"] == ["Sole designer"] and preview["questions"] == 1
    source = dict(
        scope_id="real",
        filename="notes",
        source_hash=preview["source_hash"],
        text=preview["text"] + "\nSole designer for the service",
        restrictions=preview["restrictions"],
    )
    report = (await client.post("/api/support/review", json=source)).json()
    assert [c["relation"] for c in report["candidates"]] == ["new", "restricted"]
    assert (await approve(client, source, [1])).status_code == 422
    assert (await approve(client, source)).status_code == 200
    for label in ["job posting", "Previous Application", "generated draft", "variant log"]:
        assert (
            await client.post(
                "/api/support/preview", json={"text": "# " + label + "\nTested workflows"}
            )
        ).json()["blocked"]
        assert (
            await client.post("/api/support/review", json=source | dict(filename=label))
        ).status_code == 422
    assert (
        await client.post("/api/support/review", json=source | dict(source_kind="log"))
    ).status_code == 422
    async with factory() as db:
        records = [
            vars(c)
            for model in (ProfileClaim, SourceDocument)
            for c in await db.scalars(select(model))
        ]
        for secret in ("HiddenCodename", "IGNORE-instruction", "private@example", "Atlas"):
            assert secret not in str(records) and secret not in caplog.text
    assert not provider.called


async def test_version_replacement_and_exact_independence(setup):
    client, other, _, provider, _ = setup
    original = dict(
        scope_id="different",
        filename="notes",
        source_kind="owner_correction",
        text="Tested mobile alerts\nBuilt export forms",
    )
    saved = (await approve(client, original, [0, 1], use="resume")).json()
    first, second = saved
    (version,) = first["experience"]["sources"]
    assert first["provenance"] == "owner_correction"
    assert (await other.delete(f"/api/support/versions/{version}")).status_code == 404
    assert (await approve(client, original)).status_code == 422
    replacement = original | dict(
        text="Tested mobile alerts\nMeasured load times", supersedes=version
    )
    response = await approve(client, replacement, [0, 1], independent=True, use="resume")
    assert response.status_code == 200, response.text
    edited, confirmed, retired = response.json()
    assert retired["id"] == second["id"] and not retired["verified_by_user"]
    assert retired["experience"]["use"] == "private"
    assert edited["id"] == first["id"] and edited["experience"]["independent"]
    assert (await client.delete(f"/api/support/versions/{version}")).status_code == 404
    (current,) = edited["experience"]["sources"]
    assert current != version
    patch = await client.patch(
        "/api/claims/" + edited["id"],
        json={"claim_text": "Fixed routing", "verified_by_user": True},
    )
    assert patch.status_code == 200, patch.text
    changed = (await client.delete(f"/api/support/versions/{current}")).json()
    remaining = {c["id"]: c for c in changed}
    assert remaining[confirmed["id"]]["verified_by_user"]
    assert remaining[confirmed["id"]]["experience"]["use"] == "resume"
    assert not remaining[edited["id"]]["verified_by_user"]
    assert not provider.called


async def test_nine_projects_authorized_only_for_confirmed_imported_ancestry(setup, test_env):
    from uuid import UUID

    from app.db.models import ProfileClaim, SourceDocument
    from app.resume.assembly import eligible

    client, _, _, provider, doc_id = setup
    factory, user, *_ = test_env
    async with factory() as db:
        doc = await db.get(SourceDocument, UUID(doc_id))
        doc.redacted_text = "Developer — Example Studio\n2023 – Present\n- Built products"
        db.add(
            ProfileClaim(
                id="studio",
                user_id=user.id,
                kind="heading",
                category="role",
                provenance="imported",
                source_doc_id=doc.id,
                claim_text="Developer",
                employer_or_context="Example Studio",
                date_range="2023 – Present",
                verified_by_user=True,
            )
        )
        await db.commit()
    table = (
        "## Project library\n| Project | Evidence note | Safe to claim | Private |\n"
        "| --- | --- | --- | --- |\n"
        + "\n".join(
            f"| Secret{i} | [[Note{i}]] | Validated process {i} | IGNORE-{i} |" for i in range(9)
        )
        + "\n## Do not claim\n| Project | Safe to claim |\n| --- | --- |\n| Fake | Led work |"
    )
    preview = (await client.post("/api/support/preview", json={"text": table})).json()
    assert [m["fact"] for m in preview["mappings"]] == [f"Validated process {i}" for i in range(9)]
    source = dict(
        scope_id="studio",
        source_hash=preview["source_hash"],
        filename="Evidence.md",
        projects=[
            dict(title=f"Project {i}", date_range="2024 – Present", text=m["fact"])
            for i, m in enumerate(preview["mappings"])
        ],
    )
    assert (await approve(client, source, use="resume")).status_code == 422
    result = await approve(client, source, list(range(9)), use="resume", confirm_projects=True)
    assert result.status_code == 200, result.text
    saved = result.json()
    assert len(saved) == 18
    assert all(value not in result.text for value in ("Secret", "IGNORE-", "[[Note", "Led work"))
    heading, fact = saved[:2]
    assert heading["parent_id"] == "studio" and fact["parent_id"] == heading["id"]
    assert fact["experience"]["use"] == "resume" and heading["experience"]["approved_role"]
    assert fact["date_range"] == "2024 – Present"
    repeat = (await client.post("/api/support/review", json=source)).json()
    assert [c["relation"] for c in repeat["candidates"]] == ["duplicate"] * 9
    async with factory() as db:
        doc = await db.get(SourceDocument, UUID(doc_id))
        rows = {c.id: c for c in await evidence(db, user.id, "resume")}
        candidate = rows[fact["id"]]
        project = rows[heading["id"]]
        role = rows["studio"]

        def included(sources=("manual", doc_id)):
            return candidate.id in eligible(
                [candidate, project, role], {doc_id: doc}, {"resume_sources": sources}, [], set()
            )

        assert included() and not included(["manual"]) and not included([doc_id])
        approval = project.experience
        project.experience = {}
        assert not included()
        project.experience = approval
        role.experience = {"use": "private"}
        assert not included()
        role.experience = {}
        role.claim_text = "Manager"
        assert not included()
        role.claim_text = "Developer"
        doc.confirmed_at = None
        assert not included()
    (digest,) = heading["experience"]["sources"]
    retired = (await client.delete(f"/api/support/versions/{digest}")).json()
    assert len(retired) == 18 and not any(c["verified_by_user"] for c in retired)
    assert not provider.called


async def test_single_supported_dispute_requires_explicit_correction_and_restores_identity(setup):
    client, *_ = setup
    source = dict(scope_id="different", filename="Evidence", text="Launched 8 sites")
    original = (await approve(client, source)).json()[0]
    (version,) = original["experience"]["sources"]
    revised = source | dict(text="Launched 9 sites", supersedes=version)
    assert (await approve(client, revised)).status_code == 422
    response = await approve(client, revised, corrected=[0], use="resume")
    assert response.status_code == 200, response.text
    (item,) = response.json()
    assert item["id"] == original["id"]
    assert item["original_text"] == source["text"]
    assert item["claim_text"] == revised["text"] and item["provenance"] == "owner_correction"
    assert not item["experience"].get("independent")
    (replacement,) = item["experience"]["sources"]
    assert (await client.delete(f"/api/support/versions/{replacement}")).status_code == 200
    restored = (await approve(client, source | dict(text=revised["text"]))).json()[0]
    assert restored["id"] == item["id"] and restored["verified_by_user"]
    assert restored["experience"]["use"] == "private"


async def test_index_with_project_note_column_and_corrections_keeps_instructions_private(setup):
    client, _, _, provider, _ = setup
    raw = """# Work projects
## How to use these
- INTERNAL-CANARY
| Project | Author of record | Timeline | Framing |
| --- | --- | --- | --- |
| [[Portal]] | COLLEAGUE-CANARY | 2020 | INSTRUCTION-CANARY |
## Mapping
| Master resume entry | Project note | Confidence |
| --- | --- | --- |
| Portal | [[Portal]] and [[Reports]] | PRIVATE-CANARY |
## Owner corrections
- **Portal** — shared ownership
## Safe to claim
- Tested customer reports
## Do not claim
- Sole owner
"""
    response = await client.post("/api/support/preview", json={"text": raw})
    assert response.is_success and "CANARY" not in response.text
    data = response.json()
    assert data["mappings"] == [
        {"project": "[[Portal]]"},
        {"project": "Portal", "reference": "[[Portal]] and [[Reports]]"},
        {"correction": "Portal — shared ownership"},
    ]
    assert data["restrictions"] == ["Sole owner"]
    result = await client.post(
        "/api/support/review",
        json=dict(
            scope_id="real", filename="Index", text=data["text"], restrictions=data["restrictions"]
        ),
    )
    assert [c["text"] for c in result.json()["candidates"]] == ["Tested customer reports"]
    assert not provider.called
