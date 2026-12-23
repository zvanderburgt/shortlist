"""Reviewable wording, never a source of new profile facts."""

import re
from typing import Literal

from pydantic import Field

from app.resume.export import chronology, section
from app.resume.pii import scrub_resume_pii
from app.resume.tailoring import ClaimId, Contract
from app.resume.validator import WORD, normalize, prohibited


class Suggestion(Contract):
    kind: Literal["summary", "bullet"]
    source_ids: list[ClaimId] = Field(min_length=1, max_length=5)
    text: str = Field(min_length=1, max_length=450)


class FollowUp(Contract):
    source_id: ClaimId
    topic: Literal["scale", "decision", "validation", "ownership", "operations", "collaboration"]


CONNECTORS = set(
    "a an the and or of in on for by with at to from using through across as into".split()
)
QUALIFIED = re.compile(
    r"\b(?:not|never|no|without|helped|assisted|supported|contributed|partially|shared|"
    r"approximately|estimated|up to|at most|at least|except|proposed|planned|with team)\b|"
    r"\bco[- ]|n['’]t\b",
    re.I,
)


# An introduction retains only the job title. Keep results whose meaning
# depends on a qualification under their original project and role headings.
CONTEXT_LIMIT = re.compile(
    r"\b(?:unreleased|unshipped|internal only|pre release|non ?prod(?:uction)?|"
    r"prototypes?|proof of concept|poc|demo|sandbox|hackathon|pilot|staging|"
    r"experimental|experiment|beta|alpha release|in development|in progress|"
    r"dev(?:elopment)? only|work in progress|wip|pending|draft|concept|"
    r"collaborative|collaboration|joint|jointly|team effort|supporting|partial)\b",
    re.I,
)


def qualified_context(text):
    return bool(QUALIFIED.search(text) or CONTEXT_LIMIT.search(re.sub(r"[-–—_]+", " ", text)))


def summary_safe(row):
    return row.get("summary_eligible", True) and not any(
        qualified_context(parent.get(field) or "")
        for parent in row["originals"][1:]
        for field in ("claim_text", "employer_or_context", "date_range")
    )


def grounded_sentence(sentence, evidence):
    words = WORD.findall(normalize(sentence))
    if not words or not set(words) - CONNECTORS:
        return False
    # Quantities need their original units and context. Don't paraphrase hedges.
    if QUALIFIED.search(evidence):
        return normalize(sentence) == normalize(evidence.rstrip(".!?"))
    if re.search(r"[\d%$€£]", sentence):
        # A substring can lose a decimal prefix, a unit or a trailing scope limit.
        return any(
            sentence == source.rstrip(".!?")
            for source in re.split(r"(?<=[.!?])\s+(?=[A-Z])", evidence)
        )
    # Preserve the order of substantive words (e.g. migration source and target).
    original = iter(WORD.findall(normalize(evidence)))
    return all(word in original for word in words if word not in CONNECTORS)


def supported(suggestion, rows, banned):
    """Reject new vocabulary and metrics. Meaning still requires explicit human review."""
    text = suggestion.text
    if prohibited(text, banned) or not text.isprintable() or any(c in text for c in "<>@[]"):
        return False
    if len(set(suggestion.source_ids)) != len(suggestion.source_ids):
        return False
    if suggestion.kind == "summary" and not all(
        summary_safe(rows[k]) for k in suggestion.source_ids
    ):
        return False
    sources = [rows[k]["originals"][0] for k in suggestion.source_ids]
    if any(c.get("kind") == "stack" for c in sources):
        return False
    if suggestion.kind == "bullet":
        if len(sources) != 1 or sources[0]["category"] in ("skill", "education"):
            return False
        if text == sources[0]["claim_text"]:
            return False
        if len(text) >= len(sources[0]["claim_text"]) and not automatic(suggestion, rows):
            return False
    if automatic(suggestion, rows):
        return True
    # Never pool vocabulary across projects to justify a single assertion.
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", text)
    return all(
        any(grounded_sentence(s.rstrip(".!?"), c["claim_text"]) for c in sources) for s in sentences
    )


