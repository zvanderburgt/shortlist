"""Local eligibility followed by optional Fast extraction and shared application scoring."""

import asyncio
import re
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import NamedTuple
from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy import literal, select, update

from app.config import get_settings
from app.db.models import (
    CandidateProfile,
    DiscoveryExtraction,
    DiscoveryRun,
    Job,
    Listing,
    ListingReview,
    ProfileClaim,
    User,
)
from app.jobs import compression, extraction, gaps, handled, local_model, opportunity, related
from app.jobs.commute import commute_fit, office_mode, office_place
from app.jobs.decisions import EVALUATOR_VERSION, evaluate, fingerprint, known_skills
from app.jobs.eligibility import (
    clarification_reasons,
    context_overlap,
    effective_facts,
    occupations,
)
from app.jobs.schemas import ExtractedJob, Facts, ManualJob
from app.jobs.scoring import baseline, geography, hard_rules, salary_fit
from app.llm.connection import resolve
from app.llm.errors import BudgetExceededError, LLMRequestError
from app.llm.ledger import LlmBudgetLedger, discovery_settings, request_limit
from app.llm.openai_compat import OpenAICompatClient
from app.llm.plan import PlanError
from app.resume.experience import evidence as experience_evidence
from app.resume.pii import scrub_resume_pii
from app.resume.schemas import CandidateProfileUpdateRequest, ProfilePreferencesSchema

STOP = set(
    """and the for from into using with that this you your our they have will has was work working
    developed built team teams company managed led delivered created across projects
     experience years skills technical including used
    new designed redacted_email redacted_phone redacted_url redacted_postal_code""".split()
)


def terms(text, *, role=False):
    return {
        t
        for t in re.findall(r"\.?[\w]+(?:[+#]+|(?:\.[\w]+)*)", text.casefold())
        if (len(t) > 2 or t in {"ai", "hr", "it", "ui", "ux", "rn", "c#", "qa", "go", "js", "c++"})
        and (role or t not in STOP)
        and not t[0].isdigit()
    }


def clean(text):
    return scrub_resume_pii(text).redacted_text.strip() if text.strip() else ""


def expand_terms(direct, aliases):
    expanded = direct.copy()
    for name, others in aliases.items():
        group = [name, *others]
        if any(terms(alias) and terms(alias) <= direct for alias in group):
            expanded.update(terms(" ".join(group)))
    return expanded


class RankingContext(NamedTuple):
    preferences: ProfilePreferencesSchema
    adjacent: list[str]
    vocabulary: set[str]
    profile: CandidateProfileUpdateRequest
    version: int
    skills: str
    signature: str
    claims: list[ProfileClaim]


