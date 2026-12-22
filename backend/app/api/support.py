"""Local-only supporting material. Persist approved citations, never whole uploads."""

import json
import re
from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, StrictBool, StrictInt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import get_current_user
from app.db.models import ProfileClaim, User
from app.db.session import get_db
from app.resume.constraints import separate_notes
from app.resume.experience import ancestry
from app.resume.grouping import claim_reviews, clean, key
from app.resume.pii import scrub_resume_pii, sha256_text
from app.resume.schemas import ClaimResponse
from app.resume.tailoring import ClaimId, Contract

router = APIRouter(prefix="/api/support", tags=["experience"])


class Material(Contract):
    text: str = Field(min_length=1, max_length=200_000)


class Review(Material):
    scope_id: ClaimId
    filename: str = Field(min_length=1, max_length=255)
    as_of: date | None = None


class Approval(Review):
    digest: str = Field(min_length=64, max_length=64)
    selected: list[StrictInt] = Field(min_length=1, max_length=100)
    confirmed: StrictBool


# Advisory only: proprietary terms, colleagues and customer names need human review.
SENSITIVE = re.compile(
    r"(?i)\b(?:password|passwd|secret|token|authorization|api[_ -]?key|connectionstring)\b"
    r"[\"']?\s*[:=]|\bbearer\s+\S+|\b[\w-]+\.(?:internal|local|corp|lan)\b|"
    r"\b(?:\d{1,3}\.){3}\d{1,3}\b|\b(?:sk-|ghp_|github_pat_|AKIA)[\w-]{12,}"
)


