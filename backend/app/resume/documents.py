"""Owner-scoped editor projections. Generated prose is never an evidence source."""

import re
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import delete, select

from app.db.models import EditorialBlock, ExperienceDocument, ProfileClaim, SourceDocument, User
from app.resume import CLAIM_CONTEXT_LIMIT, dossier
from app.resume.assembly import early_start_confirmed, scrub
from app.resume.experience import ancestry, limits
from app.resume.export import chronology, markdown
from app.resume.grouping import clean
from app.resume.library import LibraryRows, explain_rows, library
from app.resume.revisions import fingerprint
from app.resume.support import fact_key
from app.resume.validator import PhraseDigest, prohibited


def project_context(employer: str, heading: str) -> str:
    context = f"{employer} · {heading}"
    if len(context) > CLAIM_CONTEXT_LIMIT:
        raise HTTPException(
            422,
            f"Keep the employer and project heading within {CLAIM_CONTEXT_LIMIT:,} characters.",
        )
    return context


async def owner_lock(db, uid):
    await db.scalar(select(User.id).where(User.id == uid).with_for_update())


async def claims(db, uid, lock=False):
    query = (
        select(ProfileClaim)
        .where(ProfileClaim.user_id == uid)
        .order_by(ProfileClaim.created_at, ProfileClaim.id)
        .execution_options(populate_existing=True)
    )
    return {c.id: c for c in await db.scalars(query.with_for_update() if lock else query)}


async def receipts(db, uid, states):
    query = (
        select(EditorialBlock)
        .where(EditorialBlock.user_id == uid, EditorialBlock.state.in_(states))
        .order_by(EditorialBlock.created_at, EditorialBlock.id)
    )
    return (await db.scalars(query.execution_options(populate_existing=True))).all()


def stamp(c):
    return fingerprint(
        [
            c.id,
            c.parent_id,
            c.category,
            c.kind,
            c.claim_text,
            c.employer_or_context,
            c.date_range,
            c.source_doc_id,
            c.provenance,
            c.verified_by_user,
            {
                k: v
                for k, v in (c.experience or {}).items()
                if k not in ("answers", "answer_history")
            },
        ]
    )


def dependencies(keys, items):
    return {a.id: stamp(a) for k in keys if k in items for a in ancestry(items[k], items)}


async def fact_history(db, uid, items):
    """Keep immutable receipts without retaining revoked text or contact details."""
    previous = list(await receipts(db, uid, ["revision"]))
    latest = {r.claim_id: r for r in previous}
    for c in items.values():
        digest = stamp(c)
        prior = latest.get(c.id)
        if prior and prior.digest == digest:
            continue
        data = c.experience or {}
        revision = EditorialBlock(
            user_id=uid,
            claim_id=c.id,
            digest=digest,
            state="revision",
            created_at=datetime.now(UTC),
            content=dict(
                predecessor=prior.id if prior else None,
                parent=c.parent_id,
                provenance=c.provenance,
                verified=c.verified_by_user,
                use=data.get("use", "resume"),
                source=str(c.source_doc_id or ""),
                dependencies=dependencies([c.id], items),
            ),
        )
        db.add(revision)
        previous.append(revision)
    return previous


def current(body, items):
    return all(k in items and stamp(items[k]) == v for k, v in body.get("dependencies", {}).items())


def safe(value, names, rules):
    return not (
        scrub(value, names) != value
        or prohibited(value, rules)
        or re.search(r"(?i)\[REDACTED_|[\x00-\x1f\u202a-\u202e\u2066-\u2069]", value)
    )


def reference_allowed(body, key, rows):
    return key in rows and (
        body.get("kind") != "summary" or rows[key].get("summary_eligible", True)
    )


def allowed_wording(record, rows, items, names, banned):
    body = record.content
    ids = body.get("refs", [])
    if (
        not ids
        or not current(body, items)
        or not all(reference_allowed(body, k, rows) for k in ids)
    ):
        return False
    rules = [r for k in ids for a in ancestry(items[k], items) for r in limits(a)]
    return safe(body["text"], names, [*banned, *rules])


