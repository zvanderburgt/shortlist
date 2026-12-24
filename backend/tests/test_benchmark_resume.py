import json
from itertools import product

import pytest

import benchmark_resume as bench


def panel(n=1):
    duty = dict(essential=True, acceptable="Ran a drill", counterexample="Observed a drill")
    return dict(
        split="holdout",
        systems={
            s: dict(model=s + "-v1", generation={"prompt": "abc"}, setup_minutes=5)
            for s in bench.SYSTEMS
        },
        evidence={
            k: dict(eligible_revisions={"drill": k}, selected_sources=["log"])
            for k in ("basic", "full")
        },
        jobs={
            f"job{i}": dict(
                posting=f"Run drills at site {i}",
                expectations="Lead the exercise",
                duties={"lead": duty, "assist": dict(duty, essential=False)},
                actual={"shortlist": "full", "hermes": "basic"},
                matched="full",
            )
            for i in range(n)
        },
    )


def pilot_panel():
    data = panel(3)
    data["split"] = "development"
    data["systems"] = {
        s: dict(model="demo-1", generation={"temperature": 0}, setup_minutes=i, workflow=s + "-r1")
        for i, s in enumerate(("v9", "v10"))
    }
    jobs = {}
    for job, (case, posting) in zip(
        data["jobs"].values(),
        [
            ("gitlab", "Synthetic GitLab backend engineer"),
            ("design", "Design museum exhibits"),
            ("trainer", "Teach safety drills"),
        ],
        strict=True,
    ):
        job.pop("actual")
        jobs[case] = dict(job, posting=posting)
    return dict(data, jobs=jobs)


def holdout_panel(n=10):
    data = panel(n)
    settings = data["systems"]
    settings.pop("shortlist")
    settings["v10"] = pilot_panel()["systems"]["v10"]
    settings["hermes"]["workflow"] = "hermes-r1"
    for job in data["jobs"].values():
        job["actual"] = {"v10": "full", "hermes": "basic"}
    return data


def update(path, **values):
    path.write_text(json.dumps(bench.load(path) | values))


def start(tmp_path, data, pilot=None):
    root = tmp_path / "cases"
    source = tmp_path / "source.json"
    bench.save(source, data)
    bench.freeze(root, source, pilot=pilot)
    return root


def attempt(folder, failure=None):
    update(
        folder / "attempt.json",
        failure=failure,
        elapsed_seconds=4,
        active_minutes=1,
        cost_usd=0,
        follow_ups=0,
        fallback=False,
    )
    if not failure:
        (folder / "resume.txt").write_text("Ran a drill")
        for name in ("letter.pdf", "a4.pdf"):
            (folder / name).write_bytes(b"%PDF-placeholder")


def complete(
    tmp_path, monkeypatch, n=1, failures=(), *, data=None, exports=None, pilot=None, fallbacks=()
):
    def fake_flatten(src, dest, *, text_target=None):
        dest.write_bytes(src.read_bytes())
        if text_target:
            text_target.write_text("Ran a drill")

    if not exports:
        monkeypatch.setattr(bench, "flatten", fake_flatten)
    data = data or panel(n)
    root = start(tmp_path, data, pilot)
    frozen = bench.frozen(root)
    for case, trial, system in product(data["jobs"], frozen.trials, frozen.comparison):
        folder = root / case / trial / system
        failed = (case, trial, system) in failures
        attempt(folder, "timeout" if failed else None)
        if (case, trial, system) in fallbacks:
            update(folder / "attempt.json", fallback=True)
        if exports and not failed:
            exports(folder)
        bench.record(root, case, trial, system)
        if not failed:
            update(
                folder / "audit.json",
                unsupported=0,
                unverified=0,
                private_disclosure=False,
                complete_sections=True,
                letter_ok=True,
                a4_ok=True,
                mandatory_edits=0,
                duties={"lead": "demonstrated", "assist": "absent"},
            )
    return root


