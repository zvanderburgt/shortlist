"""Full-page drafting. The writer supplies prose and citations, never source metadata."""

from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StrictInt, model_validator

from app.llm.errors import BudgetExceededError, LLMError
from app.llm.plan import PlanError
from app.prompts.loader import load_prompt
from app.resume import dossier, draft_layout, generation, grounding
from app.resume.assembly import PRINT_LIMIT, print_height, validate
from app.resume.composition import ReviewGap
from app.resume.export import render, section
from app.resume.schemas import ContactHeaderSchema
from app.resume.tailoring import ClaimId, Contract
from app.resume.writing import FollowUp, Suggestion


class LegacyDraft(Contract):
    """Compact v12 response contract for offline comparisons and historical fixtures."""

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


class Assertion(Contract):
    model_config = ConfigDict(str_strip_whitespace=False)

    text: str = Field(min_length=1, max_length=450)
    source_ids: list[ClaimId] = Field(min_length=1, max_length=5)


class Line(Suggestion):
    assertions: list[Assertion] = Field(min_length=1, max_length=16)


class Compact(Contract):
    text: str = Field(min_length=1, max_length=450)
    assertions: list[Assertion] = Field(min_length=1, max_length=16)


class DraftLine(Line):
    compact: Compact | None = None


class Duty(Contract):
    duty: str = Field(min_length=1, max_length=240)
    source_ids: list[ClaimId] = Field(max_length=5)


class Draft(LegacyDraft):
    duty_map: list[Duty] = Field(max_length=16)
    lines: list[DraftLine] = Field(min_length=1, max_length=26)


Verdict = Literal[
    "supported",
    "unsupported",
    "attribution",
    "measurement",
    "qualification",
    "privacy",
    "unclear",
    "redundant",
    "conflict",
]


class Finding(Assertion):
    excerpts: list[Annotated[str, Field(min_length=1, max_length=4000)]] = Field(
        min_length=1, max_length=5
    )
    verdict: Verdict
    reason: str = Field(min_length=1, max_length=300)


class Decision(Contract):
    index: StrictInt = Field(ge=0, lt=26)
    verdict: Verdict
    assertions: list[Finding] = Field(min_length=1, max_length=16)


class Verification(Contract):
    decisions: list[Decision] = Field(max_length=26)
    gaps: list[ReviewGap] = Field(max_length=9)


def budget(rows, header):
    education = rows.get(draft_layout.education(rows))
    return round(PRINT_LIMIT - print_height([education] if education else [], header))


def prepare(draft, rows, sent, header, allowed, audit):
    """Check local policy before exposing a single proposed change to the verifier."""
    ids = draft.ids
    mapped = {k for duty in draft.duty_map for k in duty.source_ids}
    asserted = {k for item in draft.lines for span in item.assertions for k in span.source_ids}
    if not (set(ids) | mapped | asserted) <= set(sent) or any(
        section(rows[k]) == "summary" for k in ids
    ):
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
        if allowed(item) and grounding.current(item, rows):
            # Fit v2 can remove whole lines only. Never substitute an unverified alternative.
            changes.append(item.model_dump(exclude={"compact"}))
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


def _context(rows, cited):
    """Supply authorized siblings and stack qualifications without giving them citations."""
    parents = {
        p["id"] for k in cited for p in rows[k]["originals"][1:] if p["category"] == "project"
    }
    return [
        dict(project=parent["claim_text"], text=row["originals"][0]["claim_text"])
        for k, row in rows.items()
        if k not in cited and section(row) in ("experience", "stack")
        for parent in row["originals"][1:2]
        if parent["id"] in parents
    ]


def _verified_line(edit, decision, rows):
    """Check the independent partition, then discard free-form reasons and quotes."""
    if decision.verdict != "supported":
        return None
    assertions = []
    for finding in decision.assertions:
        if (
            finding.verdict != "supported"
            or not finding.reason.strip()
            or not set(finding.source_ids) <= set(edit["source_ids"])
            or len(finding.source_ids) != len(finding.excerpts)
        ):
            return None
        for key, quote in zip(finding.source_ids, finding.excerpts, strict=True):
            original = rows[key]["originals"][0]["claim_text"]
            if not grounding.supporting_excerpt(finding.text, quote, original):
                return None
        assertions.append(Assertion(text=finding.text, source_ids=finding.source_ids))
    proposal = Line.model_validate(edit)
    line = proposal.model_copy(update={"assertions": assertions})
    if not grounding.current(line, rows) or not grounding.refines(proposal, line):
        return None
    return line


async def verify(*, client, uid, model, still_allowed, job_json, page, edits, rows, audit):
    """Use a fresh conversation. A failed or ambiguous verdict authorizes no new text."""
    if not edits:
        return []
    prompt = load_prompt("review_resume", "v6")
    cited = {k for item in edits for k in item["source_ids"]}
    originals = {k: r for k, r in rows.items() if k in cited}
    evidence, _ = dossier.master(originals)
    intro = next((s["text"] for s in edits if s["kind"] == "summary"), None)
    preview, _ = render(
        [r for r in page if section(r) != "education"], ContactHeaderSchema(), intro
    )
    # Hide the writer's assertion breakdown so the verifier must derive its own.
    changes = [
        dict(index=i, kind=item["kind"], source_ids=item["source_ids"], text=item["text"])
        for i, item in enumerate(edits)
    ]
    checked = {}
    try:
        result = await client.complete_structured(
            user_id=uid,
            slot="deep",
            model=model,
            task_type=prompt.task_type,
            messages=prompt.render_messages(
                job=job_json,
                master=evidence,
                facts=dossier.safe_json(
                    {k: r["originals"][0]["claim_text"] for k, r in originals.items()}
                ),
                context=dossier.safe_json(_context(rows, cited)),
                changes=dossier.safe_json(changes),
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
        if any(
            d.verdict == "conflict" or any(a.verdict == "conflict" for a in d.assertions)
            for d in decisions
        ):
            # The contradiction may involve related context outside the selected line.
            # We cannot safely restore an original or infer which side to discard.
            raise ValueError(
                "Conflicting original evidence. Review your experience before building."
            )
        if sorted(d.index for d in decisions) == list(range(len(edits))):
            checked = {d.index: _verified_line(edits[d.index], d, rows) for d in decisions}
            audit.update(review="complete", review_gaps=result.parsed.gaps)
        else:
            audit["review"] = "unavailable"
    rejected = {
        k
        for i, item in enumerate(edits)
        if item["kind"] == "bullet" and not checked.get(i)
        for k in item["source_ids"]
    }
    accepted = []
    for i, item in enumerate(edits):
        if checked.get(i) and rejected.isdisjoint(item["source_ids"]):
            accepted.append(checked[i])
            event = "supported"
        elif checked.get(i):
            event = "intro_suppressed"
        else:
            event = "review_rejected" if checked else "review_unavailable"
        generation.mark(rows, item["source_ids"], event)
        if item["kind"] == "bullet":
            if event != "supported":
                generation.mark(rows, item["source_ids"], "restored")
            elif len(item["source_ids"]) > 1:
                generation.mark(rows, item["source_ids"], "merged")
    audit["supported"] = len(accepted)
    return accepted