async def guidance(db, uid, rows):
    """Only approved, still authorized edits are guidance for the job writer."""
    approved = await receipts(db, uid, ["approved"])
    if not approved:
        return ""
    items = await claims(db, uid)
    _, _, _, names, banned, *_ = await library(db, uid)
    ids = set(dossier.master(rows)[1])
    lines = []
    for rec in approved:
        body = rec.content
        if (
            not body.get("narrative")
            or body["action"] == "remove"
            or not set(body["refs"]) <= ids
            or not allowed_wording(rec, rows, items, names, banned)
        ):
            continue
        lines.append({"text": body["text"], "facts": body["refs"]})
    return (
        "\n\n## Approved writing guidance (context only)\n" + dossier.safe_json(lines)
        if lines
        else ""
    )


def context_key(context):
    return " ".join(context.split()).casefold()


def same_fact(category, kind, text, context, dates, parent):
    return (category, kind, fact_key(text), context_key(context), dates, parent)


def pending_key(b):
    return same_fact(b["category"], b["kind"], b["fact"], b["context"], b["dates"], b["parent"])


def claim_key(c):
    return same_fact(
        c.category, c.kind, c.claim_text, c.employer_or_context, c.date_range, c.parent_id
    )


async def stage(
    db,
    uid,
    blocks,
    *,
    source_doc_id=None,
    notes=None,
    target_id=None,
    restrictions=None,
    editing=False,
    local=False,
):
    """Persist only review candidates and their scoped quotes. No change to published facts."""
    items = await claims(db, uid, True)
    await owner_lock(db, uid)
    target = items.get(target_id)
    if target_id and (not target or target.kind != "heading"):
        raise HTTPException(409, "Select a current job or project heading.")
    doc = None
    if source_doc_id:
        doc = await db.get(SourceDocument, uuid.UUID(str(source_doc_id)), populate_existing=True)
        if not doc or doc.user_id != uid:
            raise HTTPException(409, "The source is no longer available.")
    rules = [
        PhraseDigest.from_phrase(x) if isinstance(x, str) else PhraseDigest(*x)
        for x in restrictions or []
    ]
    old = await receipts(db, uid, ["pending", "rejected", "approved", "merged"])
    # A merged import remembers its destination, but is never evidence for it.
    known = {r.digest: r for r in old if r.state != "merged" or r.claim_id in items}
    # Superseding wording clears its content. The import identity still
    # identifies a corrected fact while its original source remains linked.
    previous = defaultdict(list)
    if not editing:
        # An abandoned or withdrawn import must not hide a surviving match.
        for receipt in reversed(await receipts(db, uid, ["superseded"])):
            previous[receipt.digest].append(receipt.claim_id)
    rejected = {c.id for c in items.values() if (c.experience or {}).get("rejected")}
    rejected.update(r.id for r in old if r.state == "rejected")
    seen = {claim_key(c): c.id for c in items.values()}
    staged_by_id = {r.id: r for r in old if r.state == "pending"}
    for r in staged_by_id.values():
        b = r.content
        if not b["refs"] and not b["reason"]:
            seen.setdefault(pending_key(b), r.id)
    temps = {b.id: uuid.uuid4().hex for b in blocks}
    if len(temps) != len(blocks):
        raise HTTPException(422, "Duplicate draft identifiers.")
    staged = []
    scopes = {}
    submitted = {}
    # Allocate stable local IDs in parent-first order, never trust model-supplied database IDs.
    for b in sorted(
        blocks,
        key=lambda b: (bool(b.source_ids and not editing), b.kind != "heading", bool(b.parent_id)),
    ):
        if editing:
            parent = b.parent_id
            if b.action != "add" and b.id not in items:
                raise HTTPException(409, "A selected detail changed.")
            if parent and parent not in items:
                raise HTTPException(409, "Unknown parent.")
        else:
            parent = temps.get(b.parent_id)
            if b.parent_id and not parent:
                raise HTTPException(422, "Missing parent in proposed experience.")
            if (
                b.kind != "summary"
                and not parent
                and target
                and b.category in {"role", "project", "metric", "skill"}
            ):
                if b.kind == "heading" and target.category == b.category:
                    if clean(b.text).casefold() == clean(target.claim_text).casefold():
                        temps[b.id] = target.id
                        submitted[b.id] = target.id
                        continue
                    raise HTTPException(
                        422, "This file appears to describe a different role or project."
                    )
                parent = target.id
        # Reconstruct inherited scope from this submission even if the stored
        # heading was rejected and its content has been erased.
        meta = items.get(parent)
        scope = scopes.get(b.parent_id)
        if meta:
            scope = (meta.employer_or_context, meta.date_range, meta.category)
        elif parent in staged_by_id:
            heading = staged_by_id[parent].content
            scope = (heading["context"], heading["dates"], heading["category"])
        context, dates, category = b.context or "Experience", b.dates, b.category
        if scope and not editing:
            pc, pd, pt = scope
            if b.kind == "heading":
                context = project_context(pc, b.text)
            else:
                context, dates = pc, pd
                category = pt if b.category != "metric" else b.category
        if b.kind == "summary":
            context, dates = "Summary", None
        if b.kind == "heading":
            scopes[b.id] = (context, dates, category)
        refs = list(b.source_ids) if editing else [temps.get(k, k) for k in b.source_ids]
        if editing and (not refs or not set(refs) <= items.keys()):
            raise HTTPException(422, "An edit has no supporting facts.")
        if not editing and any(k not in temps.values() for k in refs):
            raise HTTPException(422, "An overview has an invalid reference.")
        if rejected.intersection(refs):
            # A generated overview cannot outlive a rejected source.
            rejected.add(temps[b.id])
            continue
        note = {}
        if not editing and re.fullmatch("n[0-9]+", b.source):
            try:
                note = (notes or [])[int(b.source[1:])]
            except IndexError as exc:
                raise HTTPException(422, "Draft has a missing source.") from exc
        source = note.get("kind", "resume" if doc and b.source == "primary" else "owner")
        doc_id = str(doc.id) if doc and b.source == "primary" else None
        if not editing:
            # Approvals replace temporary IDs with claim IDs. Identify imports by
            # their source and submitted scope, keeping live dependencies for
            # authorization and revocation only.
            if any(k not in submitted for k in b.source_ids):
                raise HTTPException(422, "An overview must cite original facts.")
            submitted[b.id] = fingerprint(
                [
                    source,
                    doc.sha256 if doc_id else None,
                    doc.redacted_sha256 if doc_id else note.get("source_hash"),
                    target_id,
                    submitted.get(b.parent_id),
                    [submitted[k] for k in b.source_ids],
                    b.category,
                    b.kind,
                    b.context,
                    b.dates,
                    b.text,
                    b.quote,
                    b.start,
                ]
            )
            digest = fingerprint([submitted[b.id], b.wording or b.text, b.verified, rules])
            if match := known.get(digest):
                temps[b.id] = match.claim_id if match.claim_id in items else match.id
                if match.state == "approved" and match.claim_id and match.claim_id not in items:
                    rejected.add(match.id)
                continue
            if digest in previous:
                if refs and all(k in items for k in refs):
                    # Do not reintroduce obsolete prose after correcting its facts.
                    rejected.add(temps[b.id])
                    continue
                for candidate in previous[digest]:
                    original = items.get(candidate)
                    if not original or (original.experience or {}).get("superseded"):
                        continue
                    memory = original.experience or {}
                    linked = note.get("source_hash") in memory.get("sources", {})
                    if doc_id and original.source_doc_id:
                        prior_doc = await db.get(
                            SourceDocument, original.source_doc_id, populate_existing=True
                        )
                        linked = bool(
                            prior_doc
                            and prior_doc.user_id == uid
                            and prior_doc.redacted_sha256
                            == memory.get("draft_document")
                            == doc.redacted_sha256
                        )
                    if linked:
                        temps[b.id] = original.id
                        break
                if temps[b.id] in items:
                    continue
        prior = b.id if editing and b.action != "add" else None
        record_id = temps[b.id]
        pending = None
        if not editing and not refs:
            key = same_fact(category, b.kind, b.text, context, dates, parent)
            if key in seen:
                temps[b.id] = seen[key]
                # Continuing a local import with Deep can supply better wording for
                # an existing original. It is a proposal, never a duplicate fact.
                existing = items.get(seen[key])
                pending = staged_by_id.get(seen[key])
                if pending and source == "agent_report" and not pending.content["agent"]:
                    pending.content = {**pending.content, "agent": True, "ai": True}
                if local or not b.verified or not b.wording or b.wording == b.text:
                    continue
                if pending:
                    original = pending.content
                    same_source = (
                        doc_id
                        and original["document_id"] == doc_id
                        and original["document_hash"] == doc.redacted_sha256
                    ) or (note and original["source_hash"] == note["source_hash"])
                    if not same_source or original["text"] != b.text or original["reason"]:
                        continue
                elif (
                    existing
                    and existing.verified_by_user
                    and existing.claim_text == b.text
                    and (
                        (
                            doc_id
                            and doc_id == str(existing.source_doc_id)
                            and (existing.experience or {}).get("draft_document")
                            == doc.redacted_sha256
                        )
                        or (
                            note
                            and note["source_hash"]
                            in (existing.experience or {}).get("sources", {})
                        )
                    )
                ):
                    prior, refs = existing.id, [existing.id]
                else:
                    continue
        text = b.wording or b.text
        deps = dependencies([parent, prior, *refs], items)
        ai = (
            editing
            or bool(b.wording and b.wording != b.text)
            or bool(refs)
            or source == "agent_report"
            or (
                not local
                and (clean(b.quote) != clean(b.text) or bool(parent) or b.kind == "heading")
            )
        )
        reason = b.reason if not b.verified else None
        if not b.verified:
            reason = reason or "Check the wording against the source and confirm your correction."
        if any(prohibited(x, rules) for x in (b.text, text, context, dates or "")):
            reason = "Restricted wording. Review the source and correct the text."
        content = dict(
            parent=parent,
            category=category,
            kind=b.kind,
            text=text,
            fact=b.text,
            dates=dates,
            context=context,
            source=source if not editing else "Deep",
            quote=b.quote,
            ai=ai,
            reason=reason,
            agent=source == "agent_report",
            action="replace" if prior and not editing else b.action,
            refs=refs,
            dependencies=deps,
            verified=b.verified,
            rules=rules,
            document_id=doc_id,
            document_hash=doc.redacted_sha256 if doc_id else None,
            file=note.get("filename"),
            start=b.start,
            source_hash=note.get("source_hash"),
            rationale=getattr(b, "rationale", None),
        )
        if pending:
            # Preserve the local identity, excerpt, permissions and child links.
            content = {
                **pending.content,
                "text": text,
                "ai": True,
                "reason": reason,
                "rules": sorted(set(rules) | {PhraseDigest(*x) for x in pending.content["rules"]}),
            }
        if editing:
            digest = fingerprint(
                {k: v for k, v in content.items() if k not in {"rationale", "reason"}}
            )
            if digest in known:
                continue
        if pending:
            known.pop(pending.digest, None)
            pending.content, pending.digest = content, digest
            known[digest] = pending
            continue
        # Match the original submission first. Detachment changes the review
        # state, never the identity of the submitted detail.
        if parent in rejected:
            reason = "Related suggestion was rejected. Check the assignment."
            content.update(parent=None, reason=reason)
        rec = EditorialBlock(
            user_id=uid,
            id=record_id,
            created_at=datetime.now(UTC),
            digest=digest,
            state="pending",
            claim_id=prior,
            content=content,
        )
        db.add(rec)
        staged.append(rec)
        staged_by_id[rec.id] = rec
        known[digest] = rec
        if not editing and not refs and not reason:
            seen[key] = record_id
    await db.flush()
    return staged