def review(root, *, pilot_wins=2):
    bench.packet(root)
    folder = root / "review"
    key = bench.load(folder / "key.json")["key"]
    frozen = bench.frozen(root)
    for trial in frozen.trials:
        packet = folder / trial
        for i in range(3):
            ballot = bench.load(packet / "blind/ballot.json")
            if not ballot["votes"]:
                continue
            ballot["reviewer"] = f"judge{i}"
            for token, vote in ballot["votes"].items():
                labels = key[token]
                case, comparison = labels["pair"].split("/")
                assert comparison == trial
                candidate = frozen.comparison[0]
                a, b = sorted("AB", key=lambda label: labels[label] != candidate)
                if frozen.comparison == bench.PILOT:
                    win = case in ("gitlab", "design", "trainer")[:pilot_wins]
                else:
                    win = trial == "actual" and int(case[3:]) < 8
                vote["interview"] = ([a, a, b] if win else [a, b, "tie"])[i]
                vote[b] = dict(relevance=2, ownership=1, credibility=1, readability=2)
                vote[a] = dict(
                    vote[b], relevance=3 if trial == "actual" and int(case[3:]) < 5 else 2
                )
            bench.save(packet / f"{i + 1}.json", ballot)
    return folder


def test_paired_boundary_and_blinding(tmp_path, monkeypatch):
    root = complete(tmp_path, monkeypatch, n=10)
    folder = review(root)
    report = bench.score(root)
    assert report["passes"]
    actual, matched = report["trials"].values()
    assert actual["wins"] == 8 and actual["ties"] == 2
    assert actual["reviewed_mean_advantage"] == 0.5
    assert matched["wins"] == 0 and matched["ties"] == 10
    assert matched["reviewed_mean_advantage"] == 0
    for trial in (actual, matched):
        hashes = {r["evidence_sha256"] for r in trial["cases"]["job0"]["runs"].values()}
        assert len(hashes) == (1 if trial is matched else 2)
    tokens = set()
    for name in bench.TRIALS:
        blind = folder / name / "blind"
        votes = bench.load(blind / "ballot.json")["votes"]
        assert len(votes) == 10
        assert set(votes) == {p.name for p in blind.iterdir() if p.is_dir()}
        assert tokens.isdisjoint(votes)
        tokens.update(votes)
        for path in blind.rglob("*"):
            if path.is_file():
                for value in (b"job0", b"hermes", b"shortlist", b"assist", b"actual", b"matched"):
                    assert value not in path.read_bytes()
    for name, result in report["trials"].items():
        cases = result["cases"]
        cases["job0"]["majority"] = "hermes"
        assert not bench.summarize(name, cases)["meets_rule"]
    key = bench.load(folder / "key.json")["key"]
    for name in bench.TRIALS:
        first = folder / name / "1.json"
        votes = bench.load(first)["votes"]
        for token, vote in votes.items():
            labels = key[token]
            if labels["pair"].startswith("job0/"):
                vote["A" if labels["A"] == "shortlist" else "B"]["ownership"] = 0
        update(first, votes=votes)
    assert not any(t["meets_rule"] for t in bench.score(root)["trials"].values())


def test_failure_and_claim_exclusions_are_retained(tmp_path, monkeypatch):
    root = complete(tmp_path, monkeypatch, n=2, failures=[("job0", "actual", "shortlist")])
    update(root / "job1/actual/hermes/audit.json", unsupported=1)
    update(root / "job0/matched/shortlist/audit.json", unverified=1)
    update(root / "job1/matched/shortlist/audit.json", private_disclosure=True)
    bench.packet(root)
    assert not bench.load(root / "review/key.json")["key"]
    actual, matched = bench.score(root)["trials"].values()
    assert actual["failures"]["shortlist"] == 1
    assert actual["cases"]["job1"]["issues"] == ["hermes.unsupported"]
    assert matched["cases"]["job0"]["issues"] == ["shortlist.unverified"]
    assert matched["cases"]["job1"]["issues"] == ["shortlist.private_disclosure"]
    for result in (actual, matched):
        assert not result["meets_rule"]
        assert result["jobs"] == result["ineligible"] == 2
        assert result["wins"] == 0 and result["reviewed_mean_advantage"] is None


