"""Publish only explicit decisions on the precise source and wording the owner reviewed."""

import uuid
from collections import defaultdict
from datetime import UTC, datetime
from typing import Literal

from fastapi import HTTPException
from pydantic import Field, StrictBool, model_validator

from app.api.claims import invalidate_approvals, set_verified
from app.api.support import classify
from app.db.models import EditorialBlock, ProfileClaim, new_claim_id
from app.resume import CLAIM_CONTEXT_LIMIT, master
from app.resume import documents as doc
from app.resume.assembly import early_start_confirmed, project_date_issue, project_dates_fit
from app.resume.experience import Use, ancestry, draft_issue, exclusion
from app.resume.grouping import clean, valid_parent
from app.resume.revisions import fingerprint
from app.resume.support import correction_link, identity, relationship
from app.resume.tailoring import ClaimId, Contract
from app.resume.validator import PhraseDigest


class Decision(Contract):
    id: ClaimId
    action: Literal["approve", "reject", "edit", "dispute"]
    use: Use
    attest: StrictBool = False
    edit_fact: StrictBool = False
    confirm_early_start: StrictBool = False
    text: str | None = Field(default=None, min_length=1, max_length=4000)
    context: str | None = Field(default=None, min_length=1, max_length=CLAIM_CONTEXT_LIMIT)
    dates: str | None = Field(default=None, max_length=100)


class Review(Contract):
    revision: str
    decisions: list[Decision] = Field(min_length=1, max_length=5000)
    approve_all: StrictBool = False

    @model_validator(mode="after")
    def check_batch(self):
        if self.approve_all:
            if any(
                d.action != "approve" or d.attest or d.confirm_early_start for d in self.decisions
            ):
                raise ValueError("Review edits and confirmations individually.")
        elif len(self.decisions) > 500:
            raise ValueError("Select up to 500 decisions at a time.")
        return self


def reject(rec):
    rec.state = "rejected"
    rec.content = {}
    rec.decided_at = datetime.now(UTC)


def apply_edit(c, d):
    if not d.attest or not d.text:
        raise HTTPException(422, "Confirm the exact wording of your correction.")
    c.original_text = c.original_text or c.claim_text
    if (
        c.kind == "heading"
        and c.category == "project"
        and not c.parent_id
        and c.employer_or_context == c.claim_text
        and d.context in (None, c.claim_text)
    ):
        c.employer_or_context = d.text
    else:
        c.employer_or_context = d.context or c.employer_or_context
    c.claim_text = d.text
    if "dates" in d.model_fields_set:
        c.date_range = d.dates or None
    c.provenance = "owner_correction"
    invalidate_approvals(c)
    data = {**(c.experience or {}), "use": d.use}
    for k in ("conflict", "disputed"):
        data.pop(k, None)
    c.experience = {**data, "independent": identity(c)}
    c.as_of = datetime.now(UTC).date()


def validate(c, items, decision):
    parent = items.get(c.parent_id)
    if len(c.employer_or_context) > CLAIM_CONTEXT_LIMIT:
        raise HTTPException(
            422, f"Shorten the employer or project context to {CLAIM_CONTEXT_LIMIT:,} characters."
        )
    if c.kind == "heading" and c.category not in ("role", "project"):
        raise HTTPException(422, "Only a job or a project can have a heading.")
    if c.parent_id and (not parent or not valid_parent(c, parent) or not parent.verified_by_user):
        raise HTTPException(409, "Confirm the linked heading, context and dates first.")
    if parent and c.kind == "heading":
        issue = project_date_issue(c.date_range, parent.date_range)
        if issue == "invalid":
            raise HTTPException(422, "Check the project period against the role dates.")
        if issue == "early_start" and not early_start_confirmed(c, parent):
            if not decision.confirm_early_start:
                raise HTTPException(422, "Confirm that this project started before the role.")
            c.experience = {**(c.experience or {}), "early_start": relationship(c, parent)}
    if not ancestry(c, items):
        raise HTTPException(422, "Check the role and project assignment.")