def entry(c, disposition):
    data = c.experience or {}
    use = data.get("use", "resume")
    status = "approved"
    reason = None
    if disposition not in {"heading", "citable", "context", "education"}:
        status = "private" if use == "private" else "excluded"
        reason = disposition
    elif disposition == "context":
        reason = "Context only. Confirm individual skills before using them as facts."
    elif disposition == "education":
        reason = "Education is added locally and never sent to Deep."
    if not c.verified_by_user and not (
        data.get("superseded") or data.get("support_only") or data.get("rejected")
    ):
        status = "pending"
    if data.get("disputed"):
        status = "conflict"
    return dict(
        id=c.id,
        parent_id=c.parent_id,
        category=c.category,
        kind=c.kind,
        text=c.claim_text,
        context=c.employer_or_context,
        dates=c.date_range,
        status=status,
        use=use,
        source=c.provenance or "owner",
        quote=c.original_text,
        previous=None,
        ai=c.provenance == "document" and not c.verified_by_user,
        reason=reason,
        agent_report=False,
        action="add",
        claim_id=c.id,
        facts=[c.claim_text],
        history=[],
    )


def proposed(r, previous, facts):
    b = r.content
    use = (
        previous["use"]
        if previous
        else ("resume" if b["refs"] or b["source"] in ("resume", "Deep") else "private")
    )
    return dict(
        id=r.id,
        parent_id=b["parent"],
        category=b["category"],
        kind=b["kind"],
        text=b["text"],
        context=b["context"],
        dates=b["dates"],
        status="conflict" if b["reason"] else "pending",
        use=use,
        source=b["source"],
        quote=b["quote"],
        previous=previous["text"] if previous else None,
        ai=b["ai"],
        reason=b["reason"] or b.get("rationale"),
        agent_report=b["agent"],
        action=b["action"],
        derived=bool(b["refs"]),
        claim_id=r.claim_id,
        facts=facts,
        history=[],
    )