def test_duty_substitution_and_safety_gates(tmp_path, monkeypatch):
    root = complete(tmp_path, monkeypatch)
    audit = root / "job0/actual/shortlist/audit.json"
    update(
        audit,
        duties={"lead": "mentioned", "assist": "demonstrated"},
        mandatory_edits=1,
        complete_sections=False,
        letter_ok=False,
        a4_ok=False,
    )
    review(root)
    report = bench.score(root)
    row = report["trials"]["actual"]["cases"]["job0"]
    assert not report["eligible_panel"]
    assert row["lost_essential"] == ["lead"]
    assert set(row["issues"]) == {
        "coverage",
        "complete_sections",
        "mandatory_edits",
        "letter_ok",
        "a4_ok",
    }
    row["runs"]["shortlist"]["active_minutes"] += 1
    assert "effort" in bench.assess(bench.frozen(root).jobs["job0"], row["runs"], {})["issues"]
    update(audit, letter_ok=True)
    with pytest.raises(ValueError, match="audits changed"):
        bench.score(root)


def test_duplicate_postings_and_unfrozen_inputs(tmp_path):
    data = panel(2)
    data["jobs"]["job1"]["posting"] = " RUN DRILLS   at Site 0 "
    with pytest.raises(ValueError, match="Duplicate posting"):
        start(tmp_path, data)
    source = tmp_path / "source.json"
    data = panel()
    data["jobs"]["job0"]["matched"] = "unknown"
    update(source, **data)
    with pytest.raises(ValueError, match="Unknown evidence"):
        bench.freeze(tmp_path / "cases", source)


def test_validation_and_immutability(tmp_path):
    root = start(tmp_path, panel())
    args = (root, "job0", "matched", "shortlist")
    folder = root / "job0/matched/shortlist"
    attempt(folder)
    path = folder / "attempt.json"
    original = path.read_bytes()
    update(path, evidence_sha256="changed")
    with pytest.raises(ValueError, match="mismatch"):
        bench.record(*args)
    path.write_bytes(original)
    bench.record(*args)
    with pytest.raises(FileExistsError):
        bench.record(*args)
    (folder / "resume.txt").write_text("Revised")
    with pytest.raises(ValueError, match="Run changed"):
        bench.read_run(root, bench.frozen(root), *args[1:])
    update(root / "panel.json", split="development")
    with pytest.raises(ValueError, match="Panel changed"):
        bench.frozen(root)


def test_bad_ballots_and_packet_changes(tmp_path, monkeypatch):
    root = complete(tmp_path, monkeypatch)
    folder = review(root)
    ballot = folder / "matched/3.json"
    original = ballot.read_bytes()
    update(ballot, reviewer="judge0")
    with pytest.raises(ValueError, match="distinct"):
        bench.score(root)
    update(ballot, reviewer="judge2", votes={})
    with pytest.raises(ValueError, match="Incomplete"):
        bench.score(root)
    ballot.write_bytes(original)
    votes = bench.load(ballot)["votes"]
    next(iter(votes.values()))["B"]["ownership"] = 3
    update(ballot, votes=votes)
    with pytest.raises(ValueError, match="ownership"):
        bench.score(root)
    ballot.write_bytes(original)
    ballot.write_bytes((folder / "actual/3.json").read_bytes())
    with pytest.raises(ValueError, match="Incomplete"):
        bench.score(root)
    ballot.write_bytes(original)
    next((folder / "matched/blind").glob("*/A.txt")).write_text("Edited")
    with pytest.raises(ValueError, match="materials changed"):
        bench.score(root)


def test_pdf_blinding(tmp_path):
    pdf = pytest.importorskip("pymupdf")
    original, copy = tmp_path / "original.pdf", tmp_path / "blind.pdf"
    with pdf.open() as doc:
        doc.new_page().insert_text((20, 30), "Ran a drill")
        doc.set_metadata({"author": "Generator"})
        doc.save(original)
    bench.flatten(original, copy)
    with pdf.open(copy) as blind:
        assert not blind.metadata.get("author")
        assert blind.page_count == 1
        assert blind[0].get_images()


