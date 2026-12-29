"""Local-only supporting material. Persist approved citations, never whole uploads."""

import json
import re
from datetime import UTC, date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, StrictBool, StrictInt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import get_current_user
from app.db.models import ProfileClaim, User
from app.db.session import get_db
from app.resume import CLAIM_CONTEXT_LIMIT
from app.resume.constraints import separate_notes
from app.resume.experience import Use, ancestry, evidence, has_support
from app.resume.grouping import claim_reviews, clean, key
from app.resume.library import library
from app.resume.master import commit_experience
from app.resume.pii import scrub_resume_pii, sha256_text
from app.resume.schemas import ClaimResponse
from app.resume.support import (
    LEAD,
    QUANTITY,
    batch_material,
    excluded,
    fact_key,
    identity,
    independent,
    relationship,
    split_material,
    supporting_citations,
)
from app.resume.tailoring import ClaimId, Contract
from app.resume.validator import PhraseDigest, prohibited

router = APIRouter(prefix="/api/support", tags=["experience"])


class Material(Contract):
    text: str = Field(min_length=1, max_length=200_000)
    filename: str = Field(default="", max_length=255)


Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class Project(Contract):
    title: str = Field(min_length=1, max_length=160)
    date_range: str | None = Field(default=None, min_length=1, max_length=100)
    text: str = Field(min_length=1, max_length=200_000)


class Review(Contract):
    text: str = Field(default="", max_length=200_000)
    projects: list[Project] = Field(default_factory=list, max_length=100)
    source_kind: Literal["project_notes", "master_resume", "owner_correction"] = "project_notes"
    source_hash: Digest | None = None
    supersedes: Digest | None = None
    restrictions: list[str] = Field(default_factory=list, max_length=300)

    scope_id: ClaimId
    filename: str = Field(min_length=1, max_length=255)
    as_of: date | None = None


class Approval(Review):
    digest: str = Field(min_length=64, max_length=64)
    selected: list[StrictInt] = Field(min_length=1, max_length=100)
    confirmed: StrictBool
    confirm_projects: StrictBool = False
    independent: StrictBool = False
    use: Use = "private"
    corrected: list[StrictInt] = Field(default_factory=list, max_length=100)


# Advisory only: proprietary terms, colleagues and customer names need human review.
SENSITIVE = re.compile(
    r"(?i)\b(?:password|passwd|secret|token|authorization|api[_ -]?key|connectionstring)\b"
    r"[\"']?\s*[:=]|\bbearer\s+\S+|\b[\w-]+\.(?:internal|local|corp|lan)\b|"
    r"\b(?:\d{1,3}\.){3}\d{1,3}\b|\b(?:sk-|ghp_|github_pat_|AKIA)[\w-]{12,}"
)


def redact(text):
    text, _, _ = split_material(text)

    # Preserve only the file references from a project index, never its private prose.
    def index(match):
        direct = re.split(r"(?m)^[ \t]*#{3,}", match[1], maxsplit=1)[0]
        links = re.findall(r"(?m)^[-*] +(\[\[[^\]\n]+\]\])", direct)
        return "## Supporting references\n" + "".join(link + "\n" for link in links)

    text = re.sub(r"(?ims)^## +project library\b[^\n]*\n(.*?)(?=^#{1,2}[ \t]+|\Z)", index, text)
    public, _ = separate_notes(text)
    masked = scrub_resume_pii(public).redacted_text
    return "\n".join(
        "[REDACTED_SENSITIVE]" if SENSITIVE.search(line) else line for line in masked.splitlines()
    ).strip()


