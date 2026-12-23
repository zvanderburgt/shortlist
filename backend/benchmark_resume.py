"""Freeze, record, blind and score a private paired résumé panel offline."""

import argparse
import hashlib
import json
import os
import secrets
import unicodedata
from collections import Counter
from functools import cached_property
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

SYSTEMS = ("shortlist", "hermes")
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


class Settings(Schema):
    model: Text
    generation: dict = Field(min_length=1)
    setup_minutes: Amount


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
    actual: dict[str, Code]
    matched: Code


class Panel(Schema):
    split: Literal["development", "holdout"]
    systems: dict[str, Settings]
    evidence: dict[Code, Evidence]
    jobs: dict[Code, Job] = Field(min_length=1)


class FrozenPanel(Panel):
    freeze_id: Code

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


def freeze(root, source):
    check(
        not any((p / ".git").exists() for p in root.resolve().parents),
        "Keep private panels outside version control",
    )
    panel = load(source, Panel)
    check("review" not in panel.jobs, "Reserved case ID: review")
    check(set(panel.systems) == set(SYSTEMS), "Need settings for both systems")
    postings = {" ".join(job.posting.casefold().split()) for job in panel.jobs.values()}
    check(len(postings) == len(panel.jobs), "Duplicate posting")
    for job in panel.jobs.values():
        check(set(job.actual) == set(SYSTEMS), "Need actual evidence for both systems")
        refs = {*job.actual.values(), job.matched}
        check(refs <= panel.evidence.keys(), "Unknown evidence set")
    root.mkdir(mode=0o700, parents=True)
    # Even two freezes of the same source are independent experiments.
    save(root / "panel.json", panel.model_dump() | {"freeze_id": secrets.token_hex(16)})
    save(root / "panel.sha256.json", hashes(root, ["panel.json"]))
    panel = frozen(root)
    for case, trial, system in product(panel.jobs, TRIALS, SYSTEMS):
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
    check(case in panel.jobs and trial in TRIALS and system in SYSTEMS, "Unknown run")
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
        f"{case}/{trial}": {s: read_run(root, panel, case, trial, s) for s in SYSTEMS}
        for case in panel.jobs
        for trial in TRIALS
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
        order = rng.sample(SYSTEMS, 2)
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
        for trial in TRIALS:
            trial_packet(root, stage, trial, panel, runs, key)
        save(stage / "key.json", {"runs": fingerprint(runs), "key": key})
        save(stage / "checks.json", review_hashes(stage))
        stage.rename(dest)


def results(root, runs):
    folder = root / "review"
    check(load(folder / "checks.json") == review_hashes(folder), "Review materials changed")
    data = load(folder / "key.json")
    check(data["runs"] == fingerprint(runs), "Runs or audits changed")
    key = data["key"]
    decisions = {}
    for trial in TRIALS:
        subset = {k: v for k, v in key.items() if v["pair"].endswith(f"/{trial}")}
        decisions.update(trial_results(folder / trial, subset))
    return decisions


def trial_results(folder, key):
    if not key:
        return {}
    ballots = [load(folder / f"{i}.json", Ballot) for i in (1, 2, 3)]
    check(len({b.reviewer for b in ballots}) == 3, "Need three distinct reviewers")
    check(all(b.votes.keys() == key.keys() for b in ballots), "Incomplete or unknown votes")
    decisions = {}
    for token, labels in key.items():
        votes = [b.votes[token] for b in ballots]
        counts = Counter(labels.get(v.interview, "tie") for v in votes)
        winner = next((s for s in SYSTEMS if counts[s] >= 2), "tie")
        totals = {
            labels[k]: sum(sum(getattr(v, k).model_dump().values()) for v in votes) for k in "AB"
        }
        decisions[labels["pair"]] = dict(
            majority=winner,
            votes=dict(counts),
            means={s: n / 3 for s, n in totals.items()},
            paired_advantage=(totals["shortlist"] - totals["hermes"]) / 3,
            difference_sum=totals["shortlist"] - totals["hermes"],
        )
    return decisions


def assess(job, group, decision):
    issues = [f"{s}.{reason}" for s, run in group.items() for reason in blocked(run)]
    a, b = group["shortlist"], group["hermes"]
    if a["active_minutes"] > b["active_minutes"]:
        issues.append("effort")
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
        missing = shown["hermes"] - shown["shortlist"]
        row["lost_essential"] = sorted(k for k in missing if job.duties[k].essential)
        if row["lost_essential"] or len(shown["shortlist"]) < len(shown["hermes"]):
            issues.append("coverage")
    return row | decision


def summarize(trial, rows):
    counts = Counter(r["majority"] for r in rows.values())
    wins, losses, n = counts["shortlist"], counts["hermes"], len(rows)
    valid = n - counts["ineligible"]
    delta = sum(r.get("difference_sum", 0) for r in rows.values())
    target = (
        5 * wins >= 4 * n and 2 * delta >= 3 * n
        if trial == "actual"
        else wins >= losses and delta >= 0
    )
    return dict(
        jobs=n,
        wins=wins,
        losses=losses,
        ties=counts["tie"],
        ineligible=n - valid,
        reviewed_pairs=valid,
        reviewed_mean_advantage=delta / (3 * valid) if valid else None,
        fallbacks={s: sum(r["runs"][s]["fallback"] for r in rows.values()) for s in SYSTEMS},
        failures={s: sum(bool(r["runs"][s]["failure"]) for r in rows.values()) for s in SYSTEMS},
        meets_rule=valid == n and target and all(not r["issues"] for r in rows.values()),
        cases=rows,
    )


def score(root):
    panel = frozen(root)
    runs = pairs(root, panel)
    decisions = results(root, runs)
    trials = {}
    for trial in TRIALS:
        rows = {
            case: assess(job, runs[f"{case}/{trial}"], decisions.get(f"{case}/{trial}", {}))
            for case, job in panel.jobs.items()
        }
        trials[trial] = summarize(trial, rows)
    eligible = panel.split == "holdout" and len(panel.jobs) >= 10
    return dict(
        split=panel.split,
        eligible_panel=eligible,
        systems={
            s: dict(model=x.model, setup_minutes=x.setup_minutes) for s, x in panel.systems.items()
        },
        passes=eligible and all(t["meets_rule"] for t in trials.values()),
        trials=trials,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    for command in (freeze, record, packet, score):
        sub = commands.add_parser(command.__name__)
        sub.set_defaults(command=command)
        sub.add_argument("root", type=Path)
        if command is freeze:
            sub.add_argument("source", type=Path)
        if command is record:
            sub.add_argument("case")
            sub.add_argument("trial", choices=TRIALS)
            sub.add_argument("system", choices=SYSTEMS)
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