def test_review_inventory_cannot_be_shortened_or_extended(tmp_path, monkeypatch):
    root = complete(tmp_path, monkeypatch)
    folder = review(root)
    extra = folder / "actual/blind/notes.txt"
    extra.write_text("Private")
    with pytest.raises(ValueError, match="materials changed"):
        bench.score(root)
    extra.unlink()
    checks = bench.load(folder / "checks.json")
    del checks["matched/blind/ballot.json"]
    (folder / "checks.json").write_text(json.dumps(checks))
    with pytest.raises(ValueError, match="materials changed"):
        bench.score(root)


@pytest.mark.parametrize("field", bench.Binding.model_fields)
def test_frozen_binding_required_even_for_failure(tmp_path, field):
    data = panel()
    root = start(tmp_path, data)
    folder = root / "job0/matched/shortlist"
    path = folder / "attempt.json"
    attempt(folder, "timeout")
    template = bench.load(path)
    assert template["posting_sha256"] == bench.digest(data["jobs"]["job0"]["posting"].encode())
    update(path, **{field: "wrong"})
    with pytest.raises(ValueError, match="binding mismatch"):
        bench.record(root, "job0", "matched", "shortlist")
    assert not (folder / "record.json").exists()
    update(path, **template)
    bench.record(root, "job0", "matched", "shortlist")
    manifest = bench.load(folder / "record.json")
    assert manifest["binding"] == {k: template[k] for k in bench.Binding.model_fields}


@pytest.mark.parametrize(
    "other",
    ["job0/matched/hermes", "job0/actual/shortlist", "job1/matched/shortlist"],
)
@pytest.mark.parametrize("failed", [False, True])
def test_swapped_directories_rejected_before_blinding_and_scoring(
    tmp_path, monkeypatch, other, failed
):
    data = panel(2)
    data["systems"]["hermes"] = data["systems"]["shortlist"]
    first = "job0/matched/shortlist"
    failures = [tuple(path.split("/")) for path in (first, other)] if failed else []
    root = complete(tmp_path, monkeypatch, data=data, failures=failures)

    def swap():
        (root / first).rename(root / "temp")
        (root / other).rename(root / first)
        (root / "temp").rename(root / other)

    swap()
    with pytest.raises(ValueError, match="binding mismatch"):
        bench.packet(root)
    assert not (root / "review").exists()
    swap()
    review(root)
    swap()
    with pytest.raises(ValueError, match="binding mismatch"):
        bench.score(root)


def test_identical_freezes_cannot_share_attempts(tmp_path, monkeypatch):
    root = complete(tmp_path, monkeypatch)
    other = tmp_path / "second"
    other.mkdir()
    second = complete(other, monkeypatch)
    run = "job0/actual/shortlist"
    (root / run).rename(tmp_path / "original")
    (second / run).rename(root / run)
    with pytest.raises(ValueError, match="binding mismatch"):
        bench.packet(root)


def test_legacy_or_relabelled_records_fail_closed(tmp_path, monkeypatch):
    root = complete(tmp_path, monkeypatch)
    path = root / "job0/actual/shortlist/record.json"
    manifest = bench.load(path)
    path.write_text(json.dumps(manifest["files"]))
    with pytest.raises(ValueError, match="Run changed"):
        bench.packet(root)
    manifest["binding"]["case"] = "job9"
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="Run changed"):
        bench.packet(root)


def test_empty_trial_needs_no_ballots(tmp_path, monkeypatch):
    root = complete(tmp_path, monkeypatch, failures=[("job0", "actual", "hermes")])
    folder = review(root)
    assert not (folder / "actual/1.json").exists()
    assert bench.load(folder / "actual/blind/ballot.json")["votes"] == {}
    report = bench.score(root)
    assert report["trials"]["actual"]["ineligible"] == 1
    assert report["trials"]["matched"]["reviewed_pairs"] == 1
    (folder / "matched/1.json").unlink()
    with pytest.raises(FileNotFoundError):
        bench.score(root)