@router.post("/preview")
async def preview(body: Material, user: User = Depends(get_current_user)):
    limits = {"banned_facts": [], "open_questions": []}
    public, hints, blocked = split_material(body.text, limits=limits)
    if blocked or excluded(body.filename):
        public, hints, blocked = "", [], True
        limits = {"banned_facts": [], "open_questions": []}
    text = redact(public)
    mappings = [{k: mask(v) for k, v in hint.items()} for hint in hints]
    facts, details = batch_material(public, text)
    # Keep single-file mapping suggestions unchanged. Only attach typed metadata
    # to explicit references, never all files sharing the same employer.
    links = []
    for hint in mappings:
        if "[REDACTED_" in hint.get("date_range", ""):
            del hint["date_range"]
        metadata = {k: hint.pop(k) for k in ("date_range", "ownership") if k in hint}
        reference = hint.get("reference") or hint.get("project", "")
        if metadata and "[[" in reference:
            links.append({"reference": reference, **metadata})
    return {
        "batch": {
            "facts": [
                line
                for line in facts
                if len(line) <= 4000
                and reviewed(line)
                and not prohibited(line, limits["banned_facts"])
            ],
            "hints": details,
            "links": links,
        },
        "text": text,
        "masked": text.count("[REDACTED_"),
        "mappings": [hint for hint in mappings if hint],
        "source_hash": sha256_text(body.text),
        "blocked": blocked,
        "restrictions": [mask(x) for x in limits["banned_facts"]],
        "questions": len(limits["open_questions"]),
    }


def mask(value):
    if SENSITIVE.search(value):
        return "[REDACTED_SENSITIVE]"
    return scrub_resume_pii(value).redacted_text


def terms(text):
    return set(re.findall(r"[a-z]{4,}", text.lower())) - {
        "with",
        "using",
        "from",
        "that",
        "into",
        "through",
    }


def classify(text, known, digest):
    wording, numbers = fact_key(text)
    exact = [c for c in known if fact_key(c.claim_text) == (wording, numbers)]
    if len(exact) == 1:
        c = exact[0]
        linked = (c.experience or {}).get("sources", {})
        # A legacy citation with different units cannot restore the claim
        # by reusing its document fingerprint and changing the submitted text.
        if digest in linked and numbers and numbers != fact_key(linked[digest]["quote"])[1]:
            return "conflict", c
        if withdrawn(c):
            return "restore", c
        if c.verified_by_user:
            return ("duplicate" if digest in linked else "corroborating"), c
    if exact:
        return "clarify", exact[0]
    shape = QUANTITY.sub("#", wording)
    words = terms(text)
    similar = None
    for c in known:
        # Compare complete wording, including short verbs like “led”, before blocking metrics.
        prior = fact_key(c.claim_text)[1]
        if numbers and prior:
            if shape == QUANTITY.sub("#", key(c.claim_text)) and numbers != prior:
                return "conflict", c
            continue
        other = terms(c.claim_text)
        overlap = words & other
        if not similar and overlap and len(overlap) >= 0.65 * len(words | other):
            similar = c
    if similar:
        return "clarify", similar
    if re.search(
        r"(?i)\b(?:we|maybe|likely|todo|planned|possibly|should|not|never)\b|^team\b|\?", text
    ):
        return "clarify", None
    return "new", None


async def owned_rows(db, uid, lock):
    query = select(ProfileClaim).where(ProfileClaim.user_id == uid).order_by(ProfileClaim.id)
    return {c.id: c for c in await db.scalars(query.with_for_update() if lock else query)}


def reviewed(value):
    return (
        value.isprintable()
        and redact(value) == value
        and not value.startswith(("#", ">", "|"))
        and "[REDACTED_" not in value
        and "[[" not in value
    )


def withdrawn(claim):
    return not has_support(claim)


def project_scope(scope, rows, project):
    context = f"{scope.employer_or_context} · {project.title}"
    if (
        scope.kind != "heading"
        or scope.category != "role"
        or scope.parent_id
        or len(context) > CLAIM_CONTEXT_LIMIT
        or not reviewed(project.title)
        or (project.date_range and not reviewed(project.date_range))
    ):
        raise HTTPException(422, "Choose a confirmed role and check the project name and dates.")
    matches = [
        c
        for c in rows.values()
        if c.parent_id == scope.id
        and c.kind == "heading"
        and key(c.employer_or_context) == key(context)
    ]
    if not matches:
        return None
    item = matches[0]
    if (
        len(matches) != 1
        or (not item.verified_by_user and not withdrawn(item))
        or item.category != "project"
        or item.employer_or_context != context
        or (project.date_range and item.date_range != project.date_range)
        or (item.experience or {}).get("anchor")
    ):
        raise HTTPException(409, "Ambiguous, disputed or unconfirmed project. Check its heading.")
    return item


