"""Offline compression audit and optional blinded comparison on JSONL snapshots."""

import argparse
import json
import random
from pathlib import Path


def audit(rows, size=len, *, experiments=False, wire=False):
    from app.jobs.compression import Templates, compress

    rows = list(rows)
    random.Random(1).shuffle(rows)
    templates = Templates()
    for row in rows[::2]:
        templates.observe(row, row.get("description_blocks"))
    before = cold = warm = changed = checked = 0
    failures = []
    items = []
    for i, row in enumerate(rows[1::2]):
        text = row["description"]
        blocks = row.get("description_blocks")
        compact = compress(text, blocks, templates=templates, company=row["company"])
        if experiments:
            items.append((row["company"], compact))
        before += size(text)
        cold += size(compress(text, blocks))
        warm += size(compact)
        changed += compact != text
        for passage in row.get("protect", []):
            checked += 1
            if not passage or passage not in text or passage not in compact:
                failures.append(i)
    result = dict(
        held_out=len(rows) // 2,
        original=before,
        stateless=cold,
        with_templates=warm,
        changed=changed,
        protected_spans=checked,
        failed_rows=failures,
    )

    if experiments:
        result["historical_sections"] = section_probe(rows, size, templates.sections)
        result["template_probe"] = template_probe(rows, size)
        result["shared_text"] = {
            label: batch_experiment(items, size, window)
            for label, window in (("shuffled", 1), ("nearby", 32), ("all", len(items) or 1))
        }
    if wire:
        result["wire"] = wire_probe(rows, templates, size)
    return result


def section_probe(rows, size, history):
    """Compare named sections to an independent employer history."""
    from app.jobs.compression import digest, employer, lines_for, named_sections, protected_section

    structured = matches = guarded = potential = flagged = 0
    for row in rows[1::2]:
        company = employer(row["company"])
        lines = lines_for(row["description"], row.get("description_blocks"))
        structured += len(lines) > 1
        for section in named_sections(lines):
            if not history.matches(company, digest(section)):
                continue
            matches += 1
            if protected_section(section):
                guarded += 1
                continue
            potential += size(section)
            flagged += any(p in section or section in p for p in row.get("protect", []))
    return dict(
        structured_rows=structured,
        repeated_sections=matches,
        protected_sections=guarded,
        candidate_size=potential,
        flagged_candidates=flagged,
    )


def wire_probe(rows, templates, size):
    """Replay initial review packing without any model, profile, or database calls."""
    from collections import deque
    from itertools import islice
    from types import SimpleNamespace

    from app.jobs import opportunity
    from app.jobs.compression import employer

    jobs = {}
    candidates = []
    for uid, row in enumerate(rows[1::2]):
        jobs[uid] = SimpleNamespace(posting=row, description_blocks=row.get("description_blocks"))
        candidates.append(
            SimpleNamespace(
                uid=uid,
                first_seen=uid,
                company=employer(row["company"]),
                key=opportunity.posting_key(row),
                values={"fit_detail": {}},
            )
        )
    # Compare against the former ungrouped queue as well as the identical
    # admitted batches. Different packing can change prompt overhead.
    old_queue = deque(opportunity.order_broad(candidates, 0))
    previous = previous_batches = 0
    while old_queue:
        selected = list(islice(old_queue, opportunity.MAX_BATCH))
        _, batch, _ = opportunity.take_batch(selected, jobs, old_queue, [], False, templates)
        _, payload, _, _ = opportunity.request_payload(
            batch, [], False, share=False, nonce=f"{previous_batches:024x}"
        )
        previous += sum(size(m["content"]) for m in payload)
        previous_batches += 1
    plain = actual = shared = batches = raw = 0
    for queue in opportunity.packed_windows(candidates, {}):
        selected = list(islice(queue, opportunity.MAX_BATCH))
        packed, batch, _ = opportunity.take_batch(selected, jobs, queue, [], False, templates)
        nonce = f"{batches:024x}"
        _, original, _, _ = opportunity.request_payload(batch, [], False, share=False, nonce=nonce)
        _, payload, saved, _ = opportunity.request_payload(batch, [], False, nonce=nonce)
        uncompressed = [opportunity.job_fields(jobs[item.uid].posting) for item in packed]
        _, baseline, _, _ = opportunity.request_payload(
            uncompressed, [], False, share=False, nonce=nonce
        )
        raw += sum(size(m["content"]) for m in baseline)
        plain += sum(size(m["content"]) for m in original)
        actual += sum(size(m["content"]) for m in payload)
        shared += bool(saved)
        batches += 1
    return dict(
        previous=previous,
        previous_batches=previous_batches,
        raw=raw,
        plain=plain,
        actual=actual,
        batches=batches,
        shared_batches=shared,
    )