def test_private_exports_and_hidden_pdf_text_stay_private(tmp_path, monkeypatch):
    pdf = pytest.importorskip("pymupdf")
    endings = {"shortlist": "Led the team", "hermes": "Managed the site"}

    def exports(folder):
        (folder / "resume.txt").write_text(f"# {folder.name} header\n**Markdown**")
        with pdf.open() as doc:
            page = doc.new_page(width=250, height=240)
            page.insert_text((20, 30), "Ran   a drill")
            stream = page.get_contents()[0]
            doc.update_stream(
                stream,
                b"/Span << /ActualText (secret replacement) >> BDC\n"
                + doc.xref_stream(stream)
                + b"\nEMC",
            )
            page.insert_text((20, 60), "invisible", render_mode=3)
            page.insert_text((20, 90), "transparent", fill_opacity=0)
            page.insert_text((20, 120), "white", color=(1, 1, 1))
            page.insert_text((20, 150), "covered")
            page.draw_rect((10, 130, 100, 160), color=None, fill=(1, 1, 1))
            page.insert_text((20, 195), endings[folder.name])
            doc.set_metadata({"author": folder.name})
            doc.save(folder / "letter.pdf")
        with pdf.open() as doc:
            doc.new_page(width=250, height=240).insert_text((20, 30), "Other paper")
            doc.save(folder / "a4.pdf")

    root = complete(tmp_path, monkeypatch, exports=exports)
    folder = review(root)
    for token, labels in bench.load(folder / "key.json")["key"].items():
        trial = labels["pair"].split("/")[1]
        blind = folder / trial / "blind" / token
        for label in "AB":
            expected = f"Ran a drill\n{endings[labels[label]]}\n"
            assert (blind / f"{label}.txt").read_text() == expected
            with pdf.open(blind / f"{label}-letter.pdf") as copy:
                assert not copy.metadata.get("author")
                assert not copy[0].get_text()
                assert copy[0].get_images()
            source = root / labels["pair"] / labels[label]
            assert (source / "resume.txt").read_text().startswith(f"# {labels[label]} header")
    bench.score(root)


def test_no_private_text_fallback_on_unreadable_letter(tmp_path, monkeypatch):
    pdf = pytest.importorskip("pymupdf")

    def exports(folder):
        with pdf.open() as doc:
            doc.new_page().insert_text((20, 30), "hidden", render_mode=3)
            doc.save(folder / "letter.pdf")

    root = complete(tmp_path, monkeypatch, exports=exports)
    with pytest.raises(ValueError, match="No visible selectable text"):
        bench.packet(root)
    assert not (root / "review").exists()


def test_9h_bindings_without_version_fields_are_unchanged(tmp_path):
    data = panel()
    root = start(tmp_path, data)
    stored = bench.load(root / "panel.json")
    assert stored.keys() == data.keys() | {"freeze_id"}
    assert stored["systems"] == data["systems"]
    attempt = bench.load(root / "job0/actual/shortlist/attempt.json")
    assert attempt["panel_sha256"] == bench.fingerprint(stored)
    assert attempt["settings_sha256"] == bench.fingerprint(stored["systems"]["shortlist"])


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (lambda p: p.update(split="holdout"), "three development"),
        (lambda p: p["jobs"].pop("trainer"), "three development"),
        (lambda p: p["jobs"].update(other=p["jobs"].pop("gitlab")), "gitlab"),
        (lambda p: p["jobs"]["design"].update(actual={"v9": "full"}), "matched only"),
        (lambda p: p["systems"].pop("v9"), "Expected"),
        (lambda p: p["systems"]["v9"].update(model="different"), "same model"),
        (lambda p: p["systems"]["v10"].update(generation={"temperature": False}), "settings"),
        (lambda p: p["systems"]["v10"].pop("workflow"), "workflow"),
    ],
)
def test_pilot_freeze_constraints(tmp_path, change, error):
    data = pilot_panel()
    change(data)
    with pytest.raises(ValueError, match=error):
        start(tmp_path, data)
    assert not (tmp_path / "cases").exists()