def revise_heading(c, items, now, renamed=False):
    for child in items.values():
        if child.parent_id != c.id:
            continue
        if child.kind == "heading":
            ctx = doc.project_context(c.employer_or_context, child.claim_text)
            dates = child.date_range
        else:
            ctx, dates = c.employer_or_context, c.date_range
        if (
            renamed
            or (ctx, dates) != (child.employer_or_context, child.date_range)
            or (child.kind == "heading" and not project_dates_fit(child, c))
        ):
            child.employer_or_context = ctx
            child.date_range = dates
            child.updated_at = now
            child.verified_by_user = False
            invalidate_approvals(child)
            if child.kind == "heading":
                revise_heading(child, items, now, renamed=True)


def heading_in_excerpt(title, dates, excerpt):
    """A source can put the employer or project dates between title fields."""
    remaining = clean(excerpt)
    if dates and dates not in remaining:
        return False
    for part in title.split(" · "):
        _, match, remaining = remaining.partition(part)
        if not match:
            return False
    return True


def merge_target(matches, items, sources):
    """Only reuse an unambiguous, confirmed original, even for a private import."""
    if len(matches) != 1:
        return None
    original = matches[0]
    if exclusion(original, items, "private"):
        return None
    for parent in ancestry(original, items):
        if draft_issue(parent, sources.get(str(parent.source_doc_id))):
            return None
    return original


def fact(uid, b, d, items, sources):
    parent = items.get(b["parent"])
    if b["parent"] and not parent:
        raise HTTPException(409, "Select the parent heading too or approve it first.")
    source = uuid.UUID(b["document_id"]) if b["document_id"] else None
    meta = {"use": d.use}
    if source:
        meta["draft_document"] = b["document_hash"]
        if b.get("local_source"):
            meta["approved_excerpt"] = True
    c = ProfileClaim(
        id=new_claim_id(),
        user_id=uid,
        source_doc_id=source,
        category=b["category"],
        kind=b["kind"] if b["kind"] != "summary" else "bullet",
        parent_id=b["parent"],
        claim_text=b["fact"],
        original_text=b["fact"],
        employer_or_context=b["context"],
        date_range=b["dates"],
        provenance="owner",
        verified_by_user=True,
        experience=meta,
    )
    if parent and (
        not source
        or source != parent.source_doc_id
        or (parent.experience or {}).get("approved_role")
    ):
        if c.kind == "heading":
            meta["approved_role"] = relationship(c, parent)
        else:
            meta["anchor"] = parent.id
    if b["source_hash"] or b["rules"]:
        digest = b["source_hash"] or b["document_hash"] or fingerprint([b["quote"], b["source"]])
        citation = dict(
            document=digest,
            filename=b["file"] or "Experience",
            quote=b["quote"],
            source_kind=b["source"],
            scope_id=c.parent_id or c.id,
            as_of=None,
            linked_at=datetime.now(UTC).isoformat(),
            restrictions=b["rules"],
        )
        # Heading dates and the employer are separate fields in the editor.
        # Keep the full reviewed excerpt alongside the title used for comparison.
        if c.kind == "heading" and heading_in_excerpt(c.claim_text, c.date_range, b["quote"]):
            citation["excerpt"] = b["quote"]
            citation["quote"] = c.claim_text
        meta["sources"] = {digest: citation}
        if b["source"] in {"project_notes", "agent_report", "master_resume"}:
            meta["support_only"] = True
            meta["correction_links"] = [correction_link(c, citation)]
    if b["agent"]:
        meta["independent"] = identity(c)
    if d.action == "edit":
        apply_edit(c, d)
        if parent and (c.experience or {}).get("approved_role"):
            c.experience = {**c.experience, "approved_role": relationship(c, parent)}
    validate(c, items, d)
    context = doc.context_key(c.employer_or_context)
    peers = [
        a
        for a in items.values()
        if (a.parent_id, a.kind, a.category) == (c.parent_id, c.kind, c.category)
        and doc.context_key(a.employer_or_context) == context
    ]
    key = doc.claim_key(c)
    matches = [a for a in peers if doc.claim_key(a) == key]
    if matches:
        original = merge_target(matches, items, sources)
        if not original:
            raise HTTPException(422, "Review the matching original and its source first.")
        return original
    if classify(c.claim_text, peers, "")[0] == "conflict":
        raise HTTPException(409, "Conflicting measurement. Correct the existing detail first.")
    return c


