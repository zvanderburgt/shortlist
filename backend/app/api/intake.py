"""Resume paste intake, deterministic PII scrub preview, confirmation, and claim extraction."""

from __future__ import annotations

import asyncio
import hmac
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import NamedTuple

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import ValidationError
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import get_db_session_factory, get_llm_client
from app.auth.deps import get_current_user
from app.config import Settings
from app.db.models import ProfileClaim, SourceDocument, User, new_claim_id
from app.db.session import get_db
from app.llm.connection import configured
from app.llm.errors import BudgetExceededError, LLMRequestError, StructuredOutputError
from app.llm.openai_compat import OpenAICompatClient, StructuredCompletionResult
from app.llm.pricing import is_go
from app.prompts.loader import load_prompt
from app.resume.constraints import separate_notes
from app.resume.grouping import (
    ResumeIndex,
    claim_reviews,
    intake_lines,
    key,
    master_experience,
    narrative_reference,
    valid_parent,
)
from app.resume.master import commit_experience
from app.resume.pii import scrub_resume_pii, sha256_text
from app.resume.schemas import (
    ClaimResponse,
    ConfirmRedactionRequest,
    ConfirmRedactionResponse,
    ContactHeaderSchema,
    ExtractClaimsRequest,
    ExtractClaimsResponse,
    ExtractedClaimsPayload,
    LlmUsageSummary,
    ScrubPreviewRequest,
    ScrubPreviewResponse,
    SourceDocumentSummary,
    UpdateRedactionRequest,
)

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/intake", tags=["intake"])


def _doc_to_preview_response(
    doc: SourceDocument,
    *,
    redaction_counts: dict[str, int] | None = None,
    warnings: list[str] | None = None,
) -> ScrubPreviewResponse:
    audit = (doc.constraints_json or {}).get("intake", {})
    return ScrubPreviewResponse(
        intake_lines=audit["lines"] if audit.get("digest") == doc.redacted_sha256 else {},
        source_doc_id=doc.id,
        filename=doc.filename,
        raw_sha256=doc.sha256,
        redacted_text=doc.redacted_text,
        redacted_sha256=doc.redacted_sha256,
        contact_header=ContactHeaderSchema.model_validate(doc.contact_header_json or {}),
        has_contact=ContactHeaderSchema.approved(doc.contact_header_json),
        redaction_counts=redaction_counts or {},
        warnings=warnings or [],
        confirmed_at=doc.confirmed_at,
        uploaded_at=doc.uploaded_at,
    )


async def _get_owned_source_doc(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    source_doc_id: uuid.UUID,
    lock: bool = False,
) -> SourceDocument:
    stmt = select(SourceDocument).where(
        SourceDocument.id == source_doc_id,
        SourceDocument.user_id == user_id,
    )
    if lock:
        stmt = stmt.with_for_update()
    doc = (await db.execute(stmt)).scalar_one_or_none()
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Source document not found.",
        )
    return doc