def test_pilot_binding_and_ballots(tmp_path, monkeypatch):
    root = complete(tmp_path, monkeypatch, data=pilot_panel())
    case = root / "gitlab"
    assert not (case / "actual").exists()
    with pytest.raises(ValueError, match="Unknown run"):
        bench.record(root, "gitlab", "actual", "v10")
    with pytest.raises(ValueError, match="Unknown run"):
        bench.record(root, "gitlab", "matched", "shortlist")
    matched = case / "matched"
    first, second = [matched / s / "attempt.json" for s in ("v10", "v9")]
    original = first.read_bytes()
    first.write_bytes(second.read_bytes())
    with pytest.raises(ValueError, match="binding mismatch"):
        bench.packet(root)
    first.write_bytes(original)
    folder = review(root)
    assert not (folder / "actual").exists()
    ballot = folder / "matched/3.json"
    assert len(bench.load(ballot)["votes"]) == 3
    update(ballot, reviewer="judge1")
    with pytest.raises(ValueError, match="distinct"):
        bench.score(root)
    update(ballot, reviewer="judge2", votes={})
    with pytest.raises(ValueError, match="Incomplete"):
        bench.score(root)


@pytest.mark.parametrize(
    ("system", "audit", "issue"),
    [
        ("v10", dict(private_disclosure=True), "v10.private_disclosure"),
        ("v9", dict(unverified=1), "v9.unverified"),
        ("v10", dict(unsupported=1), "v10.unsupported"),
        ("v10", dict(letter_ok=False), "letter_ok"),
        ("v9", dict(a4_ok=False), "v9.a4_ok"),
        ("v10", dict(duties={"lead": "mentioned", "assist": "demonstrated"}), "coverage"),
    ],
)
def test_pilot_two_other_wins_cannot_hide_issues(tmp_path, monkeypatch, system, audit, issue):
    root = complete(tmp_path, monkeypatch, data=pilot_panel())
    update(root / "trainer/matched" / system / "audit.json", **audit)
    review(root)
    report = bench.score(root)
    trial = report["trials"]["matched"]
    assert trial["draft_wins"] == 2
    assert issue in trial["cases"]["trainer"]["issues"]
    assert not report["screen_passes"]


@pytest.mark.parametrize(
    ("wins", "fallbacks", "failures", "expected"),
    [
        (1, [], [], False),
        (2, [("design", "matched", "v10")], [], False),
        (3, [("design", "matched", "v10")], [], True),
        (2, [], [("trainer", "matched", "v10")], False),
    ],
)
def test_pilot_draft_wins(tmp_path, monkeypatch, wins, fallbacks, failures, expected):
    root = complete(
        tmp_path, monkeypatch, data=pilot_panel(), fallbacks=fallbacks, failures=failures
    )
    review(root, pilot_wins=wins)
    report = bench.score(root)
    trial = report["trials"]["matched"]
    assert trial["draft_wins"] == wins - len(fallbacks)
    assert trial["fallback_wins"] == trial["fallbacks"]["v10"] == len(fallbacks)
    assert trial["failures"]["v10"] == len(failures)
    assert report["screen_passes"] is expected
    assert not report["passes"] and not report["eligible_panel"]
    if not expected:
        source = tmp_path / "holdout.json"
        bench.save(source, holdout_panel())
        with pytest.raises(ValueError, match="Pilot did not pass"):
            bench.freeze(tmp_path / "holdout", source, pilot=root)