async def decide(db, uid, review):
    before = await doc.snapshot(db, uid, lock=True)
    view = await doc.project(db, uid, before)
    if view["revision"] != review.revision:
        raise HTTPException(409, "Experience changed. Reload and compare before saving.")
    entries = {e["id"]: e for e in view["blocks"]}
    selected = {d.id: d for d in review.decisions}
    if len(selected) != len(review.decisions) or not selected.keys() <= entries.keys():
        raise HTTPException(409, "Review each current block once.")
    targets = [entries[d.id]["claim_id"] or d.id for d in review.decisions if d.action != "reject"]
    if len(set(targets)) != len(targets):
        raise HTTPException(
            409, "Choose one change per fact and review the alternatives separately."
        )
    if not review.approve_all:
        return await _apply(db, uid, before, entries, selected)

    for d in selected.values():
        entry = entries[d.id]
        if (
            d.use != entry["use"]
            or entry["status"] != "pending"
            or entry["agent_report"]
            or entry["action"] == "remove"
        ):
            raise HTTPException(422, "Review this change individually.")

    # Some checks require the resulting library, including newly approved parents.
    # Roll back each failed attempt and revalidate the remainder under the same lock.
    skipped = {}
    while selected:
        async with db.begin_nested() as attempt:
            invalid = {}
            result = await _apply(db, uid, before, entries, selected, invalid)
            if not invalid:
                return {**result, "skipped": skipped}
            await attempt.rollback()
        skipped.update(invalid)
        for key in invalid:
            del selected[key]
        before = await doc.snapshot(db, uid, lock=True)
    return {**view, "skipped": skipped}


