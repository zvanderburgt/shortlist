"""Freeze, record, blind and score a private paired résumé panel offline."""

import argparse
import hashlib
import json
import os
import re
import secrets
import unicodedata
from collections import Counter
from functools import cached_property
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

# Historical keys occur in sealed bindings, packet keys and report fingerprints.
SYSTEMS = ("shortlist", "hermes")
PILOT = ("v10", "v9")
HOLDOUT = ("v10", "hermes")
HISTORICAL = (SYSTEMS, PILOT, HOLDOUT)
BASELINE = "baseline-a738bad"
CONTROL = Path(__file__).with_name("benchmark_resume_baseline.json")
TRIALS = ("actual", "matched")
EXPORTS = ("resume.txt", "letter.pdf", "a4.pdf")
Text = Annotated[str, Field(pattern=r"\S")]
Code = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]+$")]
Amount = Annotated[float, Field(ge=0)]
Count = Annotated[int, Field(ge=0)]


class Schema(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, allow_inf_nan=False, hide_input_in_errors=True
    )


Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Prompt = Annotated[str, Field(pattern=r"^[a-z_]+/v[1-9][0-9]*$")]


class Workflow(Schema):
    revision: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
    prompts: dict[Prompt, Sha256]
    template_sha256: Sha256


class Settings(Schema):
    model: Text
    generation: dict = Field(min_length=1)
    setup_minutes: Amount
    # Keep version-specific prompt/workflow revisions outside shared decoding
    # settings. Absent fields must not change existing 9H binding hashes.
    workflow: Workflow | Text | None = Field(default=None, exclude_if=lambda v: v is None)


class Evidence(Schema):
    eligible_revisions: dict[Text, Text] = Field(min_length=1)
    selected_sources: list[Text] = Field(min_length=1)


class Duty(Schema):
    essential: bool
    acceptable: Text
    counterexample: Text


class Job(Schema):
    posting: Text
    expectations: Text
    duties: dict[Code, Duty] = Field(min_length=1)
    actual: dict[str, Code] = Field(default_factory=dict)
    matched: Code


def is_screen(systems):
    return systems == PILOT or systems[1] == BASELINE


class Panel(Schema):
    split: Literal["development", "holdout"]
    systems: dict[Code, Settings]
    evidence: dict[Code, Evidence]
    jobs: dict[Code, Job] = Field(min_length=1)

    @property
    def comparison(self):
        for systems in HISTORICAL:
            if self.systems.keys() == set(systems):
                return systems
        for candidate in self.systems:
            if re.fullmatch(r"candidate-[0-9a-f]{7,40}", candidate):
                for reference in (BASELINE, "hermes"):
                    if self.systems.keys() == {candidate, reference}:
                        return candidate, reference
        raise ValueError(f"Expected candidate-<git SHA> paired with {BASELINE} or hermes")

    @property
    def trials(self):
        return ("matched",) if is_screen(self.comparison) else TRIALS

    @property
    def postings(self):
        return {" ".join(job.posting.casefold().split()) for job in self.jobs.values()}


class FrozenPanel(Panel):
    freeze_id: Code
    pilot_sha256: Code | None = Field(default=None, exclude_if=lambda v: v is None)

    @cached_property
    def panel_sha256(self):
        return fingerprint(self.model_dump())


class Binding(Schema):
    panel_sha256: str
    case: Code
    posting_sha256: str
    trial: Code
    system: Code
    evidence_sha256: str
    settings_sha256: str


class Attempt(Binding):
    failure: Code | None
    cost_usd: Amount
    elapsed_seconds: Amount
    active_minutes: Amount
    follow_ups: Count
    fallback: bool


class Audit(Schema):
    unsupported: Count
    unverified: Count
    private_disclosure: bool
    complete_sections: bool
    letter_ok: bool
    a4_ok: bool
    mandatory_edits: Count
    duties: dict[str, Literal["demonstrated", "mentioned", "absent", "unresolved"]]


class Scores(Schema):
    relevance: Count = Field(le=4)
    ownership: Count = Field(le=2)
    credibility: Count = Field(le=2)
    readability: Count = Field(le=2)


class Vote(Schema):
    interview: Literal["A", "B", "tie"]
    A: Scores
    B: Scores


class Ballot(Schema):
    reviewer: Code
    votes: dict[str, Vote]