@router.post(
    "/scrub-preview",
    response_model=ScrubPreviewResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_scrub_preview(
    body: ScrubPreviewRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ScrubPreviewResponse:
    """Deterministically scrub contact PII locally and store a pending preview (zero LLM calls)."""
    result = scrub_resume_pii(body.raw_text, full_name=body.full_name)

    doc = SourceDocument(
        user_id=user.id,
        filename=body.filename.strip() or "pasted-resume.txt",
        mime_type="text/plain",
        sha256=result.raw_sha256,
        raw_text=body.raw_text,
        redacted_text=result.redacted_text,
        redacted_sha256=result.redacted_sha256,
        contact_header_json=result.contact_header.to_dict(),
        constraints_json={"policy_version": 2},
        confirmed_at=None,
    )
    db.add(doc)
    await db.commit()
    await db.refresh(doc)

    logger.info(
        "resume_scrub_preview_created",
        user_id=str(user.id),
        source_doc_id=str(doc.id),
        redaction_counts=result.redaction_counts,
    )
    return _doc_to_preview_response(
        doc,
        redaction_counts=result.redaction_counts,
        warnings=result.warnings,
    )


@router.get("/documents", response_model=list[SourceDocumentSummary])
async def list_source_documents(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[SourceDocumentSummary]:
    """List current user's resume source documents (never returns raw_text)."""
    stmt = (
        select(
            SourceDocument.id,
            SourceDocument.filename,
            SourceDocument.mime_type,
            SourceDocument.uploaded_at,
            SourceDocument.confirmed_at,
            SourceDocument.redacted_sha256,
            SourceDocument.contact_header_json,
        )
        .where(SourceDocument.user_id == user.id)
        .order_by(SourceDocument.uploaded_at.desc())
    )
    docs = (await db.execute(stmt)).all()
    return [
        SourceDocumentSummary(
            source_doc_id=doc.id,
            filename=doc.filename,
            mime_type=doc.mime_type,
            has_contact=ContactHeaderSchema.available(doc),
            redacted_sha256=doc.redacted_sha256,
            confirmed_at=doc.confirmed_at,
            uploaded_at=doc.uploaded_at,
        )
        for doc in docs
    ]


@router.get("/documents/{source_doc_id}", response_model=ScrubPreviewResponse)
async def get_source_document(
    source_doc_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ScrubPreviewResponse:
    """Retrieve a current user's source document redacted preview and local contact header."""
    doc = await _get_owned_source_doc(db, user_id=user.id, source_doc_id=source_doc_id)
    return _doc_to_preview_response(doc)


@router.patch("/documents/{source_doc_id}/redaction", response_model=ScrubPreviewResponse)
async def update_redacted_preview(
    source_doc_id: uuid.UUID,
    body: UpdateRedactionRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ScrubPreviewResponse:
    """Allow user edits to the redacted text before confirmation (resets prior confirmation)."""
    doc = await _get_owned_source_doc(db, user_id=user.id, source_doc_id=source_doc_id)
    normalized = body.redacted_text.replace("\r\n", "\n").replace("\r", "\n")
    if normalized != doc.redacted_text:
        doc.confirmed_at = None
    doc.redacted_text = normalized
    doc.redacted_sha256 = sha256_text(normalized)
    if body.contact_header is not None:
        header = body.contact_header.model_dump()
        if body.approve_contact and any(header.values()):
            header["approved_for_export"] = True
        doc.contact_header_json = header

    await commit_experience(db, user.id)
    await db.refresh(doc)
    logger.info(
        "resume_redaction_updated",
        user_id=str(user.id),
        source_doc_id=str(doc.id),
    )
    return _doc_to_preview_response(doc)


@router.post("/documents/{source_doc_id}/confirm", response_model=ConfirmRedactionResponse)
async def confirm_redacted_preview(
    source_doc_id: uuid.UUID,
    body: ConfirmRedactionRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ConfirmRedactionResponse:
    """Explicitly confirm the reviewed redacted text by SHA-256 digest before any LLM call."""
    if not body.confirm_redaction_reviewed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="confirm_redaction_reviewed must be true to confirm redacted text.",
        )

    doc = await _get_owned_source_doc(db, user_id=user.id, source_doc_id=source_doc_id, lock=True)
    if not hmac.compare_digest(body.redacted_sha256.lower(), doc.redacted_sha256.lower()):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="redacted_sha256 does not match the current reviewed preview.",
        )

    doc.confirmed_at = datetime.now(UTC)
    await commit_experience(db, user.id)
    await db.refresh(doc)

    logger.info(
        "resume_redaction_confirmed",
        user_id=str(user.id),
        source_doc_id=str(doc.id),
    )
    return ConfirmRedactionResponse(
        source_doc_id=doc.id,
        redacted_sha256=doc.redacted_sha256,
        confirmed_at=doc.confirmed_at,
    )


@router.post(
    "/extract-claims",
    response_model=ExtractClaimsResponse,
    status_code=status.HTTP_201_CREATED,
)
async def extract_claims_from_confirmed_document(
    body: ExtractClaimsRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(configured),
    llm_client: OpenAICompatClient = Depends(get_llm_client),
) -> ExtractClaimsResponse:
    """Extract source-linked unverified draft claims from confirmed redacted text."""
    if not body.confirm_redaction_reviewed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Explicit confirmation of the reviewed redacted text "
                "(confirm_redaction_reviewed=true) is required before any LLM call."
            ),
        )

    doc = await _get_owned_source_doc(
        db, user_id=user.id, source_doc_id=body.source_doc_id, lock=True
    )
    if not hmac.compare_digest(body.redacted_sha256.lower(), doc.redacted_sha256.lower()):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "redacted_sha256 does not match the stored preview; "
                "review the latest redacted text before confirming."
            ),
        )

    if doc.confirmed_at is None:
        doc.confirmed_at = datetime.now(UTC)

    public, limits = separate_notes(doc.redacted_text)
    try:
        prose, master = master_experience(public)
    except ValidationError:
        raise HTTPException(
            422, "Check the master resume headings, dates and bullet lengths."
        ) from None
    prompt = load_prompt("extract_claims", "v4")
    messages = prompt.render_messages(redacted_text=prose)
    await db.commit()  # Release the connection while waiting for the model.

    try:
        completion = (
            await llm_client.complete_structured(
                user_id=user.id,
                slot="deep",
                task_type=prompt.task_type,
                messages=messages,
                response_schema=ExtractedClaimsPayload,
                model=settings.llm_deep_model,
                prompt_version=prompt.version,
                prompt_hash=prompt.prompt_hash,
                timeout_seconds=settings.claim_extraction_timeout_seconds,
            )
            if prose
            else StructuredCompletionResult(
                parsed=ExtractedClaimsPayload(),
                model_id="local-markdown",
                attempts=0,
                repair_used=False,
                input_tokens=0,
                output_tokens=0,
                cost_usd=Decimal(0),
                latency_ms=0,
            )
        )
    except BudgetExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
        ) from exc
    except (StructuredOutputError, LLMRequestError) as exc:
        if exc.error_code == "incomplete_stream":
            raise HTTPException(
                502,
                "OpenCode Go ended the stream without a complete answer and token count. "
                "Your preview is saved. Try another Deep model or set LLM_GO_STREAM_CLAIMS=false.",
            ) from None
        if exc.error_code == "output_limit":
            raise HTTPException(
                502,
                "The Deep model reached its output limit before returning complete claims. "
                "Your preview is saved. No partial claims were added. Try lower thinking effort "
                "or another Deep model in Settings → Models & system → Model connection.",
            ) from None
        if exc.error_code == "connect_timeout":
            raise HTTPException(
                504,
                "Shortlist timed out connecting to the Deep model provider. Your preview is saved. "
                "Test the Deep connection in Settings → Models & system → Model connection "
                "before retrying.",
            ) from None
        if exc.error_code in {"timeout", "http_408", "http_504", "http_522", "http_524"}:
            provider = (
                "OpenCode Go"
                if is_go(settings.for_slot("deep").llm_base_url)
                else "the Deep provider"
            )
            if exc.error_code == "timeout":
                reason = f"The Deep model timed out while Shortlist waited for {provider}."
            else:
                code = exc.error_code.removeprefix("http_")
                reason = f"The request to {provider} returned HTTP {code} from upstream."
            raise HTTPException(
                504,
                f"{reason} Your reviewed resume is saved. "
                "Try a lower thinking level or another Deep model in "
                "Settings → Models & system → Model connection, "
                "then review and retry.",
            ) from None
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"LLM claim extraction failed ({exc.error_code}).",
        ) from exc

    await db.refresh(doc, with_for_update=True)
    if doc.redacted_sha256.lower() != body.redacted_sha256.lower() or not doc.confirmed_at:
        raise HTTPException(409, "Resume changed during extraction. Review it and try again.")

    if (doc.constraints_json or {}).get("policy_version") == 2:
        doc.constraints_json = {**limits, "policy_version": 2}
    else:
        doc.constraints_json = limits
    existing = (
        await db.scalars(
            select(ProfileClaim).where(ProfileClaim.user_id == user.id).with_for_update()
        )
    ).all()
    if body.replace_unverified_from_source:
        replace = {
            c.id
            for c in existing
            if c.source_doc_id == doc.id
            and not c.verified_by_user
            and c.provenance == "document"
            # Replace untouched drafts only. Retain limits, decisions and answer history.
            and not (set(c.experience or {}) - {"passage"})
        }
        # Keep structural and nonprinting ancestors of surviving details.
        for _ in range(2):
            replace -= {
                parent
                for c in existing
                if c.id not in replace
                for parent in (c.parent_id, (c.experience or {}).get("anchor"))
            }
        if replace:
            await db.execute(
                delete(ProfileClaim).where(
                    ProfileClaim.user_id == user.id, ProfileClaim.id.in_(replace)
                )
            )
            existing = [c for c in existing if c.id not in replace]

    index = ResumeIndex(public)
    known = {}
    for c, review in zip(existing, await claim_reviews(db, user.id, existing), strict=True):
        known[c.parent_id, c.kind == "heading", review.review_key] = c
        if c.original_key:
            known[c.parent_id, c.kind == "heading", c.original_key] = c
    created_claims: list[ProfileClaim] = []
    excluded = {key(line) for values in limits.values() for line in values}
    source_words = " ".join(prose.split())
    outcomes = []
    for batch in (master, completion.parsed.claims):
        resolved = {}
        for position, extracted in enumerate(batch):
            parent = resolved.get(extracted.parent_index)
            if extracted.parent_index is not None and (
                not parent or not valid_parent(extracted, parent)
            ):
                continue
            if extracted.kind == "heading" and extracted.category not in {"role", "project"}:
                continue
            if key(extracted.claim_text) in excluded:
                continue
            if (
                batch is not master
                and extracted.evidence
                and " ".join(extracted.evidence.split()) not in source_words
            ):
                continue
            item = (
                extracted if parent or extracted.kind == "heading" else index.normalize(extracted)
            )
            claim = ProfileClaim(
                id=new_claim_id(),
                user_id=user.id,
                source_doc_id=doc.id,
                category=item.category,
                employer_or_context=item.employer_or_context,
                date_range=item.date_range,
                claim_text=item.claim_text,
                verified_by_user=False,
                parent_id=parent.id if parent else None,
                kind=item.kind or "bullet",
                provenance="document",
                original_text=item.evidence or item.claim_text,
            )
            if batch is not master and not parent and item.evidence:
                if reference := narrative_reference(prose, claim):
                    claim.experience = {"passage": reference}
            claim.original_key = index.review(claim)[1]
            identity = (claim.parent_id, claim.kind == "heading", claim.original_key)
            outcomes.append((claim.original_text, "duplicate" if identity in known else "mapped"))
            if identity not in known:
                known[identity] = claim
                db.add(claim)
                created_claims.append(claim)
            resolved[position] = known[identity]

    doc.constraints_json = {
        **doc.constraints_json,
        "intake": {
            "digest": doc.redacted_sha256,
            "lines": intake_lines(doc.redacted_text, public, excluded, outcomes),
        },
    }
    await commit_experience(db, user.id)

    logger.info(
        "resume_claims_extracted",
        user_id=str(user.id),
        source_doc_id=str(doc.id),
        claim_count=len(created_claims),
        prompt_version=prompt.version,
        prompt_hash=prompt.prompt_hash,
        model_id=completion.model_id,
    )

    return ExtractClaimsResponse(
        source_doc_id=doc.id,
        prompt_version=prompt.version,
        prompt_hash=prompt.prompt_hash,
        model_id=completion.model_id,
        claims=[ClaimResponse.model_validate(c) for c in created_claims],
        usage=LlmUsageSummary(
            attempts=completion.attempts,
            repair_used=completion.repair_used,
            input_tokens=completion.input_tokens,
            output_tokens=completion.output_tokens,
            cost_usd=completion.cost_usd,
            latency_ms=completion.latency_ms,
        ),
    )