async def _apply(db, uid, before, entries, selected, invalid=None):
    items = before.items
    old = await doc.receipts(db, uid, ["pending", "approved"])
    pending = {r.id: r for r in old if r.state == "pending"}
    narratives = {
        r.claim_id or r.id: r for r in old if r.state == "approved" and r.content.get("narrative")
    }
    now = datetime.now(UTC)
    changed = {}
    corrected = {
        d.id
        for d in selected.values()
        if d.action == "edit" and (d.edit_fact or entries[d.id].get("original") is None)
    }
    promoted = {}
    merged = {}
    resume_permissions = {}
    decisions = []

    def merge(record, existing):
        # Preserve the original source, permissions, wording and review history.
        # Only the import digest and its destination are needed on reimport.
        promoted[record.id] = merged[record.id] = record.claim_id = existing.id
        record.state, record.content, record.decided_at = "merged", {}, now

    def rebind(b):
        parent = promoted.get(b["parent"], b["parent"])
        refs = list(dict.fromkeys(promoted.get(k, k) for k in b["refs"]))
        bound = {**b, "parent": parent, "refs": refs}
        # A linked detail inherits read-only fields. Use the surviving heading's
        # exact spelling, including when both are approved in the same batch.
        if (b["parent"] in merged or b["parent"] in corrected) and parent in items:
            heading = items[parent]
            if b["kind"] == "heading":
                bound["context"] = doc.project_context(heading.employer_or_context, b["fact"])
            elif b["parent"] in corrected:
                bound.update(context=heading.employer_or_context, dates=heading.date_range)
            elif doc.context_key(b["context"]) == doc.context_key(heading.employer_or_context):
                bound["context"] = heading.employer_or_context
        return bound

    # A section can be reviewed in any display order. Resolve headings and
    # original facts before proposals that cite them.
    def order(d):
        e = entries[d.id]
        return (
            bool(d.id in pending and pending[d.id].content["refs"]),
            e["kind"] != "heading",
            bool(e["parent_id"]),
        )

    async def apply_one(d):
        r = pending.get(d.id)
        if entries[d.id].get("removed") and d.action == "approve":
            # Undoing an approved removal is distinct from rejecting a proposal.
            prior = narratives[d.id]
            prior.state, prior.content, prior.decided_at = "superseded", {}, now
            return
        if d.id in narratives and (
            not narratives[d.id].claim_id
            or (
                d.action == "edit" and not d.edit_fact and entries[d.id].get("original") is not None
            )
        ):
            prior = narratives[d.id]
            if d.action == "dispute":
                reject(prior)
                return
            if d.action != "edit" or not d.attest or not d.text:
                raise HTTPException(422, "Confirm the corrected narrative.")
            if d.use != "resume":
                raise HTTPException(422, "Use the original facts to change permissions.")
            r = EditorialBlock(
                id=uuid.uuid4().hex,
                user_id=uid,
                state="pending",
                claim_id=prior.claim_id,
                content=dict(prior.content),
                digest=fingerprint([prior.id, d.text]),
            )
            db.add(r)
            prior.state = "superseded"
            prior.content = {}
        if r and d.action == "reject":
            reject(r)
            return
        if r:
            b = r.content.copy()
            if {b["parent"], *b["refs"]} & corrected:
                raise HTTPException(409, "Save corrections before reviewing dependent wording.")
            if not doc.current(b, items):
                raise HTTPException(409, "The evidence changed. Request a fresh suggestion.")
            if b["agent"] and not d.attest:
                raise HTTPException(422, "Confirm your contribution to this agent report first.")
            if b["document_id"]:
                src = before.sources.get(b["document_id"])
                if not src or src.user_id != uid or src.redacted_sha256 != b["document_hash"]:
                    raise HTTPException(409, "Recheck the current redacted document.")
                if not src.confirmed_at:
                    # Approve only this block. Keep the rest of a local import unconfirmed.
                    b["local_source"] = True
            b = rebind(b)
            if b["reason"] and d.action != "edit":
                raise HTTPException(422, "Resolve the conflicting evidence before approving.")
            if d.action not in ("approve", "edit"):
                raise HTTPException(422, "Reject this suggestion or resolve it manually.")
            if b["refs"]:
                if any(k not in items for k in b["refs"]):
                    raise HTTPException(409, "Approve referenced facts before the overview.")
                if d.action == "edit":
                    if not d.attest or not d.text or b["action"] in ("remove", "move"):
                        raise HTTPException(
                            422, "Confirm a wording change, or edit the original fact."
                        )
                    b["text"] = d.text
                    b.update(source="owner_correction", reason=None, rationale=None, ai=False)
                if d.use != "resume":
                    raise HTTPException(
                        422, "Use the original fact’s permission controls to make this private."
                    )
                b["narrative"] = True
            else:
                c = fact(uid, b, d, items, before.sources)
                if c.id in items:
                    merge(r, c)
                    return
                items[c.id] = c
                db.add(c)
                await db.flush()
                changed[c.id] = d.id
                promoted[r.id] = r.claim_id = c.id
                if d.action == "edit":
                    b.update(text=c.claim_text, fact=c.claim_text, source="owner_correction")
                b.update(refs=[c.id], narrative=b["text"] != c.claim_text)
            b["dependencies"] = doc.dependencies([*b["refs"], b["parent"]], items)
            b["approved_use"] = d.use
            b["attested"] = d.attest
            r.content = b
            r.state = "approved"
            r.decided_at = now
            decisions.append(r)
        else:
            c = items.get(d.id)
            if c is None:
                raise HTTPException(409, "This block has no editable source.")
            if d.action in ("dispute", "reject"):
                if d.action == "reject" and c.verified_by_user:
                    raise HTTPException(422, "Use dispute to suspend an approved fact.")
                c.verified_by_user = False
                flag = "rejected" if d.action == "reject" else "disputed"
                c.experience = {**(c.experience or {}), flag: True}
            else:
                if d.action == "edit":
                    title = c.claim_text
                    if (
                        c.verified_by_user
                        and d.text == title
                        and d.context == c.employer_or_context
                        and d.dates == c.date_range
                        and d.attest
                    ):
                        previous_use = (c.experience or {}).get("use", "resume")
                        previous_stamp = doc.stamp(c)
                        c.experience = {**(c.experience or {}), "use": d.use}
                        if d.use == "resume" and previous_use != "resume":
                            resume_permissions[c.id] = (previous_stamp, doc.stamp(c))
                    else:
                        apply_edit(c, d)
                        if c.kind == "heading":
                            revise_heading(c, items, now, renamed=title != c.claim_text)
                else:
                    c.experience = {**(c.experience or {}), "use": d.use}
                if (c.experience or {}).get("approved_role") and c.parent_id in items:
                    c.experience = {
                        **c.experience,
                        "approved_role": relationship(c, items[c.parent_id]),
                    }
                set_verified(c, True)
                validate(c, items, d)
            c.updated_at = now
            changed[c.id] = d.id
        if r and r.claim_id:
            for previous in old:
                if (
                    previous != r
                    and previous.claim_id == r.claim_id
                    and (
                        previous.state == "approved"
                        or (previous.state == "pending" and previous.id not in selected)
                    )
                ):
                    previous.state = "superseded"
                    previous.decided_at = now
                    previous.content = {}

    def fail(key, error):
        if invalid is None or error.status_code not in (409, 422):
            raise error
        invalid[key] = error.detail

    for d in sorted(selected.values(), key=order):
        try:
            await apply_one(d)
        except HTTPException as error:
            fail(d.id, error)
    if invalid:
        return
    await db.flush()
    after = await doc.snapshot(db, uid, lock=True)
    reasons, rows, items = after.reasons, after.rows, after.items
    names, banned = after.names, after.banned
    for k in changed:
        c = items[k]
        if not c.verified_by_user:
            continue
        if (c.experience or {}).get("use", "resume") == "resume" and reasons.get(k) not in {
            "heading",
            "citable",
            "context",
            "education",
        }:
            fail(
                changed[k],
                HTTPException(422, reasons.get(k, "Review the source and approval settings.")),
            )
    for r in decisions:
        b = r.content
        if not doc.safe(b["text"], names, banned + [PhraseDigest(*x) for x in b["rules"]]):
            fail(r.id, HTTPException(422, "Check personal details and restricted wording."))
        elif (
            b["narrative"]
            and b["approved_use"] == "resume"
            and not doc.allowed_wording(r, rows, items, names, banned)
        ):
            fail(
                r.id,
                HTTPException(
                    422, "The proposed wording requires all supporting facts and permissions."
                ),
            )
    if invalid:
        return
    # Fold repeated children parent-first, leaving new or uncertain details for review.
    by_key = defaultdict(list)
    if merged:
        for c in items.values():
            by_key[doc.claim_key(c)].append(c)
    removed = {k for k, r in pending.items() if r.state == "rejected"}
    remaining = (r for r in pending.values() if r.state == "pending")
    for r in sorted(remaining, key=order):
        b = r.content
        # Granting résumé use leaves the cited wording intact. Keep pending
        # overviews only when the prior dependency stamp matched exactly.
        if b["kind"] == "summary" and resume_permissions:
            grants = {
                key: new
                for key, (prior, new) in resume_permissions.items()
                if b["dependencies"].get(key) == prior
            }
            if grants:
                b = r.content = {**b, "dependencies": {**b["dependencies"], **grants}}
        if not ({b["parent"], *b["refs"]} & (promoted.keys() | removed)) and not (
            b["parent"] in corrected and not b["refs"]
        ):
            continue
        b = rebind(b)
        if removed.intersection(b["refs"]):
            reject(r)
            continue
        if b["parent"] in removed:
            b.update(reason="Related suggestion was rejected. Check the assignment.", parent=None)
        if (
            r.content["parent"] in merged
            and not b["refs"]
            and not b["reason"]
            and not b["agent"]
            and b["fact"] == b["text"]
            and doc.current(b, items)
        ):
            original = merge_target(by_key[doc.pending_key(b)], items, after.sources)
            if original:
                merge(r, original)
                continue
        if {r.content["parent"], *r.content["refs"]} & corrected:
            b.update(reason="A related fact was corrected. Check the wording and assignment.")
        b["dependencies"] = {
            **b["dependencies"],
            **doc.dependencies([b["parent"], *b["refs"]], items),
        }
        r.content = b
    await db.flush()
    await doc.purge_stale(db, uid, rebuilding=after)
    if changed:
        await master.invalidate(db, uid)
    await db.flush()
    result = await doc.project(db, uid, after)
    if merged:
        result["merged"] = merged
    return result