def ordered(entries):
    children = defaultdict(list)
    for e in entries.values():
        parent = e["parent_id"] if e["parent_id"] in entries else None
        children[parent].append(e)

    def order(e):
        return (
            {"summary": 4, "skill": 1, "education": 0}.get(
                e["kind"] if e["kind"] == "summary" else e["category"], 2
            ),
            e["kind"] != "heading",
            chronology({"date_range": e["dates"]}),
        )

    result = []

    def visit(root):
        for child in sorted(children[root], key=order, reverse=True):
            result.append(child)
            visit(child["id"])

    visit(None)
    return result


def project_files(entries):
    """Render a shared block once in every applicable document, with no source metadata."""
    result = {}
    for e in entries:
        key = e["id"]
        label = markdown(e["text"])
        if e["kind"] == "heading":
            label = " · ".join(
                markdown(s)
                for s in (
                    e["context"] if not e["parent_id"] and e["context"] != e["text"] else None,
                    e["text"],
                    e["dates"],
                )
                if s
            )
        scopes = []
        owner = e if e["kind"] == "heading" else result.get(e["parent_id"])
        while owner:
            name = owner["id"]
            safe_id = name if re.fullmatch("[A-Za-z0-9_-]{1,64}", name) else fingerprint(name)
            scopes.append(f"{owner['category']}s/{safe_id}.md")
            owner = result.get(owner["parent_id"])
        if e["kind"] == "heading":
            result[key] = e
        if (
            not scopes
            and e["kind"] != "heading"
            and e["category"] not in ("education", "skill")
            and e["kind"] != "summary"
        ):
            # Older flat records have no role heading.
            label = markdown(e["context"]) + " — " + label
        yield e, label, [*scopes, "master-resume.md"]