# Automatic edits are deliberately narrower than reviewable suggestions. An
# ordered subsequence alone can change who did what or reverse a migration.
EDITS = (
    (
        r"^(Architected|Designed|Planned|Built) and lead (development|delivery|implementation) of ",
        r"\1 and led \2 of ",
    ),
    (r"^Worked on the development of ", "Contributed to "),
    (r"^Utilized ", "Used "),
    (r"\bin order to\b", "to"),
    (r"\bthrough the use of\b", "using"),
    (r"\bby means of\b", "using"),
    (r"^Performed an analysis of ", "Analyzed "),
    (r"^Provided support for ", "Supported "),
    (r"^Participated in the development of ", "Contributed to "),
    (r"^Successfully implemented ", "Implemented "),
    (r"^Successfully developed ", "Developed "),
    (r"^Successfully delivered ", "Delivered "),
    (r"\bon a daily basis\b", "daily"),
    (r"\bon a weekly basis\b", "weekly"),
    (r"\bon a monthly basis\b", "monthly"),
    (r"\bfor the purpose of\b", "for"),
)


def legacy_polish(text):
    """Keep previously saved edits reproducible, including partial combinations."""
    for pattern, replacement in EDITS:
        text = re.sub(pattern, replacement, text)
    return text


# Anchor each change to the candidate's own action. Never replace a phrase
# inside a team's result, an attributed quote, a plan or a negative statement.
DIRECT_OPENINGS = (
    ("Conducted an analysis of ", "Analyzed "),
    ("Carried out an analysis of ", "Analyzed "),
    ("Conducted a review of ", "Reviewed "),
    ("Performed a review of ", "Reviewed "),
    ("Performed an evaluation of ", "Evaluated "),
    ("Conducted an evaluation of ", "Evaluated "),
    ("Conducted an investigation into ", "Investigated "),
    ("Worked in collaboration with ", "Collaborated with "),
    ("Worked in partnership with ", "Partnered with "),
    ("Was responsible for ", "Responsible for "),
    ("Provided assistance with ", "Assisted with "),
)

# Only transpose a percentage when its complete object is a single measure.
# A rate *of* 20%, 20 percentage points and a 20% change are different facts.
MEASURED_CHANGE = re.compile(
    r"Achieved (?:a|an) (\d+(?:\.\d+)?%) (reduction|increase) in "
    r"((?:(?:average|median|monthly|annual|API|query|deployment|processing|build|"
    r"response|infrastructure|operating|support|test|request|page load|cloud) ){0,3}"
    r"(?:latency|time|costs?|errors?|error rate|throughput|coverage|downtime|tickets))(\.?)"
)


def polish(text):
    edited = legacy_polish(text)
    if "?" in edited:
        return edited
    match = MEASURED_CHANGE.fullmatch(edited)
    if match:
        amount, direction, measure, stop = match.groups()
        if not re.search(r"[1-9]", amount):
            return edited
        verb = "Reduced" if direction == "reduction" else "Increased"
        return f"{verb} {measure} by {amount}{stop}"
    for opening, replacement in DIRECT_OPENINGS:
        if edited.startswith(opening):
            return replacement + edited[len(opening) :]
    return edited


def profile_line(role_row, skill_row):
    """Use an actual job title and a short list of independently verified skills."""
    role = role_row["originals"][-1]
    skill = skill_row["originals"][0]
    if (
        role.get("kind") != "heading"
        or role.get("category") != "role"
        or skill.get("category") != "skill"
    ):
        return None
    title = role["claim_text"].split(" · ")[0]
    _, sep, tools = skill["claim_text"].partition(":")
    parts = [t.strip() for t in tools.split(",")][:3]
    if not sep or len(parts) < 2 or not all(re.fullmatch(r"[\w .+#/-]{1,36}", t) for t in parts):
        return None
    if (
        QUALIFIED.search(skill["claim_text"])
        or len(title) > 70
        or re.search(
            r"\b(?:learning|beginner|limited|exposure|basic|familiar|some|only|interested|studying)\b",
            skill["claim_text"],
            re.I,
        )
    ):
        return None
    return f"{title} with skills in {', '.join(parts[:-1])} and {parts[-1]}."


ACTIVITIES = {
    "Analyzed": "analyzing",
    "Automated": "automating",
    "Built": "building",
    "Designed": "designing",
    "Developed": "developing",
    "Implemented": "implementing",
    "Integrated": "integrating",
    "Investigated": "investigating",
    "Maintained": "maintaining",
    "Managed": "managing",
    "Prepared": "preparing",
    "Reconciled": "reconciling",
    "Reviewed": "reviewing",
    "Tested": "testing",
    "Validated": "validating",
}
OUTCOMES = set(
    "Cut Delivered Eliminated Improved Increased Launched Reduced Resolved Saved Shipped".split()
)
SHARED = {"Co-designed", "Co-developed", "Helped", "Assisted", "Supported"}