def redact(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    # Preserve only the file references from a project index, never its private prose.
    def index(match):
        direct = re.split(r"(?m)^[ \t]*#{3,}", match[1], maxsplit=1)[0]
        links = re.findall(r"(?m)^[-*] +(\[\[[^\]\n]+\]\])", direct)
        return "## Supporting references\n" + "".join(link + "\n" for link in links)

    text = re.sub(r"(?ims)^## +project library\b[^\n]*\n(.*?)(?=^#{1,2}[ \t]+|\Z)", index, text)
    public, _ = separate_notes(text)
    public = re.sub(r"(?ms)^[ \t]*(?:```|~~~).*?(?:^[ \t]*(?:```|~~~)|\Z)", "", public)
    public = re.sub(
        r"(?s)-----BEGIN [^-]*PRIVATE KEY-----.*?(?:-----END [^-]*PRIVATE KEY-----|\Z)",
        "[REDACTED_KEY]",
        public,
    )
    public = re.sub(r"(?s)<!--.*?(?:-->|\Z)", "", public)
    masked = scrub_resume_pii(public).redacted_text
    return "\n".join(
        "[REDACTED_SENSITIVE]" if SENSITIVE.search(line) else line for line in masked.splitlines()
    ).strip()


@router.post("/preview")
async def preview(body: Material, user: User = Depends(get_current_user)):
    text = redact(body.text)
    return {"text": text, "masked": text.count("[REDACTED_")}


def terms(text):
    return set(re.findall(r"[a-z]{4,}", text.lower())) - {
        "with",
        "using",
        "from",
        "that",
        "into",
        "through",
    }


QUANTITY = re.compile(r"\d+(?:[.,]\d+)*[+%]?")


def classify(text, known, digest):
    exact = [c for c in known if key(c.claim_text) == key(text)]
    if len(exact) == 1 and exact[0].verified_by_user:
        c = exact[0]
        linked = (c.experience or {}).get("sources", {})
        return ("duplicate" if digest in linked else "corroborating"), c
    if exact:
        return "clarify", exact[0]
    words = terms(text)
    numbers = QUANTITY.findall(text)
    shape = QUANTITY.sub("#", key(text))
    for c in known:
        # Compare complete wording, including short verbs like “led”, before blocking metrics.
        prior = QUANTITY.findall(c.claim_text)
        if numbers and prior:
            if shape == QUANTITY.sub("#", key(c.claim_text)) and numbers != prior:
                return "conflict", c
            continue
        other = terms(c.claim_text)
        overlap = words & other
        if overlap and len(overlap) >= 0.65 * len(words | other):
            return "clarify", c
    if re.search(
        r"(?i)\b(?:we|maybe|likely|todo|planned|possibly|should|not|never)\b|^team\b|\?", text
    ):
        return "clarify", None
    return "new", None


async def plan(db, uid, body, lock=False):
    query = select(ProfileClaim).where(ProfileClaim.user_id == uid).order_by(ProfileClaim.id)
    rows = {c.id: c for c in await db.scalars(query.with_for_update() if lock else query)}
    scope = rows.get(body.scope_id)
    if not scope:
        raise HTTPException(404, "Experience not found.")
    if (
        scope.category not in ("role", "project")
        or scope.kind == "stack"
        or not scope.verified_by_user
        or (scope.experience or {}).get("anchor")
        or (
            scope.parent_id
            and (
                scope.kind != "heading"
                or scope.parent_id not in rows
                or not rows[scope.parent_id].verified_by_user
            )
        )
    ):
        raise HTTPException(409, "Choose a confirmed role or project and confirm its headings.")
    if body.text != redact(body.text):
        raise HTTPException(422, "Review the redactions again before comparing.")
    if (
        not body.filename.isprintable()
        or SENSITIVE.search(body.filename)
        or scrub_resume_pii(body.filename).redacted_text != body.filename
    ):
        raise HTTPException(422, "Choose a non-sensitive source label.")
    known = []
    for claim in rows.values():
        if claim.kind in ("heading", "stack"):
            continue
        chain = ancestry(claim, rows)
        if scope in chain or (
            scope.kind != "heading"
            and chain
            and chain[-1].kind != "heading"
            and claim.category == scope.category
            and claim.date_range == scope.date_range
            and claim.employer_or_context == scope.employer_or_context
        ):
            known.append(claim)
    document = sha256_text(body.text)
    citation = sha256_text(json.dumps([body.filename, str(body.as_of), document]))
    candidates = []
    seen = set()
    for raw in body.text.splitlines():
        text = clean(raw)
        if (
            not text
            or len(text) > 4000
            or not text.isprintable()
            or text.startswith(("#", ">", "|"))
            or "[REDACTED_" in text
            or "[[" in text
            or key(text) in seen
        ):
            continue
        seen.add(key(text))
        relation, match = classify(text, known, citation)
        candidates.append(dict(text=text, relation=relation, related=match.id if match else None))
        if len(candidates) > 300:
            raise HTTPException(
                422, "Limit review to 300 distinct lines. Trim the text or split the file."
            )
    # Flag inconsistent quantities even when neither line was previously imported.
    numeric = {}
    for item in candidates:
        text = item["text"]
        if re.search(r"\d", text):
            shape = QUANTITY.sub("#", key(text))
            if shape in numeric:
                for row in (numeric[shape], item):
                    if row["relation"] == "new":
                        row["relation"] = "conflict"
            numeric[shape] = item
    snapshot = [
        (c.id, c.updated_at.isoformat(), c.verified_by_user, c.claim_text) for c in [scope, *known]
    ]
    digest = sha256_text(
        json.dumps([body.filename, str(body.as_of), document, snapshot, candidates])
    )
    return scope, rows, citation, dict(digest=digest, candidates=candidates)


@router.post("/review")
async def review(
    body: Review, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    return (await plan(db, user.id, body))[-1]


def update_freshness(claim, sources):
    if (claim.experience or {}).get("support_only") and claim.provenance != "owner_correction":
        dates = [date.fromisoformat(c["as_of"]) for c in sources.values() if c.get("as_of")]
        claim.as_of = max(dates, default=None)
        if not sources:
            claim.verified_by_user = False
            claim.experience = {**claim.experience, "use": "private"}


@router.post("/accept", response_model=list[ClaimResponse])
async def accept(
    body: Approval, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    scope, rows, citation, report = await plan(db, user.id, body, lock=True)
    if not body.confirmed or body.digest != report["digest"]:
        raise HTTPException(409, "Source or experience changed. Compare again.")
    changed = []
    for i in dict.fromkeys(body.selected):
        if not 0 <= i < len(report["candidates"]):
            raise HTTPException(422, "Invalid selection.")
        item = report["candidates"][i]
        text = item["text"]
        if item["relation"] == "corroborating":
            claim = rows[item["related"]]
        elif item["relation"] == "new":
            claim = ProfileClaim(
                user_id=user.id,
                parent_id=scope.id if scope.kind == "heading" else None,
                category=scope.category,
                employer_or_context=scope.employer_or_context,
                date_range=scope.date_range,
                kind="bullet",
                claim_text=text,
                original_text=text,
                verified_by_user=True,
                provenance="owner",
                experience={"use": "private", "anchor": scope.id, "support_only": True},
                as_of=body.as_of,
            )
            db.add(claim)
        else:
            raise HTTPException(422, "Only new or corroborating evidence can be selected.")
        memory = claim.experience or {}
        sources = dict(memory.get("sources", {}))
        sources[citation] = dict(
            document=sha256_text(body.text),
            filename=body.filename,
            quote=text,
            as_of=str(body.as_of) if body.as_of else None,
            linked_at=datetime.now(UTC).isoformat(),
            scope_id=scope.id,
        )
        claim.experience = {**memory, "sources": sources}
        update_freshness(claim, sources)
        claim.updated_at = datetime.now(UTC)
        changed.append(claim)
    await db.commit()
    return await claim_reviews(db, user.id, changed)


@router.delete("/{claim_id}/{digest}", response_model=ClaimResponse)
async def unlink(
    claim_id: str,
    digest: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    claim = await db.scalar(
        select(ProfileClaim)
        .where(ProfileClaim.user_id == user.id, ProfileClaim.id == claim_id)
        .with_for_update()
    )
    memory = dict(claim.experience or {}) if claim else {}
    sources = dict(memory.get("sources", {}))
    if not sources.pop(digest, None):
        raise HTTPException(404, "Supporting excerpt not found.")
    claim.experience = {**memory, "sources": sources}
    update_freshness(claim, sources)
    claim.updated_at = datetime.now(UTC)
    await db.commit()
    return (await claim_reviews(db, user.id, [claim]))[0]
