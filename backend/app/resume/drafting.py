"""Full-page drafting. The writer supplies prose and citations, never source metadata."""

from typing import Literal

from pydantic import Field, StrictInt, model_validator

from app.llm.errors import BudgetExceededError, LLMError
from app.llm.plan import PlanError
from app.prompts.loader import load_prompt
from app.resume import dossier, draft_layout, generation, grounding
from app.resume.assembly import PRINT_LIMIT, print_height, validate
from app.resume.composition import ReviewGap
from app.resume.export import render, section
from app.resume.schemas import ContactHeaderSchema
from app.resume.tailoring import Contract
from app.resume.writing import FollowUp, Suggestion


class Draft(Contract):
    lines: list[Suggestion] = Field(min_length=1, max_length=26)
    follow_ups: list[FollowUp] = Field(default_factory=list, max_length=3)

    @property
    def ids(self):
        return [k for line in self.lines if line.kind == "bullet" for k in line.source_ids]

    @model_validator(mode="after")
    def citations(self):
        ids = self.ids
        if not 1 <= len(ids) <= 50 or len(set(ids)) != len(ids):
            raise ValueError("Use 1 to 50 distinct bullet sources, each in only one bullet.")
        summaries = [s for s in self.lines if s.kind == "summary"]
        if len(summaries) > 1 or any(not set(s.source_ids) <= set(ids) for s in summaries):
            raise ValueError("Use at most one introduction citing only included bullet sources.")
        return self


class Decision(Contract):
    index: StrictInt = Field(ge=0, lt=26)
    verdict: Literal[
        "supported",
        "unsupported",
        "attribution",
        "measurement",
        "qualification",
        "privacy",
        "unclear",
        "redundant",
    ]


class Verification(Contract):
    decisions: list[Decision] = Field(max_length=26)
    gaps: list[ReviewGap] = Field(max_length=9)


def budget(rows, header):
    education = rows.get(draft_layout.education(rows))
    return round(PRINT_LIMIT - print_height([education] if education else [], header))


def prepare(draft, rows, sent, header, allowed, audit):
    """Check local policy before exposing a single proposed change to the verifier."""
    ids = draft.ids
    if not set(ids) <= set(sent) or any(section(rows[k]) == "summary" for k in ids):
        raise ValueError("The writer selected unavailable evidence. Retry the build.")
    validate(ids, rows)
    for k in ids:
        rows[k]["model_ranked"] = True
    changes = []
    rejected = set()
    proposed = 0
    for item in draft.lines:
        key, *others = item.source_ids
        if (
            item.kind == "bullet"
            and not others
            and item.text == rows[key]["originals"][0]["claim_text"]
        ):
            generation.mark(rows, item.source_ids, "verbatim")
            continue  # Exact copies already have the owner's approval.
        proposed += 1
        if item.kind == "bullet":
            generation.mark(rows, item.source_ids, "edited")
        if allowed(item) and grounding.safe(item, rows):
            changes.append(item.model_dump())
        else:
            generation.mark(rows, item.source_ids, "filtered")
            if item.kind == "bullet":
                rejected.update(item.source_ids)
                generation.mark(rows, item.source_ids, "restored")
    for item in changes.copy():
        if item["kind"] == "summary" and rejected.intersection(item["source_ids"]):
            generation.mark(rows, item["source_ids"], "intro_suppressed")
            changes.remove(item)
    page = draft_layout.Page(ids, rows, changes, header)
    audit.update(
        ranked=len(ids),
        composed=proposed,
        locally_filtered=proposed - len(changes),
        review="no_draft",
        promoted=0,
        supported=0,
        before_review_cut=0,
    )
    # Verify before measuring. A veto restores the full original, which may wrap.
    return ids, list(page.display.values()), changes


async def verify(*, client, uid, model, still_allowed, job_json, page, edits, rows, audit):
    """Use a fresh conversation. A failed or ambiguous verdict authorizes no new text."""
    if not edits:
        return []
    prompt = load_prompt("review_resume", "v5")
    cited = {k for item in edits for k in item["source_ids"]}
    evidence, _ = dossier.master({k: r for k, r in rows.items() if k in cited})
    intro = next((s["text"] for s in edits if s["kind"] == "summary"), None)
    preview, _ = render(
        [r for r in page if section(r) != "education"], ContactHeaderSchema(), intro
    )
    verdicts = {}
    try:
        result = await client.complete_structured(
            user_id=uid,
            slot="deep",
            model=model,
            task_type=prompt.task_type,
            messages=prompt.render_messages(
                job=job_json,
                master=evidence,
                changes=dossier.safe_json([dict(item, index=i) for i, item in enumerate(edits)]),
                page=dossier.safe_json(preview),
            ),
            response_schema=Verification,
            still_allowed=still_allowed,
            prompt_version=prompt.version,
            prompt_hash=prompt.prompt_hash,
        )
    except PlanError as exc:
        audit["review"] = "budget" if exc.status_code == 429 else "unavailable"
    except LLMError as exc:
        if exc.error_code == "evidence_changed":
            raise
        audit["review"] = "budget" if isinstance(exc, BudgetExceededError) else "unavailable"
    else:
        audit["passes"]["reviewer"] = generation.usage(result, prompt)
        decisions = result.parsed.decisions
        if sorted(d.index for d in decisions) == list(range(len(edits))):
            verdicts = {d.index: d.verdict for d in decisions}
            audit.update(review="complete", review_gaps=result.parsed.gaps)
        else:
            audit["review"] = "unavailable"
    rejected = {
        k
        for i, item in enumerate(edits)
        if item["kind"] == "bullet" and verdicts.get(i) != "supported"
        for k in item["source_ids"]
    }
    accepted = []
    for i, item in enumerate(edits):
        if verdicts.get(i) == "supported" and rejected.isdisjoint(item["source_ids"]):
            accepted.append(Suggestion.model_validate(item))
            event = "supported"
        elif verdicts.get(i) == "supported":
            event = "intro_suppressed"
        else:
            event = "review_rejected" if verdicts else "review_unavailable"
        generation.mark(rows, item["source_ids"], event)
        if item["kind"] == "bullet":
            if event != "supported":
                generation.mark(rows, item["source_ids"], "restored")
            elif len(item["source_ids"]) > 1:
                generation.mark(rows, item["source_ids"], "merged")
    audit["supported"] = len(accepted)
    return accepted