def compare(text, scope, rows, citation, restrictions, project):
    if text != redact(text):
        raise HTTPException(422, "Review the redactions again before comparing.")
    known = []
    if scope:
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
    candidates = []
    seen = set()
    for raw in text.splitlines():
        line = clean(raw)
        if not line or len(line) > 4000 or not reviewed(line) or fact_key(line) in seen:
            continue
        seen.add(fact_key(line))
        relation, match = classify(line, known, citation)
        if prohibited(line, restrictions):
            relation = "restricted"
        candidates.append(
            dict(
                text=line,
                relation=relation,
                related=match.id if match else None,
                project=project,
            )
        )
        if len(candidates) > 300:
            raise HTTPException(422, "Limit review to 300 distinct lines.")
    numeric = {}
    for item in candidates:
        if re.search(r"\d", item["text"]):
            shape = QUANTITY.sub("#", key(item["text"]))
            if shape in numeric:
                for row in (numeric[shape], item):
                    if row["relation"] == "new":
                        row["relation"] = "conflict"
            numeric[shape] = item
    return candidates


def plan(rows, body):
    scope = rows.get(body.scope_id)
    if not scope:
        raise HTTPException(404, "Experience not found.")
    chain = ancestry(scope, rows)
    if (
        scope.category not in ("role", "project")
        or scope.kind == "stack"
        or (scope.experience or {}).get("anchor")
        or not chain
        or any(not c.verified_by_user or not has_support(c) for c in chain)
        or (
            scope.parent_id
            and (
                scope.kind != "heading"
                or scope.category != "project"
                or len(chain) != 2
                or chain[1].kind != "heading"
                or chain[1].category != "role"
            )
        )
    ):
        raise HTTPException(409, "Choose a confirmed role or project and confirm its headings.")
    if (
        not body.filename.isprintable()
        or mask(body.filename) != body.filename
        or excluded(body.filename)
        or any(marker in body.filename for marker in ("|", "[[", "[REDACTED_"))
    ):
        raise HTTPException(
            422,
            "Choose a safe source label. Applications, postings, drafts "
            "and logs cannot be used as evidence.",
        )
    if len(body.text) + sum(len(p.text) for p in body.projects) > 200_000:
        raise HTTPException(422, "Limit the reviewed text to 200,000 characters.")
    if len({key(p.title) for p in body.projects}) != len(body.projects):
        raise HTTPException(422, "Combine lines for each project under one heading.")
    # The file version is independent of which subset of facts is approved.
    document = body.source_hash or sha256_text(
        body.text
        if not body.projects
        else json.dumps([body.text, [p.model_dump() for p in body.projects]])
    )
    citation = sha256_text(json.dumps([body.filename, str(body.as_of), document]))
    replaced = [
        c.id
        for c in rows.values()
        if body.supersedes and body.supersedes in (c.experience or {}).get("sources", {})
    ]
    if body.supersedes and (not replaced or body.supersedes == citation):
        raise HTTPException(409, "Choose a different, current source version to replace.")
    candidates = compare(body.text, scope, rows, citation, body.restrictions, None)
    projects = []
    for i, p in enumerate(body.projects):
        if any(prohibited(v, body.restrictions) for v in (p.title, p.date_range or "")):
            raise HTTPException(422, "A project heading conflicts with a source restriction.")
        target = project_scope(scope, rows, p)
        projects.append(target)
        candidates.extend(compare(p.text, target, rows, citation, body.restrictions, i))
    if len(candidates) > 300:
        raise HTTPException(422, "Limit review to 300 distinct lines.")
    for item in candidates:
        if item["relation"] == "conflict" and item["related"] in replaced:
            claim = rows[item["related"]]
            metadata = claim.experience or {}
            project = item["project"]
            target = projects[project] if project is not None else scope
            if (
                target
                and claim.verified_by_user
                and metadata.get("support_only")
                and metadata.get("anchor") == target.id
                and len(metadata["sources"]) == 1
                and not independent(claim)
            ):
                item["relation"] = "replace"
    snapshot = [
        (c.id, c.updated_at.isoformat(), c.verified_by_user, identity(c), c.experience)
        for c in rows.values()
    ]
    request = body.model_dump(mode="json", include=set(Review.model_fields))
    digest = sha256_text(json.dumps([request, snapshot, candidates], sort_keys=True))
    report = dict(
        digest=digest,
        candidates=candidates,
        replacing=len(replaced),
        projects=[p.id if p else None for p in projects],
    )
    return scope, rows, citation, document, report