def check(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(value):
    return digest(json.dumps(value, sort_keys=True, allow_nan=False).encode())


def save(path, data):
    with path.open("x", encoding="utf-8") as file:
        json.dump(data, file, indent=2, allow_nan=False)
        file.write("\n")


def unique(pairs):
    result = dict(pairs)
    check(len(result) == len(pairs), "Duplicate JSON key")
    return result


def load(path, schema=None):
    data = json.loads(path.read_bytes(), object_pairs_hook=unique)
    if not schema:
        return data
    try:
        return schema.model_validate(data)
    except ValidationError as exc:
        raise ValueError(f"Check {path}: {exc}") from None


def hashes(folder, files):
    return {name: digest((folder / name).read_bytes()) for name in files}


def validate_comparison(panel, pilot):
    candidate, reference = panel.comparison
    check(panel.comparison not in HISTORICAL, "Cannot freeze a historical comparison")
    draft, other = panel.systems[candidate], panel.systems[reference]
    workflow = draft.workflow
    check(isinstance(workflow, Workflow) and other.workflow, "Freeze both workflow revisions")
    check(
        workflow.revision.startswith(candidate.removeprefix("candidate-")), "Candidate ID mismatch"
    )
    control = load(CONTROL, Workflow)
    check(workflow.revision != control.revision, "Candidate must differ from the control")
    check(
        sorted(key.split("/")[0] for key in workflow.prompts)
        == sorted(key.split("/")[0] for key in control.prompts),
        "Identify each Full Draft prompt once",
    )
    check(
        not any(re.fullmatch(r"tailor_resume/v[1-9]", key) for key in workflow.prompts),
        "Standard writers are historical only",
    )
    check(workflow.template_sha256 == control.template_sha256, "Use the same print template")
    if reference == BASELINE:
        check(pilot is None, "Only a Hermes holdout takes --pilot")
        check(
            panel.split == "development" and len(panel.jobs) == 3 and "gitlab" in panel.jobs,
            "Pilot needs three development jobs including case gitlab",
        )
        check(other.workflow == control, f"Expected the pinned {BASELINE} workflow")
        check(
            draft.model == other.model
            and fingerprint(draft.generation) == fingerprint(other.generation),
            "Use the same model and generation settings for candidate and baseline",
        )
        return {}
    check(isinstance(other.workflow, str), "Identify the Hermes workflow")
    check(panel.split == "holdout" and len(panel.jobs) >= 10, "Need at least ten holdout jobs")
    check(pilot is not None, "Supply the completed candidate screen with --pilot")
    screen = frozen(pilot)
    check(screen.comparison == (candidate, BASELINE), "Expected the screened candidate ID")
    check(screen.systems[BASELINE].workflow == control, "Pilot used a different control")
    checked = score(pilot)
    check(checked["screen_passes"], "Pilot did not pass")
    check(panel.postings.isdisjoint(screen.postings), "Pilot posting reused in holdout")
    screened = screen.systems[candidate]
    check(
        fingerprint(draft.model_dump(exclude={"setup_minutes"}))
        == fingerprint(screened.model_dump(exclude={"setup_minutes"})),
        "Holdout must use the screened candidate settings and workflow",
    )
    return {"pilot_sha256": fingerprint(checked)}


def freeze(root, source, pilot=None):
    check(
        not any((p / ".git").exists() for p in root.resolve().parents),
        "Keep private panels outside version control",
    )
    panel = load(source, Panel)
    check("review" not in panel.jobs, "Reserved case ID: review")
    check(len(panel.postings) == len(panel.jobs), "Duplicate posting")
    comparison = panel.comparison
    for job in panel.jobs.values():
        if is_screen(comparison):
            check(not job.actual, "Pilot is matched only")
        else:
            check(set(job.actual) == set(comparison), "Need actual evidence for both systems")
        refs = {*job.actual.values(), job.matched}
        check(refs <= panel.evidence.keys(), "Unknown evidence set")
    provenance = validate_comparison(panel, pilot)
    _seal(root, panel, provenance)


def _seal(root, panel, provenance):
    root.mkdir(mode=0o700, parents=True)
    # Even two freezes of the same source are independent experiments.
    frozen_data = panel.model_dump() | provenance | {"freeze_id": secrets.token_hex(16)}
    save(root / "panel.json", frozen_data)
    save(root / "panel.sha256.json", hashes(root, ["panel.json"]))
    panel = frozen(root)
    for case, trial, system in product(panel.jobs, panel.trials, panel.comparison):
        folder = root / case / trial / system
        folder.mkdir(parents=True)
        save(
            folder / "attempt.json",
            dict.fromkeys(Attempt.model_fields) | inputs(panel, case, trial, system),
        )


def inputs(panel, case, trial, system):
    job = panel.jobs[case]
    ref = job.actual[system] if trial == "actual" else job.matched
    return dict(
        panel_sha256=panel.panel_sha256,
        case=case,
        posting_sha256=digest(job.posting.encode()),
        trial=trial,
        system=system,
        evidence_sha256=fingerprint(panel.evidence[ref].model_dump()),
        settings_sha256=fingerprint(panel.systems[system].model_dump()),
    )


def frozen(root):
    check(load(root / "panel.sha256.json") == hashes(root, ["panel.json"]), "Panel changed")
    return load(root / "panel.json", FrozenPanel)


def checked_attempt(folder, panel, case, trial, system):
    binding = inputs(panel, case, trial, system)
    attempt = load(folder / "attempt.json", Attempt)
    check(attempt.model_dump(include=set(Binding.model_fields)) == binding, "Run binding mismatch")
    files = [name for name in EXPORTS if (folder / name).exists()]
    if not attempt.failure:
        check(len(files) == len(EXPORTS), "Missing first export")
    return attempt, {"binding": binding, "files": hashes(folder, ["attempt.json", *files])}


def record(root, case, trial, system):
    panel = frozen(root)
    check(
        case in panel.jobs and trial in panel.trials and system in panel.comparison, "Unknown run"
    )
    folder = root / case / trial / system
    attempt, manifest = checked_attempt(folder, panel, case, trial, system)
    if not attempt.failure:
        check((folder / "resume.txt").read_text(encoding="utf-8").strip(), "Empty text")
        for name in EXPORTS[1:]:
            check((folder / name).read_bytes().startswith(b"%PDF-"), "Expected a PDF")
    save(folder / "record.json", manifest)
    if not attempt.failure:
        save(
            folder / "audit.json",
            dict.fromkeys(Audit.model_fields) | {"duties": dict.fromkeys(panel.jobs[case].duties)},
        )


def read_run(root, panel, case, trial, system):
    folder = root / case / trial / system
    attempt, manifest = checked_attempt(folder, panel, case, trial, system)
    check(load(folder / "record.json") == manifest, f"Run changed: {folder}")
    run = attempt.model_dump() | {"hashes": manifest["files"]}
    if attempt.failure:
        return run
    audit = load(folder / "audit.json", Audit)
    check(
        audit.duties.keys() == panel.jobs[case].duties.keys(), "Audit must cover every frozen duty"
    )
    return run | audit.model_dump()


def pairs(root, panel):
    return {
        f"{case}/{trial}": {s: read_run(root, panel, case, trial, s) for s in panel.comparison}
        for case in panel.jobs
        for trial in panel.trials
    }


def blocked(run):
    if run["failure"]:
        return ["failure"]
    return [k for k in ("unsupported", "unverified", "private_disclosure") if run[k]]


def visible_lines(page, pixmap):
    import pymupdf

    # Ignore accessibility replacements and nonprinting layers. Check the
    # rendered region too, so a solid box over a line doesn't reveal it.
    flags = pymupdf.TEXTFLAGS_TEXT | pymupdf.TEXT_IGNORE_ACTUALTEXT
    paint = pymupdf.mupdf.FZ_STEXT_FILLED | pymupdf.mupdf.FZ_STEXT_STROKED
    to_pixels = page.rotation_matrix * page.rect.torect(pixmap.irect)
    blocks = page.get_text("dict", flags=flags, sort=True)["blocks"]
    for block in blocks:
        for line in block["lines"]:
            parts = []
            for span in line["spans"]:
                if not span.get("alpha") or not span.get("char_flags", 0) & paint:
                    continue  # Neither filled nor stroked, or transparent.
                rect = pymupdf.Rect(span["bbox"]) * to_pixels
                if pixmap.color_topusage(clip=rect)[0] < 1:
                    parts.append(span["text"])
            text = unicodedata.normalize("NFC", "".join(parts))
            text = "".join(c for c in text if unicodedata.category(c) != "Cf")
            if normalized := " ".join(text.split()):
                yield normalized


def flatten(source, target, *, text_target=None):
    # Only rendered pixels go into the PDF. Derive plain text from the same
    # Letter pages for both systems, never from the private generator export.
    import pymupdf

    lines = []
    with pymupdf.open(source) as original, pymupdf.open() as copy:
        for page in original:
            pixmap = page.get_pixmap(dpi=144)
            out = copy.new_page(width=page.rect.width, height=page.rect.height)
            out.insert_image(out.rect, pixmap=pixmap)
            if text_target:
                lines.extend(visible_lines(page, pixmap))
        copy.save(target, deflate=True)
    if text_target:
        check(lines, "No visible selectable text in Letter PDF")
        text_target.write_text("\n".join(lines) + "\n", encoding="utf-8")


def review_hashes(folder):
    files = ["key.json"]
    for trial in TRIALS:
        blind = folder / trial / "blind"
        files.extend(str(p.relative_to(folder)) for p in blind.rglob("*") if p.is_file())
    return hashes(folder, files)


def trial_packet(root, stage, trial, panel, runs, key):
    rng = secrets.SystemRandom()
    blind = stage / trial / "blind"
    blind.mkdir(parents=True)
    votes = {}
    for case in rng.sample(list(panel.jobs), len(panel.jobs)):
        pair = f"{case}/{trial}"
        if any(blocked(run) for run in runs[pair].values()):
            continue
        token = secrets.token_hex(8)
        check(token not in key, "Duplicate review ID")
        order = rng.sample(panel.comparison, 2)
        key[token] = {"pair": pair, "A": order[0], "B": order[1]}
        folder = blind / token
        folder.mkdir()
        (folder / "posting.txt").write_text(panel.jobs[case].posting, encoding="utf-8")
        votes[token] = {"interview": None}
        for label, system in zip("AB", order, strict=True):
            source = root / pair / system
            flatten(
                source / "letter.pdf",
                folder / f"{label}-letter.pdf",
                text_target=folder / f"{label}.txt",
            )
            flatten(source / "a4.pdf", folder / f"{label}-a4.pdf")
            votes[token][label] = dict.fromkeys(Scores.model_fields)
    save(blind / "ballot.json", {"reviewer": None, "votes": dict(sorted(votes.items()))})


def packet(root):
    panel = frozen(root)
    runs = pairs(root, panel)
    dest = root / "review"
    check(not dest.exists(), "Already blinded")
    with TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp)
        key = {}
        for trial in panel.trials:
            trial_packet(root, stage, trial, panel, runs, key)
        save(stage / "key.json", {"runs": fingerprint(runs), "key": key})
        save(stage / "checks.json", review_hashes(stage))
        stage.rename(dest)


