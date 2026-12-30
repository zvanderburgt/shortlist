"""Owner-only master résumé workspace, decisions and current exports."""

from io import BytesIO
from typing import Literal
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_llm_client
from app.api.profile import get_profile
from app.api.variants import build_error
from app.auth.deps import get_current_user
from app.config import Settings
from app.db.models import (
    CandidateProfile,
    EditorialBlock,
    ExperienceDocument,
    ExperienceSession,
    ProfileClaim,
    ResumeMaster,
    SourceDocument,
    User,
)
from app.db.session import get_db
from app.llm.connection import configured
from app.llm.errors import LLMError
from app.llm.openai_compat import OpenAICompatClient
from app.llm.plan import PlanError
from app.resume import CLAIM_CONTEXT_LIMIT, authoring, documents, master, publication
from app.resume.experience import ancestry, limits
from app.resume.export import section
from app.resume.tailoring import ClaimId, Contract
from app.resume.validator import PhraseDigest

router = APIRouter(prefix="/api/experience", tags=["experience"])


@router.get("/workspace")
async def workspace(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await documents.workspace(db, user.id)
    await db.commit()
    return result


class ResetExperience(Contract):
    confirmation: Literal["DELETE"]


@router.post("/reset")
async def reset_experience(
    body: ResetExperience,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    uid = user.id
    # Session workers claim their ticket before locking the profile, sources and claims.
    # Removing tickets also prevents a late provider response from staging new blocks.
    await db.execute(delete(ExperienceSession).where(ExperienceSession.user_id == uid))
    profiles = await db.scalars(
        select(CandidateProfile)
        .where(CandidateProfile.user_id == uid)
        .order_by(CandidateProfile.version.desc())
        .with_for_update()
    )
    for profile in profiles:
        prefs = dict(profile.preferences_json)
        prefs.pop("resume_sources", None)
        prefs.pop("resume_contact", None)
        profile.preferences_json = prefs
        profile.version += 1
    await db.execute(
        select(SourceDocument.id)
        .where(SourceDocument.user_id == uid)
        .order_by(SourceDocument.uploaded_at.desc(), SourceDocument.id)
        .with_for_update()
    )
    await db.execute(delete(ProfileClaim).where(ProfileClaim.user_id == uid))
    await documents.owner_lock(db, uid)
    for model in (EditorialBlock, ExperienceDocument, ResumeMaster, SourceDocument):
        await db.execute(delete(model).where(model.user_id == uid))
    await db.flush()
    result = await get_profile(user, db)
    await db.commit()
    return result


@router.post("/decisions")
async def decide(
    body: publication.Review,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await publication.decide(db, user.id, body)
    await db.commit()
    return result


class RequestEdit(Contract):
    revision: str
    ids: list[ClaimId] = Field(min_length=1, max_length=250)
    instruction: str = Field(min_length=1, max_length=2000)


class Turn(authoring.Clarification):
    answer: str = Field(min_length=1, max_length=2000)


class RequestClarification(Contract):
    revision: str
    id: ClaimId
    wording: str = Field(min_length=1, max_length=4000)
    history: list[Turn] = Field(default_factory=list, max_length=6)
    answer: str = Field(min_length=1, max_length=2000)


@router.post("/clarify")
async def clarify(
    body: RequestClarification,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    cfg: Settings = Depends(configured),
    client: OpenAICompatClient = Depends(get_llm_client),
):
    """One explicit send from the correction form. Only a later decision can save text."""
    uid, provider = user.id, user.provider_ciphertext
    state = await documents.snapshot(db, uid)
    view = await documents.project(db, uid, state)
    if view["revision"] != body.revision:
        raise master.changed()
    target = next((entry for entry in view["blocks"] if entry["id"] == body.id), None)
    if not target or not target.get("can_clarify"):
        raise HTTPException(422, "Choose a current question with editable wording.")
    record = await db.scalar(
        select(EditorialBlock).where(
            EditorialBlock.user_id == uid,
            EditorialBlock.id == body.id,
            EditorialBlock.state == "pending",
        )
    )
    if not record or not documents.current(record.content, state.items):
        raise master.changed()
    block = record.content
    question = target["reason"]

    rules = [*state.banned, *(PhraseDigest(*rule) for rule in block["rules"])]
    for key in block["dependencies"]:
        rules.extend(limits(state.items[key]))

    def safe(text):
        return documents.safe(text.replace("\n", " "), state.names, rules)

    history = [turn.model_dump() for turn in body.history]
    previous = [value for turn in history for value in turn.values() if value]
    if not all(safe(value) for value in (question, body.wording, body.answer, *previous)):
        raise HTTPException(422, "Remove personal or restricted details before sending to Deep.")
    await db.commit()

    async def still_allowed():
        latest = await documents.workspace(db, uid, save=False)
        valid = latest["revision"] == body.revision and await master.same_provider(
            db, uid, provider, cfg
        )
        await db.commit()
        return valid

    try:
        result = await authoring.clarify(
            question,
            body.wording,
            history,
            body.answer,
            client=client,
            uid=uid,
            cfg=cfg,
            still_allowed=still_allowed,
        )
    except (LLMError, PlanError) as exc:
        raise build_error(exc, "clarify this entry") from exc
    except ValueError as exc:
        raise HTTPException(422, "Deep returned invalid wording. Try again.") from exc
    if not await still_allowed():
        raise master.changed()
    if not safe(result.reply) or (result.wording and not safe(result.wording)):
        raise HTTPException(422, "Deep returned restricted wording. Try rephrasing your answer.")
    return result


def editable(c):
    text = c["claim_text"]
    return (
        0 < len(text) <= 450
        and "\n" not in text
        and "\r" not in text
        and len(c["employer_or_context"]) <= CLAIM_CONTEXT_LIMIT
        and len(c["date_range"] or "") <= 100
    )


def inputs(rows, ids):
    result = []
    for key in ids:
        row = rows.get(key)
        if not row or section(row) in {"education", "stack"}:
            raise HTTPException(
                422, "Select approved experience or skills. Education and background stay separate."
            )
        c = row["originals"][0]
        if not editable(c):
            raise HTTPException(
                422, "Split long or multiline entries before asking Deep to edit them."
            )
        result.append(
            authoring.Block(
                id=key,
                parent_id=c["parent_id"],
                category=c["category"],
                kind=c["kind"] or "bullet",
                context=c["employer_or_context"],
                dates=c["date_range"],
                source=key,
                source_ids=[key],
                quote=c["claim_text"],
                text=c["claim_text"],
            )
        )
    return result


@router.post("/ask")
async def ask(
    body: RequestEdit,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    cfg: Settings = Depends(configured),
    client: OpenAICompatClient = Depends(get_llm_client),
):
    result = await suggest(db, user, cfg, client, body)
    await db.commit()
    return result


async def suggest(db, user, cfg, client, body, *, renew=None):
    uid, provider = user.id, user.provider_ciphertext
    state = await documents.snapshot(db, uid)
    view = await documents.project(db, uid, state)
    if view["revision"] != body.revision:
        raise master.changed()
    memory, rows, names, banned = state.items, state.rows, state.names, state.banned
    ids = list(dict.fromkeys(body.ids))
    selected = inputs(rows, ids)
    rules = banned + [r for k in ids for a in ancestry(memory[k], memory) for r in limits(a)]
    if not documents.safe(body.instruction, names, rules):
        raise HTTPException(422, "Remove personal or restricted details from the instruction.")
    await db.commit()

    async def valid(lock=False):
        latest = await documents.workspace(db, uid, save=lock)
        return (
            latest["revision"] == body.revision
            and await master.same_provider(db, uid, provider, cfg, lock=lock)
            and (renew is None or await renew())
        )

    async def still_allowed():
        ok = await valid()
        await db.commit()
        return ok

    kwargs = dict(client=client, uid=uid, cfg=cfg, still_allowed=still_allowed)
    try:
        edits = await authoring.edit(selected, body.instruction, **kwargs)
        if not edits:
            if renew is not None:
                return None
            raise HTTPException(422, "Deep suggested no changes. Try a more specific request.")
        if any(not documents.safe(b.wording or b.text, names, rules) for b in edits):
            raise HTTPException(422, "Suggested changes contained restricted wording.")
        reviewed = await authoring.verify(edits, **kwargs)
    except (LLMError, PlanError) as exc:
        raise build_error(exc, "check the proposed master edits") from exc
    except ValueError as exc:
        raise HTTPException(
            422, "Deep returned an unsupported change. Review the selected facts."
        ) from exc
    if not await valid(True):
        raise master.changed()
    staged = await documents.stage(db, uid, reviewed, editing=True)
    if not staged and renew is None:
        raise HTTPException(409, "This suggestion has already been reviewed or is pending.")
    return await documents.workspace(db, uid)


def download(content, filename, media):
    return Response(
        content,
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/master.md")
async def approved(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    view = await workspace(user, db)
    if not view["markdown"]:
        raise HTTPException(409, "Approve résumé content before downloading.")
    return download(view["markdown"], "master-resume.md", "text/markdown")


@router.get("/bundle")
async def bundle(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    view = await documents.workspace(db, user.id)
    if not view["markdown"]:
        raise HTTPException(409, "Approve résumé content before downloading.")
    files = await db.scalars(
        select(ExperienceDocument).where(
            ExperienceDocument.user_id == user.id,
            ExperienceDocument.channel == "approved",
            ExperienceDocument.current.is_(True),
        )
    )
    data = BytesIO()
    with ZipFile(data, "w", compression=ZIP_DEFLATED) as archive:
        for file in files:
            archive.writestr(file.path, file.markdown)
    await db.commit()
    return download(data.getvalue(), "experience.zip", "application/zip")