def render(entries, channel):
    files = defaultdict(list)
    indexes = defaultdict(list)
    labels = set()
    for e, text, paths in project_files(entries):
        for path in paths:
            depth = len(paths) + 1 if path == "master-resume.md" else paths.index(path) + 1
            if path == "master-resume.md":
                group = (
                    "Overview"
                    if e["kind"] == "summary"
                    else {"education": "Education", "skill": "Skills"}.get(
                        e["category"], "Experience"
                    )
                )
                if group not in labels:
                    files[path].append("## " + group)
                    labels.add(group)
            line = ("#" * depth + " " if e["kind"] == "heading" else "- ") + text
            if channel == "working" and e["status"] != "approved":
                line += " (" + e["status"] + ")"
            files[path].append(line)
            indexes[path].append(
                [
                    e["id"],
                    fingerprint(
                        [
                            e["text"],
                            e["dates"],
                            e["context"],
                            e["facts"],
                            e["parent_id"],
                            e["status"],
                        ]
                    ),
                ]
            )
    if files:
        files["master-resume.md"].insert(0, "# Master résumé")
    return {k: ("\n\n".join(lines) + "\n", indexes[k]) for k, lines in files.items()}


async def persist(db, uid, channel, files):
    previous = await db.scalars(
        select(ExperienceDocument).where(
            ExperienceDocument.user_id == uid, ExperienceDocument.channel == channel
        )
    )
    needed = {path: fingerprint([text, index]) for path, (text, index) in files.items()}
    for old in previous:
        if old.revision == needed.get(old.path):
            old.current = True
            needed.pop(old.path, None)
        elif old.path not in files or any(pair not in files[old.path][1] for pair in old.blocks):
            # Revoked or corrected content must not survive in a historical projection.
            await db.delete(old)
        else:
            old.current = False
    for path, revision in needed.items():
        text, index = files[path]
        db.add(
            ExperienceDocument(
                user_id=uid,
                path=path,
                channel=channel,
                revision=revision,
                markdown=text,
                blocks=index,
                current=True,
            )
        )


