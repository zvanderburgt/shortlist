"""Content-addressed dependencies for saved exports. Never copy source notes into a report."""

import json

from app.resume.experience import ancestry, limits
from app.resume.pii import sha256_text
from app.resume.validator import prohibited


def fingerprint(value):
    return sha256_text(json.dumps(value, sort_keys=True, default=str))


def bind_revisions(rows, memory, documents):
    """Include nonprinting anchors and citations. Ignore unrelated interview timestamps."""
    dependencies = {}
    for key, row in rows.items():
        path = []
        for claim in ancestry(memory[key], memory):
            if claim.id not in dependencies:
                meta = claim.experience or {}
                doc = documents.get(str(claim.source_doc_id))
                dependencies[claim.id] = fingerprint(
                    [
                        claim.id,
                        claim.parent_id,
                        claim.category,
                        claim.kind,
                        claim.claim_text,
                        claim.employer_or_context,
                        claim.date_range,
                        claim.provenance,
                        claim.as_of,
                        doc.redacted_sha256 if doc else None,
                        {
                            k: v
                            for k, v in meta.items()
                            if k not in {"answers", "answer_history", "excluded"}
                        },
                    ]
                )
            path.append(dependencies[claim.id])
        row["evidence_revision"] = fingerprint(path)


def same_evidence(old, current):
    # Legacy variants lack a source fingerprint. Continue to recheck originals
    # and permissions on revision, but don't claim their sources are current.
    if old.get("evidence_revision", current["evidence_revision"]) != current["evidence_revision"]:
        return False

    def content(row):
        return [{k: v for k, v in c.items() if k != "updated_at"} for c in row["originals"]]

    return content(old) == content(current)


def status(variant, rows, contacts, memory, banned, scrub_text):
    report = variant.validation_report_json
    plan = variant.tailoring_plan_json
    previous = {row["id"]: row for row in report.get("choices", [])}
    selected = plan.get("selected_claim_ids", [])
    if not selected or not previous:
        return "unknown"
    if any(
        k not in rows or k not in previous or not same_evidence(previous[k], rows[k])
        for k in selected
    ):
        return "stale"
    contact = report.get("contact_source_doc_id")
    if contact and contact not in contacts:
        return "stale"
    if report.get("contact_revision") and report["contact_revision"] != fingerprint(
        contacts.get(contact)
    ):
        return "stale"
    # A newly prohibited phrase may only appear in the edited version.
    for i in [*report.get("automatic_suggestions", []), *report.get("approved_suggestions", [])]:
        item = report["suggestions"][i]
        if item["kind"] == "summary" and any(
            not rows.get(k, {}).get("summary_eligible", True) for k in item["source_ids"]
        ):
            return "stale"
        rules = banned + [
            rule
            for key in item["source_ids"]
            for c in ancestry(memory[key], memory)
            for rule in limits(c)
        ]
        if prohibited(item["text"], rules) or scrub_text(item["text"]) != item["text"]:
            return "stale"
    if any("evidence_revision" not in previous[k] for k in selected):
        return "unknown"
    return "current"