async def profile_inputs(db, owner, *, lock=False):
    stmt = (
        select(CandidateProfile)
        .where(CandidateProfile.user_id == owner)
        .order_by(CandidateProfile.version.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )
    p = await db.scalar(stmt.with_for_update(read=True) if lock else stmt)
    profile = (
        CandidateProfileUpdateRequest(
            preferences=p.preferences_json,
            expanded_roles=p.expanded_roles_json,
            skill_aliases=p.skill_aliases_json,
        )
        if p
        else CandidateProfileUpdateRequest()
    )
    confirmed = await experience_evidence(db, owner, lock=lock)
    signature = fingerprint(
        "qualification-v3",
        profile.model_dump(mode="json"),
        [
            (
                c.id,
                c.claim_text,
                c.category,
                c.employer_or_context,
                c.date_range,
                c.parent_id,
                c.kind,
                (c.experience or {}).get("use", "resume"),
            )
            for c in confirmed
        ],
    )
    return profile, confirmed, p.version if p else 0, signature


async def current(db, owner, ctx):
    _, _, version, signature = await profile_inputs(db, owner, lock=True)
    return (version, signature) == (ctx.version, ctx.signature)


async def context(db, owner):
    profile, confirmed, version, signature = await profile_inputs(db, owner)
    adjacent = profile.expanded_roles.get("adjacent", [])
    adjacent = [s for s in adjacent if isinstance(s, str)] if isinstance(adjacent, list) else []
    texts = [claim.claim_text for claim in confirmed]
    vocabulary = set()
    for claim in texts:
        vocabulary.update(expand_terms(terms(clean(claim)), profile.skill_aliases))
    skills = known_skills(texts, profile.skill_aliases) if profile.preferences.criteria else ""
    return RankingContext(
        profile.preferences,
        adjacent,
        vocabulary,
        profile,
        version,
        skills,
        signature,
        confirmed,
    )


def restore_posting(posting):
    # Already sanitized at ingestion. Restore the date without parsing HTML twice.
    job = ManualJob.model_construct(**posting)
    if isinstance(job.posted_at, str):
        job.posted_at = date.fromisoformat(job.posted_at)
    return job


LOCATION_FILTERS = {"location_conflict", "outside_commute_band", "canada_ineligible"}


def filter_preferences(prefs, adjacent):
    # Do not accidentally block an explicitly selected adjacent occupation.
    roles = [r for r in adjacent if occupations(r)]
    if not roles or not prefs.target_roles:
        return prefs
    return prefs.model_copy(update={"target_roles": [*prefs.target_roles, *roles]})


def practical_factors(job, facts, prefs, metadata):
    # Keep inference local to personalized factors, not the legacy fit scores.
    effective = effective_facts(job, facts, metadata)
    mode = effective.work_mode
    commute = commute_fit(effective, prefs, job)
    location = commute["credit"] if commute else None
    if location is None:
        location = geography(effective, prefs)
    salary = salary_fit(effective, prefs)
    return {
        "remote": 100 * (mode == "remote") if mode else None,
        "location": round(100 * location) if location is not None else None,
        "pay": 100 * salary if salary is not None else None,
    }


def estimate(posting, ctx, today, decision=None, metadata=None):
    prefs, adjacent, vocab, _, version = ctx[:5]
    job = restore_posting(posting)
    title = terms(job.title, role=True)
    gates = filter_preferences(prefs, adjacent)
    if prefs.criteria:
        decision = decision or evaluate(job, prefs.criteria, gates, ctx.skills, today, metadata)
        reasons = []
        if decision["decision"] == "reject":
            reasons = decision["reasons"] or [decision["reason"]]
    else:
        reasons = hard_rules(job, job, gates, today, discovery=True, metadata=metadata)
    role, role_fit = "", 0.0
    growth = None
    for roles, weight in [(prefs.target_roles, 1), (adjacent, 0.8)]:
        for role_name in roles:
            tokens = terms(role_name, role=True)
            if tokens:
                overlap = len(tokens & title) / len(tokens)
                if roles is adjacent:
                    growth = max(growth or 0, round(100 * overlap))
                value = weight * overlap
                if value > role_fit:
                    role, role_fit = role_name, value
    if not prefs.target_roles and not adjacent:
        role_fit = 0.5
    overlap = sorted(vocab & (title | terms(job.description)), key=lambda t: (t not in title, t))
    evidence = min(1, len(overlap) / min(8, len(vocab))) if vocab else 0.5
    location = geography(job, prefs)
    commute = commute_fit(job, prefs, job)
    practical = 1 if location else 0.5
    if commute and commute["credit"] is not None:
        practical = commute["credit"]
    context_fit = context_overlap(job, prefs)
    points = {
        "role": round(45 * role_fit)
        if context_fit is None
        else round(25 * role_fit + 20 * context_fit),
        "evidence": round(35 * evidence),
        "location": round(12 * practical),
        "mode": 8 if job.work_mode and prefs.work_modes else 4,
    }
    return {
        "mode": "provisional",
        "factors": {
            **practical_factors(job, job, prefs, metadata),
            "role": round(100 * points["role"] / 45)
            if prefs.target_roles or adjacent or context_fit is not None
            else None,
            "growth": growth,
        },
        "clarification": [] if reasons else clarification_reasons(job, job, prefs, metadata),
        "rules": sum(points.values()),
        "points": points,
        "role": role,
        "matched": overlap[:8],
        "filters": reasons,
        "location_conflict": bool(LOCATION_FILTERS.intersection(reasons)),
        "profile_version": version,
    }


def feedback_key(value):
    return " ".join(value.casefold().split())


async def dismissal_preferences(db, owner):
    """Collect only explicit ranking choices. Notes never enter scoring or prompts."""
    jobs = select(Job.title, Job.company, Job.dismissal["lower"].as_string()).where(
        Job.user_id == owner, Job.application_state == "dismissed"
    )
    listings = (
        select(
            Listing.posting["title"].as_string(),
            Listing.posting["company"].as_string(),
            ListingReview.dismissal["lower"].as_string(),
        )
        .join(ListingReview, ListingReview.group_id == Listing.group_id)
        .where(
            Listing.user_id == owner,
            ListingReview.user_id == owner,
            ListingReview.state == "dismissed",
        )
    )
    preferences = {"title": set(), "company": set()}
    for title, company, lower in await db.execute(jobs.union_all(listings)):
        if lower:
            preferences[lower].add(feedback_key(title if lower == "title" else company))
    return preferences


@dataclass
class Candidate:
    uid: UUID
    key: str
    values: dict
    ids: list[UUID]
    title: str = ""
    excerpt: str = ""
    first_seen: float = 0
    company: str = ""
    legacy_key: str | None = None


def hold_for_review(values, reasons):
    values["fit_detail"]["clarification"] = reasons
    values.update(
        fit=None,
        decision="watch",
        decision_hash=None,
        decision_detail={
            **(values.get("decision_detail") or {}),
            "decision": "watch",
            "reason": reasons[0],
            "reasons": reasons,
        },
    )


def apply_fast(candidate, posting, metadata, extracted, ctx, today):
    job = restore_posting(posting)
    facts = extraction.merge(extracted, job)
    # A broad remote board tag must not mask an office requirement in the posting.
    facts.work_mode = office_mode(job) or extracted.work_mode or facts.work_mode
    if facts.work_mode in {"hybrid", "onsite"} and extracted.location:
        city, _ = office_place(job.location or "")
        if job.work_mode == "remote" or not city:
            facts.location = extracted.location
    prefs = filter_preferences(ctx.preferences, ctx.adjacent)
    values = candidate.values
    detail = values["fit_detail"]
    if prefs.criteria:
        merged = job.model_copy(update=facts.model_dump(include=set(Facts.model_fields)))
        decision = evaluate(merged, prefs.criteria, prefs, ctx.skills, today, metadata)
        # The stored hash describes the local decision, not extracted conflicts.
        if decision != values["decision_detail"]:
            values.update(
                decision=decision["decision"], decision_detail=decision, decision_hash=None
            )
        reasons = (
            (decision["reasons"] or [decision["reason"]])
            if decision["decision"] == "reject"
            else []
        )
    else:
        # Clear the preflight Watch decision before rechecking extracted facts.
        values.update(decision=None, decision_detail=None, decision_hash=None)
        reasons = hard_rules(job, facts, prefs, today, discovery=True, metadata=metadata)
    detail.update(
        mode="fast",
        clarification=[],
        filters=reasons,
        location_conflict=bool(LOCATION_FILTERS.intersection(reasons)),
    )
    if reasons:
        values["fit"] = -1
        return
    unclear = clarification_reasons(job, facts, prefs, metadata)
    result = baseline(facts, ctx.profile, ctx.claims, posting=job)
    detail.setdefault("factors", {}).update(practical_factors(job, facts, prefs, metadata))
    score = result["qualification"]
    detail["assessment"] = {**result, "score": score}
    if score is None:
        unclear.append("insufficient_requirements")
    if unclear:
        hold_for_review(values, unclear)
    if score is not None:
        values["fit"] = round(score)


async def hydrate(db, owner, candidates, ctx, today):
    """Load cached facts and descriptions in bounded batches before publishing any scores."""
    pending = []
    for start in range(0, len(candidates), 64):
        batch = candidates[start : start + 64]
        facts = dict(
            (
                await db.execute(
                    select(DiscoveryExtraction.input_hash, DiscoveryExtraction.facts).where(
                        DiscoveryExtraction.user_id == owner,
                        DiscoveryExtraction.input_hash.in_(
                            [k for c in batch for k in (c.key, c.legacy_key) if k]
                        ),
                    )
                )
            ).all()
        )
        # Reuse identical v3 postings without relabelling the stored extraction.
        for candidate in batch:
            if candidate.key not in facts and candidate.legacy_key in facts:
                facts[candidate.key] = facts[candidate.legacy_key]
        hits = {c.uid: c for c in batch if c.key in facts}
        if hits:
            for uid, posting, metadata in await db.execute(
                select(Listing.id, Listing.posting, Listing.source_metadata).where(
                    Listing.user_id == owner, Listing.id.in_(hits)
                )
            ):
                candidate = hits[uid]
                apply_fast(
                    candidate,
                    posting,
                    metadata,
                    ExtractedJob.model_validate(facts[candidate.key]),
                    ctx,
                    today,
                )
        pending.extend(c for c in batch if c.key not in facts)
    return pending


def discovery_client(factory, cfg, run_id):
    return OpenAICompatClient(
        discovery_settings(cfg),
        LlmBudgetLedger(factory, cfg, discovery=True, discovery_run_id=run_id),
    )


FAST_BATCH = 8
FAST_TIMEOUT = 120.0
MAX_FAST_TIMEOUT = 180.0
SLICE_SECONDS = 70
MAX_FAILURE_STREAK = 5


def is_fatal_error(exc: Exception) -> bool:
    return (isinstance(exc, LLMRequestError) and exc.status_code in {401, 403, 404}) or (
        isinstance(exc, PlanError) and exc.status_code in {401, 403, 422, 428}
    )


def is_timeout(exc: Exception) -> bool:
    return isinstance(exc, TimeoutError) or (
        isinstance(exc, LLMRequestError) and exc.error_code == "timeout"
    )


async def screen(pending, ctx, config, report, slots):
    roles = {role: 0.8 for role in ctx.adjacent if role.strip()}
    roles.update({role: 1.0 for role in ctx.preferences.target_roles if role.strip()})
    excerpts = 0
    if not roles:
        report["screening_error"] = "no_roles"
    else:
        try:
            best, title_scores, scores, excerpts = await asyncio.to_thread(
                local_model.similarities, roles, pending, rescue=config.rescue, download=True
            )
        except Exception:
            report["screening_error"] = "model_unavailable"
        else:
            role_names = list(roles)
            for item, score in zip(pending, scores, strict=True):
                item.values["fit_detail"].update(
                    similarity=round(float(score), 4),
                    closest_title_role=role_names[best[item.title]],
                    description_boost=bool(score > title_scores[item.title]),
                )

    def priority(item):
        detail = item.values["fit_detail"]
        return (
            bool(detail.get("retry")),
            item.values["decision"] == "watch",
            -(detail["rules"] + 45 * detail["similarity"]),
            -item.first_seen if config.newest else 0,
        )

    # These thresholds only defer automatic requests; no eligibility decision changes.
    minimum = {"broad": -1, "balanced": 0, "strict": 0.35}[config.screening]
    selected = []
    keys = set()
    deferred = {"watch": 0, "similarity": 0, "budget": 0}
    ordered = pending if report.get("screening_error") else sorted(pending, key=priority)
    for item in ordered:
        detail = item.values["fit_detail"]
        if not config.include_watch and item.values["decision"] == "watch":
            detail["deferred_reason"] = "watch"
        elif detail.get("similarity", minimum) < minimum:
            detail["deferred_reason"] = "similarity"
        elif slots is not None and item.key not in keys and len(keys) >= slots:
            report["overflow"] = True
            detail["deferred_reason"] = "budget"
        else:
            keys.add(item.key)
            selected.append(item)
            continue
        detail["deferred"] = True
        deferred[detail["deferred_reason"]] += 1
    report.update(
        deferred_reasons=deferred,
        selected=len(selected),
        deferred=len(pending) - len(selected),
        excerpts=excerpts,
        requests=len(keys),
        top_titles=[c.title for c in selected[:5]],
    )
    return selected


async def enrich(db, owner, candidates, client, model, report, deadline, *, include_watch):
    pairs = [(c, a) for c in candidates if (a := c.values["fit_detail"].get("assessment"))]
    if not pairs:
        return []
    # A cached extraction or a fresh review may still have Watch-only gaps.
    # Look those up locally without adding them to paid skill requests.
    automatic, cached_only = [], []
    for candidate, assessment in pairs:
        decision = candidate.values.get("decision")
        if decision == "watch" and not include_watch:
            cached_only.append(assessment)
        else:
            automatic.append(assessment)
    evidence = await related.resolve(
        db, owner, automatic, client, model, deadline=deadline, report=report
    )
    if cached_only and report.get("fallback") != "stopped":
        evidence.update(await related.resolve(db, owner, cached_only, None, model))
    changed = []
    for candidate, assessment in pairs:
        related.apply(assessment, evidence)
        if any(assessment[g].get("related") for g in related.GROUPS):
            score = assessment["score"] = assessment["qualification"]
            if score is not None:
                candidate.values["fit"] = round(score)
            changed.append(candidate)
    return changed


async def score_pending(
    factory, owner, candidates, ctx, cfg, report, started, today, progress, run_id
):
    client = discovery_client(factory, cfg, run_id)
    skipped = set(progress.get("skipped", [])) | set(progress.get("timeouts", []))
    attempts = 0
    call_timeout = min(max(cfg.llm_timeout_seconds, FAST_TIMEOUT), MAX_FAST_TIMEOUT)
    for index, candidate in enumerate(candidates):
        if attempts >= FAST_BATCH or time.monotonic() - started >= SLICE_SECONDS:
            progress["queue"] = [str(c.uid) for c in candidates[index:]] + progress.get("queue", [])
            break
        if str(candidate.uid) in skipped:
            continue
        if run_id:
            async with factory.begin() as db:
                run = await db.get(DiscoveryRun, run_id, with_for_update=True)
                if not run or run.status != "running" or run.error_code == "stop_requested":
                    report["fallback"] = "stopped"
                    return
                run.report = {
                    **run.report,
                    "ranking": {
                        **report,
                        "elapsed_ms": report.get("elapsed_ms", 0)
                        + round((time.monotonic() - started) * 1000),
                    },
                }
        async with factory() as db:
            row = await db.get(Listing, candidate.uid)
            if (
                not row
                or row.user_id != owner
                or extraction.input_hash(row.posting, cfg.llm_fast_model) != candidate.key
            ):
                continue
            posting, metadata = row.posting, row.source_metadata
            existing = await db.get(DiscoveryExtraction, (owner, candidate.key))
        if existing:
            facts = ExtractedJob.model_validate(existing.facts)
            report["cached"] += 1
        else:
            attempts += 1
            try:
                async with asyncio.timeout(call_timeout + 15):
                    facts = await extraction.extract(
                        restore_posting(posting),
                        owner,
                        client,
                        cfg.llm_fast_model,
                        timeout=call_timeout,
                    )
            except BudgetExceededError as exc:
                if exc.cap_type == "stopped":
                    report["fallback"] = "stopped"
                else:
                    report.update(fallback="budget", cap=exc.cap_type)
                return
            except Exception as exc:
                if isinstance(exc, (LLMRequestError, PlanError)) and exc.status_code == 429:
                    report["fallback"] = "rate_limited"
                    return
                if is_fatal_error(exc):
                    report["fallback"] = "fast_unavailable"
                    return
                detail = candidate.values["fit_detail"]
                detail.pop("queued_run", None)
                detail["retry"] = True
                async with factory.begin() as db:
                    await db.execute(
                        update(Listing)
                        .where(
                            Listing.user_id == owner,
                            Listing.id.in_(candidate.ids),
                            Listing.fit.is_(None),
                        )
                        .values(fit_detail=detail)
                    )
                progress.setdefault("skipped", []).append(str(candidate.uid))
                progress["streak"] = progress.get("streak", 0) + 1
                if progress["streak"] < MAX_FAILURE_STREAK:
                    continue
                report["fallback"] = "repeated_timeouts" if is_timeout(exc) else "fast_unavailable"
                return
            progress["streak"] = 0
            report["computed"] += 1
            async with factory.begin() as db:
                await db.merge(
                    DiscoveryExtraction(
                        user_id=owner, input_hash=candidate.key, facts=facts.model_dump(mode="json")
                    )
                )
        async with factory.begin() as db:
            if not await current(db, owner, ctx):
                report["fallback"] = "profile_changed"
                return
            candidate.values["fit_detail"].pop("queued_run", None)
            candidate.values["fit_detail"].pop("retry", None)
            was_unclear = bool(candidate.values["fit_detail"].get("clarification"))
            apply_fast(candidate, posting, metadata, facts, ctx, today)
            report["clarification"] += int(
                bool(candidate.values["fit_detail"]["clarification"])
            ) - int(was_unclear)
            report["filtered"] += int(candidate.values["fit"] == -1)
            await db.execute(
                update(Listing)
                .where(Listing.user_id == owner, Listing.id.in_(candidate.ids))
                .values(**candidate.values)
            )
        report["pending"] -= 1


async def resume_batch(db, owner, progress, model, ctx, today):
    queue = progress["queue"]
    batch = [UUID(uid) for uid in queue[:FAST_BATCH]]
    progress["queue"] = queue[FAST_BATCH:]
    stmt = (
        ranking_rows(owner)
        .where(Listing.id.in_(batch), Listing.fit.is_(None))
        .add_columns(Listing.fit_detail)
    )
    rows = {row.id: row for row in await db.execute(stmt)}
    copies = {row.group_id: [] for row in rows.values()}
    for uid, group in await db.execute(
        select(Listing.id, Listing.group_id).where(
            Listing.user_id == owner,
            Listing.group_id.in_(copies),
            Listing.fit.is_(None),
            Listing.available(datetime.now(UTC)),
        )
    ):
        copies[group].append(uid)
    candidates = []
    for uid in batch:
        row = rows.get(uid)
        if not row or not row.fit_detail:
            continue
        # A long queue can cross the UTC posting-age cutoff between slices.
        job = restore_posting(row.posting)
        if job.posted_at and (today - job.posted_at).days > 30:
            prefs = filter_preferences(ctx.preferences, ctx.adjacent)
            decision = (
                evaluate(job, prefs.criteria, prefs, ctx.skills, today, row.source_metadata)
                if prefs.criteria
                else None
            )
            detail = estimate(row.posting, ctx, today, decision, row.source_metadata)
            await db.execute(
                update(Listing)
                .where(Listing.user_id == owner, Listing.id.in_(copies[row.group_id]))
                .values(
                    fit=-1,
                    fit_detail=detail,
                    decision="reject" if decision else None,
                    decision_detail=decision,
                    decision_hash=None,
                    evaluated_at=datetime.now(UTC),
                )
            )
            continue
        values = dict(
            fit_detail=row.fit_detail,
            decision_detail=row.decision_detail,
            decision=(row.decision_detail or {}).get("decision"),
        )
        candidates.append(
            Candidate(uid, extraction.input_hash(row.posting, model), values, copies[row.group_id])
        )
    return candidates


def ranking_rows(owner):
    dismissed = select(ListingReview.group_id).where(
        ListingReview.user_id == owner, ListingReview.state == "dismissed"
    )
    return (
        select(
            Listing.id,
            Listing.group_id,
            Listing.posting,
            Listing.source_metadata,
            Listing.decision_hash,
            Listing.decision_detail,
            Listing.evaluated_at,
        )
        .where(
            Listing.user_id == owner,
            Listing.available(datetime.now(UTC)),
            Listing.group_id.not_in(handled.excluded_groups(owner)),
            Listing.group_id.not_in(dismissed),
        )
        .order_by(Listing.misses, Listing.first_seen_at, Listing.id)
    )


def score_key(fit, fit_detail, decision, decision_detail, decision_hash, evaluated_at):
    # Keep only a digest per copy while Fast and opportunity caches hydrate the group.
    return fingerprint(
        fit,
        fit_detail,
        decision,
        decision_detail,
        decision_hash,
        evaluated_at.isoformat() if evaluated_at else None,
    )


async def save_scores(db, previous, groups):
    changes = []
    for ids, values in groups:
        key = score_key(**values) if any(uid in previous for uid in ids) else None
        for uid in ids:
            if key is None or previous.get(uid) != key:
                changes.append(dict(id=uid, **values))
            if len(changes) == 128:
                await db.execute(update(Listing), changes)
                changes.clear()
    if changes:
        await db.execute(update(Listing), changes)


async def rank(
    factory, owner, settings=None, *, unranked_only=False, progress=None, preview=False, run_id=None
):
    started = time.monotonic()
    settings = settings or get_settings()
    async with factory() as db:
        ctx = await context(db, owner)
        user = await db.get(User, owner)
        config = extraction.preferences(user.matching)
        fast = config.mode == "fast" or preview
        if progress is None:
            progress = {}
        manual = progress.get("manual_review")
        opportunities = config.mode == "fast" and config.opportunity_review
        if progress.get("daily_opportunity") and not (opportunities and config.resume_daily):
            return dict(mode=config.mode, fallback="stopped")
        if not opportunities and (manual or progress.get("opportunity_signature")):
            return dict(mode=config.mode, fallback="stopped")
        if fast:
            cfg, problem = resolve(user, settings)
        today = datetime.now(UTC).date()
        queue_signature = fingerprint(
            EVALUATOR_VERSION,
            ctx.signature,
            ctx.version,
            config.model_dump(mode="json"),
            cfg.llm_fast_model if fast else None,
        )
        if progress.get("queue"):
            if progress["signature"] != queue_signature or not fast:
                return dict(mode=config.mode, fallback="profile_changed")
            pending = await resume_batch(db, owner, progress, cfg.llm_fast_model, ctx, today)
            report = progress["stats"].copy()
            # A listing may have been handled, dismissed or expired between slices.
            report["pending"] = (
                len(pending)
                + len(progress["queue"])
                + len(progress.get("skipped", []))
                + report.get("deferred", 0)
            )
            await db.commit()
            return await finish_batch(
                factory, owner, pending, ctx, cfg, problem, report, started, today, progress, run_id
            )
        templates = compression.Templates() if opportunities else None
        candidates = []
        lower = await dismissal_preferences(db, owner)
        stmt = ranking_rows(owner).add_columns(
            Listing.fit_detail,
            Listing.first_seen_at,
            Listing.fit,
            Listing.decision,
            Listing.board_url,
            Listing.description_blocks if opportunities else literal(None),
        )
        sources = {}
        changes_preview = {"newly_filtered": 0, "newly_eligible": 0, "examples": []}
        if manual:
            stmt = stmt.where(
                Listing.group_id
                == select(Listing.group_id)
                .where(Listing.id == UUID(manual), Listing.user_id == owner)
                .scalar_subquery()
            )
        if unranked_only and not opportunities:
            stmt = stmt.where(Listing.fit.is_(None))
        rows = await db.stream(stmt.execution_options(yield_per=64))
        groups = {}
        copies = {}
        previous_scores = {}
        observations = []
        now = datetime.now(UTC)
        today = now.date()
        prefs = filter_preferences(ctx.preferences, ctx.adjacent)
        async for (
            uid,
            group,
            posting,
            metadata,
            prior_hash,
            prior,
            evaluated_at,
            old_detail,
            first_seen,
            old_fit,
            old_decision,
            board_url,
            blocks,
        ) in rows:
            if group not in groups:
                if templates is not None:
                    templates.observe(posting, blocks)
                result = signature = stamp = None
                if prefs.criteria:
                    job = restore_posting(posting)
                    stale = bool(job.posted_at and (today - job.posted_at).days > 30)
                    signature = fingerprint(
                        EVALUATOR_VERSION, ctx.signature, str(uid), posting, metadata, stale
                    )
                    if signature == prior_hash and prior:
                        result, stamp = prior, evaluated_at
                    else:
                        result = evaluate(job, prefs.criteria, prefs, ctx.skills, today, metadata)
                        stamp = now
                    if result["gaps"]:
                        example = {k: posting.get(k) for k in ("title", "company", "url")}
                        observations.append((group, result["gaps"], example))
                detail = estimate(posting, ctx, today, result, metadata)
                source = urlsplit(board_url).hostname or "other"
                counts = sources.setdefault(source, {"checked": 0, "filtered": 0, "held": 0})
                counts["checked"] += 1
                counts["filtered"] += bool(detail["filters"])
                counts["held"] += bool(detail["clarification"])
                if preview and old_fit is not None:
                    if old_fit >= 0 and detail["filters"]:
                        changes_preview["newly_filtered"] += 1
                        if len(changes_preview["examples"]) < 5:
                            changes_preview["examples"].append(
                                {"title": posting["title"], "reason": detail["filters"][0]}
                            )
                    elif old_fit < 0 and not detail["filters"] and not detail["clarification"]:
                        changes_preview["newly_eligible"] += 1
                penalty = 0
                for field, values in lower.items():
                    if values and feedback_key(posting[field]) in values:
                        detail["lowered_for"] = field
                        penalty = 10
                        break
                local = dict(
                    fit=-1 if detail["filters"] else max(0, detail["rules"] - penalty),
                    fit_detail=detail,
                    decision=result["decision"] if result else None,
                    decision_detail=result,
                    decision_hash=signature,
                    evaluated_at=stamp,
                )
                groups[group] = local
                copies[group] = []
                if detail["clarification"]:
                    hold_for_review(local, detail["clarification"])
                if opportunities and not detail["filters"]:
                    local["fit"] = None
                    if not config.include_watch and local["decision"] == "watch":
                        detail.update(deferred=True, deferred_reason="watch")
                    detail["_previous"] = []
                    detail["preference_points"] = (
                        detail["points"]["location"] + detail["points"]["mode"]
                    )
                    candidates.append(
                        Candidate(
                            uid,
                            opportunity.posting_key(posting),
                            local,
                            copies[group],
                            posting["title"],
                            first_seen=first_seen.timestamp(),
                            company=compression.employer(posting["company"]),
                        )
                    )
                elif fast and not detail["filters"]:
                    detail["mode"] = "pending"
                    if (old_detail or {}).get("retry"):
                        detail["retry"] = True
                    local["fit"] = None
                    candidates.append(
                        Candidate(
                            uid,
                            extraction.input_hash(posting, cfg.llm_fast_model),
                            local,
                            copies[group],
                            posting["title"],
                            posting["description"][:600],
                            first_seen.timestamp(),
                            legacy_key=extraction.input_hash(
                                posting, cfg.llm_fast_model, version="v3"
                            ),
                        )
                    )
            # Local scores are final here. Compare each copy separately, since a new
            # duplicate can join a group whose original already has the right score.
            if old_detail is not None and not preview:
                old_values = dict(
                    fit=old_fit,
                    fit_detail=old_detail,
                    decision=old_decision,
                    decision_detail=prior,
                    decision_hash=prior_hash,
                    evaluated_at=evaluated_at,
                )
                if fast:
                    previous_scores[uid] = score_key(**old_values)
                elif groups[group] == old_values:
                    continue
            if opportunities and (old_detail or {}).get("review_key"):
                previous = groups[group]["fit_detail"].get("_previous")
                if previous is not None:
                    previous.append(old_detail)
            copies[group].append(uid)
        if opportunities:
            report = dict(
                count=len(groups),
                sources=sources,
                computed=0,
                filtered=sum(g["fit"] == -1 for g in groups.values()),
                clarification=sum(bool(g["fit_detail"]["clarification"]) for g in groups.values()),
                pending=len(candidates),
                deferred=sum(bool(g["fit_detail"].get("deferred")) for g in groups.values()),
            )
            if not manual:
                report["section_history"] = templates.sections.report()
            if preview:
                return report | dict(
                    mode="preview", comparison=changes_preview, opportunity_preview=True
                )
            if not await current(db, owner, ctx):
                return report | {"fallback": "profile_changed"}
            await save_scores(
                db,
                previous_scores,
                (
                    (ids, groups[g])
                    for g, ids in copies.items()
                    if "_previous" not in groups[g]["fit_detail"]
                ),
            )
            if observations:
                await gaps.observe(db, owner, observations, prefs.criteria, now)
            await db.commit()
            return await opportunity.run(
                factory,
                owner,
                candidates,
                ctx,
                config,
                cfg,
                problem,
                report,
                started,
                progress,
                run_id,
                manual,
                templates,
                previous_scores=previous_scores,
                unranked_only=unranked_only,
            )
        candidates.sort(
            key=lambda c: (
                bool(c.values["fit_detail"].get("retry")),
                c.values["decision"] == "watch",
                -c.values["fit_detail"]["rules"],
            )
        )
        pending = await hydrate(db, owner, candidates, ctx, today)
        report = dict(
            count=len(groups),
            sources=sources,
            mode="preview" if preview else config.mode,
            filtered=sum(group["fit"] == -1 for group in groups.values()),
            clarification=sum(
                bool(group["fit_detail"]["clarification"]) for group in groups.values()
            ),
            computed=0,
            cached=len(candidates) - len(pending),
            pending=len(pending),
        )
        if not config.include_watch and not (config.semantic or preview):
            for item in pending:
                if item.values["decision"] == "watch":
                    item.values["fit_detail"].update(deferred=True, deferred_reason="watch")
            pending = [item for item in pending if item.values["decision"] != "watch"]
            report["deferred"] = report["pending"] - len(pending)
        if (config.semantic or preview) and pending:
            allowance = await LlmBudgetLedger.discovery_allowance(db, owner, cfg, config)
            # Keep previews useful even after today's requests have been exhausted.
            slots = allowance["requests_left"]
            if preview and slots is not None:
                report["today_slots"] = slots
                slots = request_limit(
                    config.daily_requests, discovery_settings(cfg).max_daily_requests
                )
            pending = await screen(pending, ctx, config, report, slots)
            if not preview and slots == 0 and report.get("overflow"):
                report.update(
                    fallback="budget",
                    cap="discovery_requests"
                    if allowance["discovery_left"] == 0
                    else "max_daily_requests",
                )
        if preview:
            report.pop("overflow", None)
            report["comparison"] = changes_preview
            return report
        if fast and config.related_experience and report["cached"]:
            await enrich(
                db,
                owner,
                candidates,
                None
                if problem or report.get("fallback")
                else discovery_client(factory, cfg, run_id),
                cfg.llm_fast_model,
                report,
                started + (SLICE_SECONDS / 2 if pending else SLICE_SECONDS),
                include_watch=config.include_watch,
            )
            if report.get("fallback") == "stopped":
                return report
        report.pop("top_titles", None)
        if run_id and pending and not problem and not report.get("fallback"):
            for candidate in pending:
                candidate.values["fit_detail"]["queued_run"] = str(run_id)
        if groups:
            if not await current(db, owner, ctx):
                return dict(count=0, mode=config.mode, fallback="profile_changed")
            await save_scores(db, previous_scores, ((ids, groups[g]) for g, ids in copies.items()))
            if observations:
                await gaps.observe(db, owner, observations, prefs.criteria, now)
            await db.commit()
    report["rules_ms"] = round((time.monotonic() - started) * 1000)
    if not pending or report.get("fallback"):
        return report | {"elapsed_ms": report["rules_ms"]}
    progress["signature"] = queue_signature
    return await finish_batch(
        factory, owner, pending, ctx, cfg, problem, report, started, today, progress, run_id
    )


async def enrich_completed(factory, owner, candidates, ctx, cfg, report, started, run_id):
    completed = [c for c in candidates if c.values["fit_detail"].get("assessment")]
    if not completed or report.get("fallback") in {"stopped", "profile_changed"}:
        return
    async with factory() as db:
        config = extraction.preferences(
            await db.scalar(select(User.matching).where(User.id == owner))
        )
        if not config.related_experience or config.mode != "fast":
            return
        changed = await enrich(
            db,
            owner,
            completed,
            None if report.get("fallback") else discovery_client(factory, cfg, run_id),
            cfg.llm_fast_model,
            report,
            max(started + SLICE_SECONDS, time.monotonic() + 20),
            include_watch=config.include_watch,
        )
        if report.get("fallback") == "stopped":
            return
        if not await current(db, owner, ctx):
            report["fallback"] = "profile_changed"
            return
        for candidate in changed:
            await db.execute(
                update(Listing)
                .where(Listing.user_id == owner, Listing.id.in_(candidate.ids))
                .values(fit=candidate.values["fit"], fit_detail=candidate.values["fit_detail"])
            )
        await db.commit()


async def finish_batch(
    factory, owner, pending, ctx, cfg, problem, report, started, today, progress, run_id
):
    if problem:
        report["fallback"] = "fast_unavailable"
    else:
        await score_pending(
            factory, owner, pending, ctx, cfg, report, started, today, progress, run_id
        )
        await enrich_completed(factory, owner, pending, ctx, cfg, report, started, run_id)
    report["elapsed_ms"] = report.get("elapsed_ms", 0) + round((time.monotonic() - started) * 1000)
    if progress.get("queue") and not report.get("fallback"):
        progress["stats"] = report.copy()
        report["resume"] = True
    elif progress.get("skipped") or progress.get("timeouts"):
        report.setdefault("fallback", "skipped_jobs")
    return report