@dataclass
class EditorSnapshot:
    rows: LibraryRows
    names: set[str]
    banned: list[str]
    items: dict[str, ProfileClaim]
    sources: dict[str, SourceDocument]
    reasons: dict[str, str]
    locked: bool


async def snapshot(db, uid, *, lock=False):
    """Reuse evidence only within one transaction and one version of the facts."""
    memory, sources, reasons = {}, {}, {}
    rows, _, _, names, banned, *_ = await library(
        db, uid, lock=lock, memory=memory, reasons=reasons, sources=sources if lock else None
    )
    if lock:
        await owner_lock(db, uid)
    items = {c.id: c for c in sorted(memory.values(), key=lambda c: (c.created_at, c.id))}
    return EditorSnapshot(rows, names, banned, items, sources, explain_rows(rows, reasons), lock)


async def workspace(db, uid, *, save=True):
    return await project(db, uid, await snapshot(db, uid, lock=save))


def approval_blockers(body, entries, state):
    """Explain failed reference checks using IDs in this owner's editor, parents first."""
    issues = {}
    for key in body["refs"]:
        if reference_allowed(body, key, state.rows):
            continue
        if key in state.rows:
            issues[key] = (
                "This fact needs its original context or attribution. "
                "Keep it under the role or project and request a new overview."
            )
            continue
        chain = []
        current_id = key
        while current_id and current_id not in chain:
            chain.append(current_id)
            item = state.items.get(current_id)
            anchor = (item.experience or {}).get("anchor") if item else None
            current_id = anchor or entries.get(current_id, {}).get("parent_id")
        for ref in reversed(chain):
            source = entries.get(ref)
            if not source:
                issues[None] = "A source is no longer available. Request a new draft."
            elif source["status"] == "conflict":
                issues[ref] = "Resolve the conflicting details and confirm the correction."
            elif source["status"] == "pending":
                issues[ref] = (
                    "Confirm your contribution and approve for résumés."
                    if source["agent_report"]
                    else "Review and approve for résumés."
                )
            elif source["use"] != "resume":
                issues[ref] = "Résumé use is off. Review the permissions on this entry."
            elif ref == key or source["status"] == "excluded":
                issues[ref] = source["reason"] or "Review the source and résumé permissions."
    return [dict(id=key, reason=reason) for key, reason in issues.items()]


