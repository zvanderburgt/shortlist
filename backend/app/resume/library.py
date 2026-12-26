"""Shared authorization boundary for master resumes and tailored exports."""

from sqlalchemy import select
from sqlalchemy.orm import defer

from app.db.models import CandidateProfile, SourceDocument
from app.resume import dossier, revisions
from app.resume.assembly import eligible
from app.resume.constraints import document_restrictions
from app.resume.experience import ancestry, evidence, limits
from app.resume.export import section
from app.resume.schemas import ContactHeaderSchema
from app.resume.writing import qualified_context, summary_safe


class LibraryRows(dict):
    """Keep master authorization metadata out of individual saved résumé choices."""

    master_permissions: str


async def library(db, uid, *, lock=False, memory=None, reasons=None, sources=None):
    def query(model):
        stmt = select(model).where(model.user_id == uid).execution_options(populate_existing=True)
        return stmt.with_for_update() if lock else stmt

    profile = await db.scalar(
        query(CandidateProfile).order_by(CandidateProfile.version.desc()).limit(1)
    )
    prefs = profile.preferences_json if profile else {}
    documents = {
        str(d.id): d
        for d in await db.scalars(
            query(SourceDocument)
            .options(defer(SourceDocument.raw_text))
            .order_by(SourceDocument.uploaded_at.desc(), SourceDocument.id)
        )
    }
    if sources is not None:
        sources.update(documents)
    names = {
        d.contact_header_json["full_name"]
        for d in documents.values()
        if d.contact_header_json.get("full_name")
    }
    if memory is None:
        memory = {}
    claims = await evidence(
        db, uid, "resume", lock=lock, memory=memory, reasons=reasons, documents=documents
    )
    banned = document_restrictions(documents.values())
    rows = LibraryRows(eligible(claims, documents, prefs, banned, names, reasons=reasons))
    restrictions = {}
    revisions.bind_revisions(rows, memory, documents)
    for key, row in rows.items():
        # Some ownership qualifiers live on nonprinting anchors or citations.
        chain = ancestry(memory[key], memory)
        if section(row) != "education":
            for claim in chain:
                restrictions[claim.id] = (claim.source_doc_id, limits(claim))
        if (
            not summary_safe(row)
            or any(
                source.get("ownership") == "shared"
                for claim in chain
                for source in (claim.experience or {}).get("sources", {}).values()
            )
            or any(qualified_context(c.claim_text) for c in chain[1:])
        ):
            row["summary_eligible"] = False
    allowed = prefs.get("resume_sources")
    rows.master_permissions = revisions.fingerprint(
        [sorted(allowed) if allowed is not None else None, sorted(banned), restrictions]
    )
    contacts = {
        key: d.contact_header_json
        for key, d in documents.items()
        if ContactHeaderSchema.available(d)
    }
    default = prefs.get("resume_contact")
    if default is None:
        default = next((key for key in contacts if allowed is None or key in allowed), None)
    skipped = sum(c.kind != "heading" for c in claims) - len(rows)
    return (
        rows,
        contacts,
        default or None,
        names,
        banned,
        profile.version if profile else 1,
        skipped,
        profile.skill_aliases_json if profile else {},
    )


async def explanations(db, uid) -> dict[str, str]:
    """Owner-only dispositions from the real authorization and serialization paths."""
    reasons = {}
    rows, *_ = await library(db, uid, reasons=reasons)
    return explain_rows(rows, reasons)


def explain_rows(rows, reasons) -> dict[str, str]:
    _, ids = dossier.master(rows)
    citable = set(ids)
    context = dossier.context_ids(rows)
    for cid, row in rows.items():
        if cid in citable:
            reasons[cid] = "citable"
        elif cid in context:
            reasons[cid] = "context"
        elif section(row) == "education":
            reasons[cid] = "education"
        elif section(row) == "stack":
            reasons[cid] = "Orphaned stack. Link it to a project with a citable bullet."
        else:
            reasons[cid] = "Unsupported entry. Check its category and heading."
    return reasons


def authorization(rows, memory, names, banned):
    """Compare inherited restrictions even when a nonprinting anchor changes."""
    return (
        names,
        set(banned),
        {k: tuple(rule for c in ancestry(memory[k], memory) for rule in limits(c)) for k in rows},
    )