def results(root, panel, runs):
    folder = root / "review"
    check(load(folder / "checks.json") == review_hashes(folder), "Review materials changed")
    data = load(folder / "key.json")
    check(data["runs"] == fingerprint(runs), "Runs or audits changed")
    key = data["key"]
    decisions = {}
    for trial in panel.trials:
        subset = {k: v for k, v in key.items() if v["pair"].endswith(f"/{trial}")}
        decisions.update(trial_results(folder / trial, subset, panel.comparison))
    return decisions


def trial_results(folder, key, systems):
    if not key:
        return {}
    ballots = [load(folder / f"{i}.json", Ballot) for i in (1, 2, 3)]
    check(len({b.reviewer for b in ballots}) == 3, "Need three distinct reviewers")
    check(all(b.votes.keys() == key.keys() for b in ballots), "Incomplete or unknown votes")
    decisions = {}
    for token, labels in key.items():
        votes = [b.votes[token] for b in ballots]
        counts = Counter(labels.get(v.interview, "tie") for v in votes)
        winner = next((s for s in systems if counts[s] >= 2), "tie")
        totals = {
            labels[k]: sum(sum(getattr(v, k).model_dump().values()) for v in votes) for k in "AB"
        }
        delta = totals[systems[0]] - totals[systems[1]]
        decisions[labels["pair"]] = dict(
            majority=winner,
            votes=dict(counts),
            means={s: n / 3 for s, n in totals.items()},
            paired_advantage=delta / 3,
            difference_sum=delta,
        )
    return decisions