def template_probe(rows, size):
    """Counterfactual only. Measure information loss from relaxing the template rules."""
    from collections import defaultdict

    from app.jobs.compression import _BOUNDARY, _PROTECT, digest

    titles = defaultdict(set)
    occurrences = defaultdict(set)
    for row in rows[::2]:
        company, title = row["company"], row["title"].casefold()
        titles[company].add(title)
        for sentence in _BOUNDARY.split(row["description"]):
            if len(sentence) >= 45:
                occurrences[company, digest(sentence)].add(title)
    results = {}
    for guarded in (True, False):
        total = affected = missing = 0
        for row in rows[1::2]:
            company = row["company"]
            threshold = max(5, len(titles[company]) * 0.4)
            retained = " ".join(
                s
                for s in _BOUNDARY.split(row["description"])
                if len(occurrences.get((company, digest(s)), ())) < threshold
                or (guarded and (_PROTECT.search(s) or len(s) > 600))
            )
            total += size(retained)
            lost = sum(p not in retained for p in row.get("protect", []))
            affected += bool(lost)
            missing += lost
        results["guarded" if guarded else "unrestricted"] = dict(
            size=total, affected_rows=affected, missing_spans=missing
        )
    return results


def shared_size(batch, size):
    """Model exact within-employer references offline. Verify every reconstruction."""
    from app.jobs.compression import shared_passages

    raw = sum(size(text) for _, text in batch)
    shared = shared_passages(batch)
    if shared is None:
        return raw
    common, encoded = shared
    wire = json.dumps(
        {"shared": common, "jobs": encoded},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return min(raw, size(wire))


def batch_experiment(items, size, window):
    """Regroup only within each window. Estimate capacity like initial review."""
    batch = []
    used = 0
    total = batches = 0
    for start in range(0, len(items), window):
        group = items[start : start + window]
        if window > 1:
            group = sorted(group, key=lambda item: item[0])
        for company, text in group:
            if batch and (len(batch) == 8 or used + len(text) // 4 + 40 > 8000):
                total += shared_size(batch, size)
                batches += 1
                batch = []
                used = 0
            batch.append((company, text))
            used += len(text) // 4 + 40
    if batch:
        total += shared_size(batch, size)
        batches += 1
    return dict(size=total, batches=batches)


def compare(rows, folder):
    from benchmark_screening import Item, blind_review

    items = [Item(r["title"], r["description"], 0, False, False) for r in rows]
    baseline = {i for i, r in enumerate(rows) if r["baseline"]}
    opportunity = {i for i, r in enumerate(rows) if r["opportunity"]}
    blind_review(folder, {}, items, baseline, opportunity)
    sizes = dict(
        both=len(baseline & opportunity),
        promoted=len(opportunity - baseline),
        displaced=len(baseline - opportunity),
        neither=len(rows) - len(baseline | opportunity),
    )
    (folder / "sizes.json").write_text(json.dumps(sizes))
    return sizes


def weighted(folder):
    from benchmark_screening import summarize

    sizes = json.loads((folder / "sizes.json").read_text())
    labels = summarize(folder)
    hits = {
        key: size * labels[key]["strong_or_relevant_share"] if size else 0
        for key, size in sizes.items()
    }
    total = sum(hits.values())
    return dict(
        groups=labels,
        estimated_missed_by_both=hits["neither"],
        baseline_recall=(hits["both"] + hits["displaced"]) / total if total else None,
        opportunity_recall=(hits["both"] + hits["promoted"]) / total if total else None,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="JSONL rows or a completed review directory")
    parser.add_argument(
        "--tokens", action="store_true", help="Count o200k_base tokens with tiktoken"
    )
    parser.add_argument(
        "--experiments",
        action="store_true",
        help="Compare offline template deletion and lossless shared-text encoding",
    )
    parser.add_argument(
        "--wire",
        action="store_true",
        help="Replay production initial prompts using backend dependencies",
    )
    parser.add_argument("--review-dir", type=Path, help="Blind sample two equal-spend selections")
    args = parser.parse_args()
    if args.path.is_dir():
        print(json.dumps(weighted(args.path), indent=2))
        return
    rows = [json.loads(line) for line in args.path.read_text().splitlines() if line.strip()]
    if len(rows) < 2:
        parser.error("Need at least two independent posting groups.")
    size = len
    if args.tokens:
        import tiktoken

        encoding = tiktoken.get_encoding("o200k_base")

        def size(text):
            return len(encoding.encode_ordinary(text))

    result = audit(rows, size, experiments=args.experiments, wire=args.wire)
    result["unit"] = "o200k_base" if args.tokens else "characters"
    if args.review_dir:
        result["populations"] = compare(rows, args.review_dir)
    print(json.dumps(result, indent=2))
    if result["failed_rows"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