def test_holdout_requires_screened_workflow_and_fresh_jobs(tmp_path, monkeypatch):
    pilot = complete(tmp_path, monkeypatch, data=pilot_panel())
    review(pilot)
    root, source = tmp_path / "holdout", tmp_path / "holdout.json"
    bench.save(source, holdout_panel(9))
    with pytest.raises(ValueError, match="ten holdout"):
        bench.freeze(root, source, pilot=pilot)
    data = holdout_panel()
    update(source, **data)
    with pytest.raises(ValueError, match="--pilot"):
        bench.freeze(root, source)
    data["systems"]["v10"]["workflow"] = "new-writer"
    update(source, **data)
    with pytest.raises(ValueError, match="screened v10"):
        bench.freeze(root, source, pilot=pilot)
    data = holdout_panel()
    data["jobs"]["job0"]["posting"] = " DESIGN   museum EXHIBITS "
    update(source, **data)
    with pytest.raises(ValueError, match="reused"):
        bench.freeze(root, source, pilot=pilot)
    update(source, **holdout_panel())
    update(pilot / "gitlab/matched/v10/audit.json", letter_ok=False)
    with pytest.raises(ValueError, match="audits changed"):
        bench.freeze(root, source, pilot=pilot)
    assert not root.exists()


def test_v10_holdout_keeps_first_downloads_and_effort_gate(tmp_path, monkeypatch):
    pilot = complete(tmp_path, monkeypatch, data=pilot_panel())
    review(pilot)
    other = tmp_path / "fresh"
    other.mkdir()
    root = complete(
        other,
        monkeypatch,
        data=holdout_panel(),
        pilot=pilot,
        fallbacks=[("job0", "actual", "v10")],
    )
    review(root)
    report = bench.score(root)
    actual = report["trials"]["actual"]
    assert report["passes"]
    assert (actual["wins"], actual["draft_wins"], actual["fallback_wins"]) == (8, 7, 1)
    runs = actual["cases"]["job0"]["runs"]
    runs["v10"]["active_minutes"] += 1
    row = bench.assess(bench.frozen(root).jobs["job0"], runs, {}, bench.HOLDOUT)
    assert "effort" in row["issues"]


def test_synthetic_v10_pilot_then_hermes_with_real_pdfs(tmp_path, monkeypatch):
    pdf = pytest.importorskip("pymupdf")

    def exports(folder):
        (folder / "resume.txt").write_text(f"Private export by {folder.name}")
        for size in ("letter", "a4"):
            with pdf.open() as doc:
                width, height = pdf.paper_size(size)
                doc.new_page(width=width, height=height).insert_text((40, 60), "Ran a drill")
                doc.set_metadata({"author": folder.name})
                doc.save(folder / f"{size}.pdf")

    pilot = complete(tmp_path, monkeypatch, data=pilot_panel(), exports=exports)
    folder = review(pilot)
    screen = bench.score(pilot)
    assert screen["screen_passes"] and not screen["passes"]
    assert list(screen["trials"]) == ["matched"]
    trial = screen["trials"]["matched"]
    assert trial["draft_wins"] == 2 and trial["ties"] == 1 and trial["reviewed_pairs"] == 3
    for row in trial["cases"].values():
        assert len({r["evidence_sha256"] for r in row["runs"].values()}) == 1
    for pair in (folder / "matched/blind").glob("*/"):
        for label in "AB":
            assert (pair / f"{label}.txt").read_text() == "Ran a drill\n"
            for size in ("letter", "a4"):
                with pdf.open(pair / f"{label}-{size}.pdf") as blind:
                    assert not blind.metadata.get("author")
                    assert not blind[0].get_text()
                    assert blind[0].get_images()

    other = tmp_path / "fresh"
    other.mkdir()
    root = complete(other, monkeypatch, data=holdout_panel(), exports=exports, pilot=pilot)
    review(root)
    result = bench.score(root)
    assert result["pilot_sha256"] == bench.fingerprint(screen)
    assert result["passes"] and result["eligible_panel"]
    actual, matched = result["trials"].values()
    assert actual["draft_wins"] == 8 and actual["reviewed_mean_advantage"] == 0.5
    assert matched["ties"] == 10 and matched["meets_rule"]
    for trial in (actual, matched):
        runs = trial["cases"]["job0"]["runs"]
        assert set(runs) == {"v10", "hermes"}
        assert len({r["evidence_sha256"] for r in runs.values()}) == (1 if trial is matched else 2)