def assess(job, group, decision, systems=SYSTEMS):
    issues = [f"{s}.{reason}" for s, run in group.items() for reason in blocked(run)]
    candidate, reference = systems
    a, b = group[candidate], group[reference]
    if not is_screen(systems) and a["active_minutes"] > b["active_minutes"]:
        issues.append("effort")
    if is_screen(systems) and not b["failure"]:
        issues.extend(f"{reference}.{k}" for k in ("letter_ok", "a4_ok") if not b[k])
    if not a["failure"]:
        issues.extend(k for k in ("complete_sections", "letter_ok", "a4_ok") if not a[k])
        if a["mandatory_edits"]:
            issues.append("mandatory_edits")
    row = dict(runs=group, issues=issues, majority="ineligible")
    if not a["failure"] and not b["failure"]:
        shown = {
            s: {k for k, level in run["duties"].items() if level == "demonstrated"}
            for s, run in group.items()
        }
        row["demonstrated"] = {s: len(d) for s, d in shown.items()}
        missing = shown[reference] - shown[candidate]
        row["lost_essential"] = sorted(k for k in missing if job.duties[k].essential)
        if row["lost_essential"] or (
            not is_screen(systems) and len(shown[candidate]) < len(shown[reference])
        ):
            issues.append("coverage")
    return row | decision