@router.post("/review")
async def review(
    body: Review, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    return plan(await owned_rows(db, user.id, False), body)[-1]


def update_freshness(claim):
    if (claim.experience or {}).get("support_only") and not independent(claim):
        sources = supporting_citations(claim)
        dates = [date.fromisoformat(c["as_of"]) for c in sources if c.get("as_of")]
        claim.as_of = max(dates, default=None)
        if not sources:
            claim.verified_by_user = False
            claim.experience = {**claim.experience, "use": "private"}


def remove_source(claim, digest):
    memory = claim.experience or {}
    sources = dict(memory.get("sources", {}))
    if not sources.pop(digest, None):
        return False
    claim.experience = {**memory, "sources": sources}
    update_freshness(claim)
    claim.updated_at = datetime.now(UTC)
    return True


def link(claim, scope, quote, body, citation, document, ownership=None, *, corrected=False):
    memory = dict(claim.experience or {})
    sources = dict(memory.get("sources", {}))
    if citation not in sources:
        sources[citation] = dict(
            document=document,
            filename=body.filename,
            quote=quote,
            source_kind="owner_correction" if corrected else body.source_kind,
            as_of=str(body.as_of) if body.as_of else None,
            linked_at=datetime.now(UTC).isoformat(),
            scope_id=scope.id,
        )
        if ownership:
            sources[citation]["ownership"] = ownership
    if body.restrictions:
        # Several facts can link the same project to the same source. A later
        # selection must not loosen the rules already approved for that link.
        source = sources[citation]
        rules = {PhraseDigest(*rule) for rule in source.get("restrictions", [])}
        rules.update(PhraseDigest.from_phrase(text) for text in body.restrictions)
        sources[citation] = {**source, "restrictions": sorted(rules)}
    if body.independent and memory.get("support_only"):
        memory["independent"] = identity(claim)
    claim.experience = {**memory, "sources": sources}
    update_freshness(claim)
    claim.updated_at = datetime.now(UTC)


@router.post("/accept", response_model=list[ClaimResponse])
async def accept(
    body: Approval, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    rows = await owned_rows(db, user.id, True)
    changed = await apply_approval(db, user, body, plan(rows, body))
    await commit_experience(db, user.id, withdrawn=body.supersedes)
    return await claim_reviews(db, user.id, list(changed.values()))


async def apply_approval(db, user, body, prepared, ownership=None):
    scope, rows, citation, document, report = prepared
    if not body.confirmed or body.digest != report["digest"]:
        raise HTTPException(409, "Source or experience changed. Compare again.")
    changed = {}
    projects = {}
    new = []
    if not set(body.corrected) <= set(body.selected):
        raise HTTPException(422, "Select each corrected fact.")
    for i in dict.fromkeys(body.selected):
        if not 0 <= i < len(report["candidates"]):
            raise HTTPException(422, "Invalid selection.")
        item = report["candidates"][i]
        text = item["text"]
        target = scope
        index = item["project"]
        if index is not None:
            if not body.confirm_projects:
                raise HTTPException(422, "Confirm each selected project belongs to this role.")
            if index not in projects:
                project = rows.get(report["projects"][index])
                if not project:
                    p = body.projects[index]
                    project = ProfileClaim(
                        user_id=user.id,
                        parent_id=scope.id,
                        category="project",
                        kind="heading",
                        employer_or_context=f"{scope.employer_or_context} · {p.title}",
                        date_range=p.date_range,
                        claim_text=p.title,
                        original_text=p.title,
                        verified_by_user=True,
                        provenance="owner",
                        as_of=body.as_of,
                        experience={"use": body.use, "support_only": True},
                    )
                    db.add(project)
                    await db.flush()
                    project.experience = {
                        **project.experience,
                        "approved_role": relationship(project, scope),
                    }
                elif withdrawn(project):
                    project.verified_by_user = True
                    project.experience = {**project.experience, "use": body.use}
                projects[index] = project
            target = projects[index]
        if item["relation"] in {"corroborating", "restore", "replace"}:
            claim = rows[item["related"]]
            if claim.id in changed:
                raise HTTPException(422, "Choose only one wording for each existing fact.")
            if item["relation"] == "replace":
                if i not in body.corrected:
                    raise HTTPException(422, "Explicitly confirm the disputed correction.")
                claim.original_text = claim.original_text or claim.claim_text
                claim.claim_text = text
                claim.provenance = "owner_correction"
                claim.experience = {
                    k: v
                    for k, v in claim.experience.items()
                    if k not in {"independent", "correction_approval"}
                }
            if item["relation"] in {"restore", "replace"}:
                claim.verified_by_user = True
                claim.experience = {**claim.experience, "use": body.use}
                new.append(claim.id)
        elif item["relation"] == "new":
            claim = ProfileClaim(
                user_id=user.id,
                parent_id=target.id if target.kind == "heading" else None,
                category=target.category,
                employer_or_context=target.employer_or_context,
                date_range=target.date_range,
                kind="bullet",
                claim_text=text,
                original_text=text,
                verified_by_user=True,
                provenance="owner_correction"
                if (i in body.corrected or body.source_kind == "owner_correction")
                else "owner",
                experience={"use": body.use, "anchor": target.id, "support_only": True},
                as_of=body.as_of,
            )
            db.add(claim)
            await db.flush()
            new.append(claim.id)
        else:
            raise HTTPException(422, "Only new or corroborating evidence can be selected.")
        if (target.experience or {}).get("approved_role") and target.id not in changed:
            role = rows[target.parent_id]
            link(target, role, target.claim_text, body, citation, document)
            changed[target.id] = target
        link(
            claim, target, text, body, citation, document, ownership, corrected=i in body.corrected
        )
        changed[claim.id] = claim
    if body.supersedes:
        for claim in rows.values():
            if remove_source(claim, body.supersedes):
                changed[claim.id] = claim
    await db.flush()
    if new and body.use != "private":
        if body.use == "resume":
            allowed, *_ = await library(db, user.id)
        else:
            allowed = {c.id for c in await evidence(db, user.id, body.use)}
        if not all(cid in allowed for cid in new):
            raise HTTPException(
                422,
                "Nothing saved. Check inherited permissions, exclusions, personal details "
                "and source selection for the role and project, or save privately.",
            )
    return changed


@router.delete("/versions/{digest}", response_model=list[ClaimResponse])
async def withdraw(
    digest: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    rows = await owned_rows(db, user.id, True)
    changed = [c for c in rows.values() if remove_source(c, digest)]
    if not changed:
        raise HTTPException(404, "Source version not found.")
    await commit_experience(db, user.id, withdrawn=digest)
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
    if not claim or not remove_source(claim, digest):
        raise HTTPException(404, "Supporting excerpt not found.")
    await commit_experience(db, user.id)
    return (await claim_reviews(db, user.id, [claim]))[0]


class BatchFact(Contract):
    text: str = Field(min_length=1, max_length=4000)
    edited: StrictBool = False
    contribution_confirmed: StrictBool = False


class BatchSource(Contract):
    scope_id: ClaimId
    title: str | None = Field(default=None, min_length=1, max_length=160)
    date_range: str | None = Field(default=None, min_length=1, max_length=100)
    source_hash: Digest
    as_of: date | None = None
    restrictions: list[str] = Field(default_factory=list, max_length=300)
    ownership: Literal["individual", "shared"]
    use: Use = "private"
    facts: list[BatchFact] = Field(min_length=1, max_length=100)

    def review(self):
        text = "\n".join(f.text for f in self.facts)
        if any(not reviewed(f.text) or LEAD.search(f.text) for f in self.facts):
            raise HTTPException(422, "Check for private details, instructions or unresolved leads.")
        # Never use a note's path, title or private mapping as a citation label.
        return Review(
            scope_id=self.scope_id,
            filename="Supporting notes",
            source_hash=self.source_hash,
            as_of=self.as_of,
            restrictions=self.restrictions,
            projects=[Project(title=self.title, date_range=self.date_range, text=text)]
            if self.title
            else [],
            text="" if self.title else text,
        )


class Batch(Contract):
    sources: list[BatchSource] = Field(min_length=1, max_length=20)


class BatchApproval(Batch):
    digest: Digest
    confirmed: StrictBool


SOLE_WORK = re.compile(
    r"(?i)\b(?:sole(?:ly)?|solo|single[- ]?handed(?:ly)?|alone|independently|"
    r"by myself|on my own|unassisted|(?:exclusive|full|100%) ownership|"
    r"only (?:author|developer|contributor|designer|owner|engineer))\b"
)
SHARED_WORK = re.compile(
    r"(?i)\b(?:co[- ](?:designed|authored|developed|led|created|built|wrote|owned)|"
    r"collaborated|partnered|contributed to|helped|assisted|jointly|alongside|as part of)\b"
)


def batch_reviews(rows, sources):
    """Resolve project aliases before applying restrictions down the role tree."""
    headings, restrictions, entries = {}, {}, []
    for source in sources:
        review = source.review()
        scope = rows.get(source.scope_id)
        if not scope:
            raise HTTPException(404, "Experience not found.")
        target = project_scope(scope, rows, review.projects[0]) if source.title else scope
        if not target:
            path = (scope.id, ("new", key(source.title)))
            heading = (source.title, source.date_range, source.use)
            if headings.setdefault(path, heading) != heading:
                raise HTTPException(
                    422, "Match the project title, capitalization, dates and permission."
                )
        else:
            if source.date_range and source.date_range != target.date_range:
                raise HTTPException(
                    422, "Dates differ from the saved heading. Check or update the heading first."
                )
            if target.kind != "heading":
                # Unheaded claims share a comparison scope in compare().
                path = ((target.category, target.employer_or_context, target.date_range),)
            else:
                path = (target.parent_id, target.id) if target.parent_id else (target.id,)
        restrictions.setdefault(path, set()).update(source.restrictions)
        entries.append((path, review))

    for path, review in entries:
        rules = restrictions[path].union(restrictions.get(path[:1], ()))
        if len(rules) > 300:
            raise HTTPException(422, "Limit each role or project to 300 distinct restrictions.")
        review.restrictions = sorted(rules)
    return entries


def compare_peers(entries, sources, reports):
    # Compare every applicable pair against the same snapshot, including a role
    # and its children. A sibling's work is independent even under the same role.
    peers = []
    priority = {"clarify": 1, "duplicate": 2, "conflict": 3, "ownership": 4, "restricted": 5}
    for i, ((path, _), source, report) in enumerate(zip(entries, sources, reports, strict=True)):
        for item in report["candidates"]:
            text = item["text"]
            for j, other_path, other, peer in peers:
                if path != other_path and path != other_path[:1] and other_path != path[:1]:
                    continue
                # Reuse the single-file quantity shape, case-sensitive measurement
                # key and wording overlap checks, including for a future project.
                relation, match = classify(text, [peer], "")
                if not match:
                    continue
                if relation == "corroborating":
                    prior = sources[j]
                    if source.ownership != prior.ownership:
                        raise HTTPException(422, "Resolve conflicting ownership for the same fact.")
                    if source.use != prior.use:
                        raise HTTPException(422, "Choose the same permission for the same fact.")
                    if source.source_hash == prior.source_hash and source.as_of == prior.as_of:
                        relation = "duplicate"
                    elif path != other_path or text != other["text"]:
                        relation = "clarify"
                    else:
                        continue  # Distinct citations for one unambiguous fact.
                for candidate, index in ((item, j), (other, i)):
                    if priority.get(candidate["relation"], 0) < priority[relation]:
                        candidate.update(relation=relation, peer=index)
            peer = ProfileClaim(claim_text=text, verified_by_user=True)
            peers.append((i, path, item, peer))


def batch_plan(rows, body):
    if sum(len(s.facts) for s in body.sources) > 100:
        raise HTTPException(422, "Select up to 100 public facts per batch.")
    if sum(len("\n".join(f.text for f in s.facts)) for s in body.sources) > 200_000:
        raise HTTPException(422, "Limit the batch to 200,000 characters.")
    entries = batch_reviews(rows, body.sources)
    reports = []
    for source, (_, review) in zip(body.sources, entries, strict=True):
        report = plan(rows, review)[-1]
        candidates = report["candidates"]
        if len(candidates) != len(source.facts):
            raise HTTPException(422, "Choose distinct public facts, one per line.")
        for item, fact in zip(candidates, source.facts, strict=True):
            if item["relation"] == "corroborating":
                citations = (rows[item["related"]].experience or {}).get("sources", {})
                if any(
                    c.get("ownership", source.ownership) != source.ownership
                    for c in citations.values()
                ):
                    raise HTTPException(422, "Resolve conflicting ownership for the same fact.")
            if source.ownership == "shared" and item["relation"] != "restricted":
                if SOLE_WORK.search(item["text"]) or SOLE_WORK.search(source.title or ""):
                    item["relation"] = "ownership"
                elif (
                    item["relation"] in {"new", "restore", "corroborating"}
                    and not fact.contribution_confirmed
                    and not SHARED_WORK.search(item["text"])
                ):
                    item["relation"] = "contribution"
        reports.append(report)
    compare_peers(entries, body.sources, reports)
    digest = sha256_text(
        json.dumps([body.model_dump(mode="json", include={"sources"}), reports], sort_keys=True)
    )
    return dict(digest=digest, reports=reports), [review for _, review in entries]


@router.post("/batch/review")
async def review_batch(
    body: Batch, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    return batch_plan(await owned_rows(db, user.id, False), body)[0]


@router.post("/batch/accept", response_model=list[ClaimResponse])
async def accept_batch(
    body: BatchApproval, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    rows = await owned_rows(db, user.id, True)
    batch, reviews = batch_plan(rows, body)
    if not body.confirmed or body.digest != batch["digest"]:
        raise HTTPException(409, "Selections or experience changed. Compare the batch again.")
    if any(
        c["relation"] not in {"new", "restore", "corroborating"}
        for report in batch["reports"]
        for c in report["candidates"]
    ):
        raise HTTPException(422, "Resolve or deselect conflicting or ineligible facts.")
    changed = {}
    for source, report, review in zip(body.sources, batch["reports"], reviews, strict=True):
        # Earlier files may have created the project or already supported this fact.
        prepared = plan(rows, review)
        current = prepared[-1]
        for fact, item, original in zip(
            source.facts, current["candidates"], report["candidates"], strict=True
        ):
            if item == original:
                continue
            if not (
                item["relation"] == "corroborating"
                and item["related"] in changed
                and changed[item["related"]].experience.get("use") == source.use
            ):
                raise HTTPException(422, "Check overlapping facts and permissions across files.")
            # A newly created fact may also have an edited citation later in
            # the batch. Its provenance must not depend on which note came first.
            if original["relation"] == "new" and fact.edited:
                changed[item["related"]].provenance = "owner_correction"
        approval = Approval(
            **review.model_dump(),
            digest=current["digest"],
            selected=list(range(len(source.facts))),
            confirmed=True,
            confirm_projects=True,
            use=source.use,
            corrected=[i for i, fact in enumerate(source.facts) if fact.edited],
        )
        saved = await apply_approval(db, user, approval, prepared, source.ownership)
        changed.update(saved)
        rows.update(saved)
    await commit_experience(db, user.id)
    return await claim_reviews(db, user.id, list(changed.values()))