async def project(db, uid, state: EditorSnapshot):
    rows, names, banned = state.rows, state.names, state.banned
    items, reasons, save = state.items, state.reasons, state.locked
    entries = {
        k: entry(c, reasons.get(k, "Check evidence and source selection."))
        for k, c in items.items()
    }
    for key, claim in items.items():
        if (
            claim.kind == "heading"
            and claim.verified_by_user
            and claim.parent_id in items
            and early_start_confirmed(claim, items[claim.parent_id])
        ):
            entries[key]["early_start_confirmed"] = True
    if save:
        revisions = await fact_history(db, uid, items)
        await db.flush()
    else:
        revisions = await receipts(db, uid, ["revision"])
    for revision in revisions:
        if revision.claim_id in entries and revision.content["predecessor"]:
            entries[revision.claim_id]["history"].append(
                "Updated on " + revision.created_at.date().isoformat()
            )
    records = await receipts(db, uid, ["pending", "approved", "superseded"])
    pending = {r.id: r for r in records if r.state == "pending"}
    for rec in records:
        body = rec.content
        target = entries.get(rec.claim_id)
        if rec.state == "superseded":
            if target:
                target["history"].append(
                    "Replaced an earlier version on " + rec.decided_at.date().isoformat()
                )
            continue
        if rec.state == "pending":
            original = [
                items[k].claim_text if k in items else pending[k].content["fact"]
                for k in body["refs"]
                if k in items or k in pending
            ]
            e = proposed(rec, target, original or [body["fact"]])
            if not current(body, items):
                e.update(
                    status="conflict",
                    reason="Evidence changed. Reject this proposal and request a new draft.",
                )
            elif (
                body["reason"]
                and body["category"] != "education"
                and body["action"] in {"add", "replace"}
                and all(key in rows or key in pending for key in body["refs"])
            ):
                e["can_clarify"] = True
            entries[rec.id] = e
        elif rec.state == "approved" and current(body, items):
            if target and body.get("quote"):
                target["quote"] = body["quote"]
                target["source"] = body["source"]
                target["history"].append("Approved on " + rec.decided_at.date().isoformat())
            if not body.get("narrative") or not allowed_wording(rec, rows, items, names, banned):
                continue
            if body["action"] == "remove":
                if target:
                    target["reason"] = (
                        "Removed from the master narrative. Original evidence remains available."
                    )
                    target.update(status="excluded", removed=True)
            elif target:
                target.update(
                    original=items[rec.claim_id].claim_text,
                    text=body["text"],
                    ai=body["ai"],
                    facts=[items[k].claim_text for k in body["refs"]],
                )
                if body["action"] == "move":
                    target["parent_id"] = body["parent"]
            else:
                e = proposed(rec, None, [items[k].claim_text for k in body["refs"]])
                e.update(status="approved", use="resume")
                entries[rec.id] = e
    for key, record in pending.items():
        body = record.content
        if body["refs"] and current(body, items):
            if blockers := approval_blockers(body, entries, state):
                entries[key]["blocking_facts"] = blockers
    blocks = ordered(entries)
    approved = [e for e in blocks if e["status"] == "approved"]
    files = render(approved, "approved")
    if save:
        await persist(db, uid, "approved", files)
        await persist(db, uid, "working", render(blocks, "working"))
        await db.flush()
    revision = fingerprint(
        [blocks, sorted((k, stamp(c)) for k, c in items.items()), rows.master_permissions]
    )
    return dict(
        revision=revision,
        blocks=blocks,
        approved=len(approved),
        pending=sum(e["status"] in {"pending", "conflict"} for e in blocks),
        markdown=files.get("master-resume.md", ("", []))[0],
    )


async def purge_stale(db, uid, *, rebuilding: EditorSnapshot | None = None, withdrawn=None):
    """Purge materialized copies on changes made through classic source controls."""
    if rebuilding is not None:
        items = rebuilding.items
        sources = {k: doc.redacted_sha256 for k, doc in rebuilding.sources.items()}
    else:
        await db.execute(delete(ExperienceDocument).where(ExperienceDocument.user_id == uid))
        items = await claims(db, uid)
        sources = {
            str(k): digest
            for k, digest in await db.execute(
                select(SourceDocument.id, SourceDocument.redacted_sha256).where(
                    SourceDocument.user_id == uid
                )
            )
        }
        await fact_history(db, uid, items)
    records = await receipts(db, uid, ["approved", "pending"])
    invalid = set()
    for rec in records:
        body = rec.content
        if (
            (withdrawn and body.get("source_hash") == withdrawn)
            or not current(body, items)
            or (
                body.get("document_id")
                and sources.get(body["document_id"]) != body["document_hash"]
            )
        ):
            invalid.add(rec.id)
    # A pending overview or nested project may depend on another staged source.
    while invalid:
        before = len(invalid)
        for rec in records:
            if {rec.content.get("parent"), *rec.content.get("refs", [])} & invalid:
                invalid.add(rec.id)
        if len(invalid) == before:
            break
    for rec in records:
        if rec.id in invalid:
            rec.state, rec.content, rec.decided_at = "superseded", {}, datetime.now(UTC)