class ExtractionRun(NamedTuple):
    id: uuid.UUID
    request: ExtractClaimsRequest
    task: asyncio.Task[tuple[int, str] | None]


class Extractions:
    """One in-flight resume per user on the single API worker. Drafts live in SQL."""

    def __init__(self):
        self.runs: dict[uuid.UUID, ExtractionRun] = {}

    async def close(self):
        tasks = [run.task for run in self.runs.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.runs.clear()


@router.post("/extractions", status_code=202)
async def begin_extraction(
    request: Request,
    body: ExtractClaimsRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    factory: async_sessionmaker[AsyncSession] = Depends(get_db_session_factory),
    settings: Settings = Depends(configured),
    llm_client: OpenAICompatClient = Depends(get_llm_client),
):
    owner = user.id
    doc = await _get_owned_source_doc(db, user_id=owner, source_doc_id=body.source_doc_id)
    if (
        not body.confirm_redaction_reviewed
        or not doc.confirmed_at
        or doc.redacted_sha256 != body.redacted_sha256
    ):
        raise HTTPException(409, "Review and confirm the latest resume before extraction.")
    runs = request.app.state.extractions.runs
    current = runs.get(owner)
    if current and not current.task.done():
        if current.request == body:
            return {"id": current.id}
        raise HTTPException(409, "Another resume is being processed. Check Claims before retrying.")

    async def extract():
        try:
            async with factory() as session:
                principal = await session.get(User, owner)
                if not principal:
                    return 404, "Workspace unavailable."
                await extract_claims_from_confirmed_document(
                    body, principal, session, settings, llm_client
                )
            return None
        except HTTPException as exc:
            return exc.status_code, exc.detail
        except Exception as exc:
            logger.error("extraction_failed", error_type=type(exc).__name__)
            return 500, "Extraction interrupted. Check your saved claims before retrying."

    run_id = uuid.uuid4()
    runs[owner] = ExtractionRun(run_id, body, asyncio.create_task(extract()))
    return {"id": run_id}


@router.get("/extractions/{run_id}")
async def extraction_status(
    run_id: uuid.UUID, request: Request, user: User = Depends(get_current_user)
):
    current = request.app.state.extractions.runs.get(user.id)
    if not current or current.id != run_id:
        raise HTTPException(404, "Extraction status expired. Check saved claims before retrying.")
    task = current.task
    if not task.done():
        return {"pending": True}
    error = task.result()
    if error:
        raise HTTPException(*error)
    return {"pending": False}