def achievement_line(row) -> str | None:
    """Use one selected action and its own verified role, never a posting or stack."""
    source, *parents = row["originals"]
    if (
        not parents
        or not summary_safe(row)
        or source.get("kind") != "bullet"
        or parents[-1].get("kind") != "heading"
        or parents[-1].get("category") != "role"
        or section(row) != "experience"
    ):
        return None
    title = parents[-1]["claim_text"].partition(" · ")[0]
    action = polish(source["claim_text"]).removesuffix(".")
    verb, _, obj = action.partition(" ")
    if (
        not re.fullmatch(r"[A-Za-z][\w .+#/&()-]{1,69}", title)
        or re.search(r"\b(?:years?|yrs?|months?|tenure)\b", title, re.I)
        or not 2 <= len(obj.split()) <= 22
        or (
            ":" in action
            and not (verb in OUTCOMES and action.count(": ") == 1 and action.count(":") == 1)
        )
        or re.search(r"[;!?]|\.(?:\s|$)|\b(?:years?|yrs?)\b", action, re.I)
        or re.match(r"(?:by|on|as|with|for|to|in|using|under)\b", obj, re.I)
        # Reject ambiguous passive leads such as "Designed jointly by ...".
        or re.match(r"(?:\w+ly |and \w+ )by\b", obj, re.I)
    ):
        return None
    # A finite verb preserves coordinated actions and explicit collaboration.
    # Inflect only a simple activity, retaining the complete object and context.
    if verb in ACTIVITIES and not re.search(r"\b(?:and|or|but|while)\b|,", obj, re.I):
        line = f"{title} with experience {ACTIVITIES[verb]} {obj}."
    elif (
        verb in ACTIVITIES
        or verb in OUTCOMES
        or verb in SHARED
        or action.startswith("Architected and built ")
    ):
        line = f"{title} who {verb.lower()} {obj}."
    else:
        return None
    if (
        len(line) > 185
        or not line.isprintable()
        or any(c in line for c in "<>@[]")
        or scrub_resume_pii(line).redacted_text != line
    ):
        return None
    return line


def recent_role(rows, model_ids):
    """Never promote an old internship to the headline of a later career."""
    roles = [
        rows[k]["originals"][-1]
        for k in model_ids
        if section(rows[k]) == "experience"
        and rows[k]["originals"][-1].get("category") == "role"
        and rows[k]["originals"][-1].get("kind") == "heading"
    ]
    return max(roles, key=chronology, default=None)


def achievement_summary(rows, model_ids) -> Suggestion | None:
    """Prefer a concrete result, preserving model priority within the latest role."""
    role = recent_role(rows, model_ids)
    focus = None
    for key in model_ids:
        row = rows[key]
        if role is None or chronology(row["originals"][-1]) != chronology(role):
            continue
        line = achievement_line(row)
        if line:
            item = Suggestion(kind="summary", source_ids=[key], text=line)
            if polish(row["originals"][0]["claim_text"]).partition(" ")[0] in OUTCOMES:
                return item
            if focus is None:
                focus = item
    return focus


def automatic(suggestion, rows):
    """Require exact regeneration from the cited records, including on replay."""
    if suggestion.kind == "summary" and len(suggestion.source_ids) == 2:
        return suggestion.text == profile_line(*(rows[k] for k in suggestion.source_ids))
    if len(suggestion.source_ids) != 1:
        return False
    row = rows[suggestion.source_ids[0]]
    source = row["originals"][0]["claim_text"]
    edited = legacy_polish(source)
    if suggestion.kind == "summary":
        if suggestion.text == achievement_line(row):
            return True
        return (
            row["originals"][0].get("employer_or_context")
            and section(row) == "summary"
            and suggestion.text in (edited, polish(source))
        ) or False
    if suggestion.text in (edited, polish(source)):
        return True

    # Keep a standalone lead sentence only when later prose has no metrics,
    # ownership limits, or contrast that could qualify it.
    lead, sep, rest = edited.partition(". ")
    return bool(
        sep
        and len(lead.split()) >= 5
        and suggestion.text == lead + "."
        and re.match(
            r"(?:Also |Additionally, |Built |Developed |Implemented |Added |Created )", rest
        )
        and not re.search(
            r"\d|\b(?:but|however|only|unless|pending|prototype|pilot)\b", edited, re.I
        )
        and not QUALIFIED.search(edited)
    )