def summarize(trial, rows, systems=SYSTEMS):
    counts = Counter(r["majority"] for r in rows.values())
    candidate, reference = systems
    wins, losses, n = counts[candidate], counts[reference], len(rows)
    valid = n - counts["ineligible"]
    delta = sum(r.get("difference_sum", 0) for r in rows.values())
    breakdown = {}
    if systems != SYSTEMS:
        fallback_wins = sum(
            r["majority"] == candidate and r["runs"][candidate]["fallback"] for r in rows.values()
        )
        breakdown = dict(draft_wins=wins - fallback_wins, fallback_wins=fallback_wins)
    if is_screen(systems):
        target = n == 3 and breakdown["draft_wins"] >= 2
    elif trial == "actual":
        target = 5 * wins >= 4 * n and 2 * delta >= 3 * n
    else:
        target = wins >= losses and delta >= 0
    return dict(
        jobs=n,
        wins=wins,
        losses=losses,
        ties=counts["tie"],
        ineligible=n - valid,
        reviewed_pairs=valid,
        reviewed_mean_advantage=delta / (3 * valid) if valid else None,
        fallbacks={s: sum(r["runs"][s]["fallback"] for r in rows.values()) for s in systems},
        failures={s: sum(bool(r["runs"][s]["failure"]) for r in rows.values()) for s in systems},
        meets_rule=valid == n and target and all(not r["issues"] for r in rows.values()),
        cases=rows,
        **breakdown,
    )


def score(root):
    panel = frozen(root)
    runs = pairs(root, panel)
    decisions = results(root, panel, runs)
    trials = {}
    for trial in panel.trials:
        rows = {
            case: assess(
                job, runs[f"{case}/{trial}"], decisions.get(f"{case}/{trial}", {}), panel.comparison
            )
            for case, job in panel.jobs.items()
        }
        trials[trial] = summarize(trial, rows, panel.comparison)
    eligible = panel.split == "holdout" and len(panel.jobs) >= 10
    report = dict(
        split=panel.split,
        eligible_panel=eligible,
        systems={
            s: dict(model=x.model, setup_minutes=x.setup_minutes) for s, x in panel.systems.items()
        },
        passes=eligible and all(t["meets_rule"] for t in trials.values()),
        trials=trials,
    )
    if panel.comparison not in HISTORICAL:
        for name, settings in panel.systems.items():
            report["systems"][name]["workflow"] = settings.model_dump()["workflow"]
    if is_screen(panel.comparison):
        report["screen_passes"] = trials["matched"]["meets_rule"]
    if panel.comparison == HOLDOUT or panel.pilot_sha256 is not None:
        report["pilot_sha256"] = panel.pilot_sha256
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    for command in (freeze, record, packet, score):
        sub = commands.add_parser(command.__name__)
        sub.set_defaults(command=command)
        sub.add_argument("root", type=Path)
        if command is freeze:
            sub.add_argument("source", type=Path)
            sub.add_argument("--pilot", type=Path, help="Passed candidate screen for a holdout")
        if command is record:
            sub.add_argument("case")
            sub.add_argument("trial", choices=TRIALS)
            sub.add_argument("system", help="Exact system ID from the frozen panel")
    args = vars(parser.parse_args())
    os.umask(0o077)
    try:
        result = args.pop("command")(**args)
    except (ValueError, OSError, ImportError, RuntimeError) as exc:
        parser.error(str(exc))
    if result is not None:
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
