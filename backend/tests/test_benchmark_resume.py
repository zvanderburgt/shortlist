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


def update(path, **values):
    path.write_text(json.dumps(bench.load(path) | values))


def start(tmp_path, data):
    root = tmp_path / "cases"
    source = tmp_path / "source.json"
    bench.save(source, data)
    bench.freeze(root, source)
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


def complete(tmp_path, monkeypatch, n=1, failures=(), *, data=None, exports=None):
    def fake_flatten(src, dest, *, text_target=None):
        dest.write_bytes(src.read_bytes())
        if text_target:
            text_target.write_text("Ran a drill")

    if not exports:
        monkeypatch.setattr(bench, "flatten", fake_flatten)
    data = data or panel(n)
    root = start(tmp_path, data)
    for case, trial, system in product(data["jobs"], bench.TRIALS, bench.SYSTEMS):
        folder = root / case / trial / system
        failed = (case, trial, system) in failures
        attempt(folder, "timeout" if failed else None)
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


def review(root):
    bench.packet(root)
    folder = root / "review"
    key = bench.load(folder / "key.json")["key"]
    for trial in bench.TRIALS:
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
                a, b = sorted("AB", key=lambda label: labels[label] != "shortlist")
                vote["interview"] = (
                    [a, a, b] if trial == "actual" and int(case[3:]) < 8 else [a, b, "tie"]
                )[i]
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
