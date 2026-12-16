"""Resume paste intake, deterministic PII scrub preview, confirmation, and claim extraction."""

from __future__ import annotations

import asyncio
import hmac
import uuid
from datetime import UTC, datetime
from typing import NamedTuple

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import get_db_session_factory, get_llm_client
from app.auth.deps import get_current_user
from app.config import Settings
from app.db.models import ProfileClaim, SourceDocument, User
from app.db.session import get_db
from app.llm.connection import configured
from app.llm.errors import BudgetExceededError, LLMRequestError, StructuredOutputError
from app.llm.openai_compat import OpenAICompatClient
from app.llm.pricing import is_go
from app.prompts.loader import load_prompt
from app.resume.grouping import ResumeIndex, claim_reviews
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
    return ScrubPreviewResponse(
        source_doc_id=doc.id,
        filename=doc.filename,
        raw_sha256=doc.sha256,
        redacted_text=doc.redacted_text,
        redacted_sha256=doc.redacted_sha256,
        contact_header=ContactHeaderSchema.model_validate(doc.contact_header_json or {}),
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
) -> SourceDocument:
    stmt = select(SourceDocument).where(
        SourceDocument.id == source_doc_id,
        SourceDocument.user_id == user_id,
    )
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
        select(SourceDocument)
        .where(SourceDocument.user_id == user.id)
        .order_by(SourceDocument.uploaded_at.desc())
    )
    docs = (await db.execute(stmt)).scalars().all()
    return [
        SourceDocumentSummary(
            source_doc_id=doc.id,
            filename=doc.filename,
            mime_type=doc.mime_type,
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
    doc.redacted_text = normalized
    doc.redacted_sha256 = sha256_text(normalized)
    if body.contact_header is not None:
        doc.contact_header_json = body.contact_header.model_dump()
    doc.confirmed_at = None

    await db.commit()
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

    doc = await _get_owned_source_doc(db, user_id=user.id, source_doc_id=source_doc_id)
    if not hmac.compare_digest(body.redacted_sha256.lower(), doc.redacted_sha256.lower()):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="redacted_sha256 does not match the current reviewed preview.",
        )

    doc.confirmed_at = datetime.now(UTC)
    await db.commit()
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

    doc = await _get_owned_source_doc(db, user_id=user.id, source_doc_id=body.source_doc_id)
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
        await db.commit()
        await db.refresh(doc)

    prompt = load_prompt("extract_claims", "v3")
    messages = prompt.render_messages(redacted_text=doc.redacted_text)
    await db.commit()  # Release the connection while waiting for the model.

    try:
        completion = await llm_client.complete_structured(
            user_id=user.id,
            slot="fast",
            task_type=prompt.task_type,
            messages=messages,
            response_schema=ExtractedClaimsPayload,
            model=settings.llm_fast_model,
            prompt_version=prompt.version,
            prompt_hash=prompt.prompt_hash,
            timeout_seconds=settings.claim_extraction_timeout_seconds,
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
                "Your preview is saved. Try another Fast model or set LLM_GO_STREAM_CLAIMS=false.",
            ) from None
        if exc.error_code == "output_limit":
            raise HTTPException(
                502,
                "The Fast model reached its output limit before returning complete claims. "
                "Your preview is saved. No partial claims were added. Try lower thinking effort "
                "or another Fast model in Ops → Model connection.",
            ) from None
        if exc.error_code in {"timeout", "http_408", "http_504"}:
            provider = "OpenCode Go" if is_go(settings.llm_base_url) else "the Fast provider"
            if exc.error_code == "timeout":
                reason = f"The Fast model timed out while Shortlist waited for {provider}."
            else:
                code = exc.error_code.removeprefix("http_")
                reason = f"The request to {provider} returned HTTP {code} from upstream."
            raise HTTPException(
                504,
                f"{reason} Your reviewed resume is saved. "
                "Try a lower thinking level or another Fast model in Ops → Model connection, "
                "then review and retry.",
            ) from None
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"LLM claim extraction failed ({exc.error_code}).",
        ) from exc

    await db.refresh(doc, with_for_update=True)
    if doc.redacted_sha256.lower() != body.redacted_sha256.lower() or not doc.confirmed_at:
        raise HTTPException(409, "Resume changed during extraction. Review it and try again.")

    if body.replace_unverified_from_source:
        await db.execute(
            delete(ProfileClaim).where(
                ProfileClaim.user_id == user.id,
                ProfileClaim.source_doc_id == doc.id,
                ProfileClaim.verified_by_user.is_(False),
            )
        )

    existing = (await db.scalars(select(ProfileClaim).where(ProfileClaim.user_id == user.id))).all()
    known = {c.review_key for c in await claim_reviews(db, user.id, existing)}
    index = ResumeIndex(doc.redacted_text)
    created_claims: list[ProfileClaim] = []
    for extracted in completion.parsed.claims:
        item = index.normalize(extracted)
        _, identity = index.review(item)
        if identity in known:
            continue
        known.add(identity)
        claim = ProfileClaim(
            user_id=user.id,
            source_doc_id=doc.id,
            category=item.category,
            employer_or_context=item.employer_or_context,
            date_range=item.date_range,
            claim_text=item.claim_text,
            verified_by_user=False,
        )
        db.add(claim)
        created_claims.append(claim)

    await db.commit()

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
