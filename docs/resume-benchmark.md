# Paired resume benchmark

## Phase 10E full-draft screen and holdout

The offline CLI uses the frozen system names to select a comparison. Existing
`shortlist` / `hermes` panels and their actual and matched trials keep the
[phase 9A protocol](#phase-9a-paired-first-downloads). Use fresh runs for v10.
The CLI never contacts a generator. The examples and tests below are synthetic
and give no evidence of real interview preference.

For the updated Full draft, the CLI still uses `v10` as the comparison arm
identifier. Start a fresh screen. In `workflow`, identify the v11 writer,
master builder, verifier and page-cut prompt hashes and the implementation
revision. Freeze the same eligible inputs and log the master setup cost once,
then record reuse, verification, cuts and any failed attempts per job. Keep
the master outline fixed for the panel. An earlier screen cannot qualify
a changed workflow for the holdout.

### Freeze three matched development postings

Use the private storage, consent and de-identification rules below. Reserve
the unseen holdout separately before development. Use case ID `gitlab` for
GitLab Intermediate Backend Engineer and choose two unlike postings. The owner
must verify the roles, check for reposts and freeze all duties independently.
The CLI checks the ID, count and normalized text uniqueness. It cannot verify
job identity or diversity.

Save a source like this as `$P/pilot.json`. Replace the examples with the
complete approved postings, rubrics and evidence references. Freeze the same
exact model and `generation` settings (including provider, model parameters
and limits) for both systems. Put each implementation revision and prompt
hashes in its own `workflow` string. Each job has one `matched` reference for
both systems, with the same authorized master, source selection, revisions
and preapproved enrichment. Omit `actual`.

```json
{
  "split": "development",
  "systems": {
    "v10": {"model": "demo-1", "generation": {"temperature": 0}, "workflow": "draft-r1-prompt-a", "setup_minutes": 0},
    "v9": {"model": "demo-1", "generation": {"temperature": 0}, "workflow": "baseline-r1-prompt-b", "setup_minutes": 0}
  },
  "evidence": {
    "approved": {"eligible_revisions": {"f1": "r2", "f2": "r1"}, "selected_sources": ["master-v3", "approved-v1"]}
  },
  "jobs": {
    "gitlab": {
      "posting": "Synthetic GitLab backend role. Maintain API compatibility.",
      "expectations": "Own compatible API changes.",
      "duties": {"api": {"essential": true, "acceptable": "Tested old clients", "counterexample": "Listed REST"}},
      "matched": "approved"
    },
    "design": {
      "posting": "Design accessible museum exhibits.",
      "expectations": "Test exhibits with visitors.",
      "duties": {"test": {"essential": true, "acceptable": "Ran visitor trials", "counterexample": "Attended a trial"}},
      "matched": "approved"
    },
    "trainer": {
      "posting": "Teach emergency response.",
      "expectations": "Lead emergency drills.",
      "duties": {"lead": {"essential": true, "acceptable": "Led drills", "counterexample": "Observed a drill"}},
      "matched": "approved"
    }
  }
}
```

Run from `backend` with PyMuPDF available to the project interpreter.

```bash
umask 077
P="$HOME/private-resumes"
D="$P/v10-dev-01"
.venv/bin/python benchmark_resume.py freeze "$D" "$P/pilot.json"
```

Generate once per frozen attempt in isolated, equivalent starting states.
Use `POST /api/jobs/{id}/tailor?mode=draft` for `v10` and the default
`POST /api/jobs/{id}/tailor` for `v9`. Confirm the actual mode, settings and
inputs against the private trace. Preserve the first download. For v10, read
`validation_report_json.generation.fallback` from the initial version. Map
both `source` and `partial` to `fallback: true` in the attempt, and JSON
`null` to `false`. Keep the run under `v10`, record the reason privately
and never substitute a retry or a separately generated standard version.
Record failures even without a download. Follow [record and audit
once](#record-and-audit-once) for every run.

```bash
# After filling each attempt and saving its first exports
for job in gitlab design trainer; do
  for system in v10 v9; do
    .venv/bin/python benchmark_resume.py record "$D" "$job" matched "$system" || exit 1
  done
done
# After independent audits
.venv/bin/python benchmark_resume.py packet "$D"
# After three blinded returns in review/matched/{1,2,3}.json
.venv/bin/python benchmark_resume.py score "$D" > "$P/v10-dev-01-result.json"
```

Distribute only the checked contents of `review/matched/blind/` using the
[blind ballot procedure](#blind-and-score). Every reviewable job gets three
independent interview votes. Two or three votes win a job. Inspect
`screen_passes`. Development always has `passes: false`.

- Require at least two majority wins by v10 drafts without fallback. `wins`
  includes all v10 majorities. `draft_wins` excludes `fallback_wins`.
  Fallbacks remain in the denominator, audits, votes, costs and effort.
- All three pairs must be eligible. Any failed attempt, unsupported or
  unverified claim, private disclosure or failed Letter/A4 check on either
  side blocks the screen. Require complete approved v10 sections, zero
  mandatory edits and every essential duty demonstrated by v9 preserved
  by v10. Review `lost_essential` per case. Effort and mean score differences
  are descriptive for development.

### Compare the screened workflow with Hermes

Prepare `$P/holdout.json` using the [two-trial schema](#freeze-the-panel)
with `split` set to `holdout` and at least ten fresh jobs. Replace `shortlist`
with `v10` in `systems` and every `actual` map. Copy the screened v10 model,
generation settings and workflow. Record Hermes' own model, settings and
`workflow`. Supply the completed pilot directory. Freeze re-scores the
pilot, rejects reused normalized posting text and binds the pilot report
fingerprint (`pilot_sha256`) into every holdout attempt. Archive both roots.

```bash
H="$P/v10-holdout-01"
.venv/bin/python benchmark_resume.py freeze "$H" "$P/holdout.json" --pilot "$D"
# Repeat for every job, each trial and each system after its first attempt
.venv/bin/python benchmark_resume.py record "$H" j01 actual v10
.venv/bin/python benchmark_resume.py record "$H" j01 actual hermes
.venv/bin/python benchmark_resume.py record "$H" j01 matched v10
.venv/bin/python benchmark_resume.py record "$H" j01 matched hermes
# After all records and audits, collect three returns per trial as below
.venv/bin/python benchmark_resume.py packet "$H"
.venv/bin/python benchmark_resume.py score "$H" > "$P/v10-holdout-01-result.json"
```

Apply the [existing holdout decision](#read-the-proposed-decision) to the
first downloads, including fallbacks. Report draft and fallback wins
separately. A workflow result alone cannot establish draft-only performance.
To exercise both stages offline with generated PDFs and scripted ballots,
run `.venv/bin/python -m pytest tests/test_benchmark_resume.py -k synthetic_v10`
with PyMuPDF installed. If the dependency is staged separately, set
`PYTHONPATH` to that directory before running the commands.

## Phase 9A paired first downloads

Use [the offline CLI](../backend/benchmark_resume.py) from `backend`. It has no
database or provider connection. An independent benchmark owner freezes the
panel **before tuning or seeing outputs**, runs the generators separately and
keeps the inputs, originals, ballots, key and reports in private storage outside
version control. Use only reviewer-approved, de-identified visible content.
Keep contact consent, original roles, dates and qualifications consistent.
Never provide private notes, previous applications or diagnostics to either
generator. Use approved aliases before generation where needed.

Develop on GitLab and two unlike jobs. Reserve a separate `holdout` panel of at
least ten different representative postings, including non-backend roles and
cases with missing evidence. Run both comparisons on every job.

- **actual** uses each system's usual authorized evidence and workflow.
- **matched** uses one common public master and the same approved enrichment.
  Freeze any answers used for enrichment before either matched run. Keep later
  edits, approvals, follow-up answers and retries outside the first-download
  results. A master-only historical comparison is a different experiment.

### Freeze the panel

Save a JSON file like this synthetic development example as
`$HOME/private-resumes/panel.json`. Add jobs by stable opaque ID. Each duty
needs an acceptable example, a counterexample and an essential flag. Use the
posting's responsibilities, independent of Shortlist's own judgment. Include
duties without matching evidence. Record what would count even when missing.

```json
{
  "split": "development",
  "systems": {
    "shortlist": {"model": "demo-s-v1", "generation": {"prompt": "demo-1", "temperature": 0}, "setup_minutes": 0},
    "hermes": {"model": "demo-h-v2", "generation": {"prompt": "demo-2", "temperature": 0}, "setup_minutes": 0}
  },
  "evidence": {
    "base": {"eligible_revisions": {"f1": "r2"}, "selected_sources": ["master-v3"]},
    "plus": {"eligible_revisions": {"f1": "r2", "f2": "r1"}, "selected_sources": ["master-v3", "approved-v1"]}
  },
  "jobs": {
    "j01": {
      "posting": "Coordinate emergency drills for a training centre.",
      "expectations": "Own the exercise and report the result.",
      "duties": {
        "drills": {"essential": true, "acceptable": "Led a drill and recorded outcomes", "counterexample": "Observed a drill"}
      },
      "actual": {"shortlist": "plus", "hermes": "base"},
      "matched": "plus"
    }
  }
}
```

Keep a dated, read-only evidence snapshot keyed by those exact revisions and
source IDs. Use content hashes if IDs can change in place. Record all model
versions, prompt hashes, generation settings and workflow versions under
`model` and `generation`. Exclude credentials. Record one-time setup separately.
Use letters, digits, underscores and hyphens for IDs. The case ID `review` is
reserved. The CLI rejects repeated posting text after case and whitespace
normalization. The owner checks for reposts and development overlap.

```bash
umask 077
P="$HOME/private-resumes"
R="$P/dev-01"
uv run python benchmark_resume.py freeze "$R" "$P/panel.json"
```

The new directory contains the frozen panel, its SHA-256 checksum and one
`attempt.json` template under each `CASE/TRIAL/SYSTEM`. Each freeze gets a
random ID, even when the source is identical. Leave the prefilled fields
unchanged. They bind the attempt to the whole panel (including its freeze ID),
case ID, exact UTF-8 posting, trial, system, authorized evidence revisions and
selected sources, and system settings. Confirm those inputs before running.
The CLI cannot observe what a generator received.

Phase 9H requires a fresh freeze. Earlier unbound attempts, records and
combined review packets cannot be scored with this version. Archive those
experiments intact. Use a new directory and fresh postings for a new holdout.
Never relabel an old export or retry as a new first attempt.

### Record and audit once

For each attempt, put the untouched UTF-8 `resume.txt`, `letter.pdf` and
`a4.pdf` in its directory, e.g. `$R/j01/actual/shortlist`. Print both sizes at
100% without browser headers. Save private traces, model/provider attempts,
tokens, automatic repairs, fallback reasons and variant IDs separately. Fill
the template with cost in USD, elapsed seconds, active user minutes, follow-up
count and a boolean fallback flag. Include automatic retries in that effort.
Leave `failure` null on success. On failure use a short code like `timeout`,
keep any partial files and record the failed attempt immediately. Never rerun
to replace a failure.

```bash
uv run python benchmark_resume.py record "$R" j01 actual shortlist
```

Repeat for Hermes (`hermes`) and both `matched` runs on every job. Each
`record` checks the prefilled fields, saves their binding alongside checksums
of the first files and metrics in `record.json`, and refuses overwrite.
Both `packet` and `score` recheck each binding against the frozen panel and
directory, including failed attempts and runs with identical inputs.
After success, an independent fact checker fills the generated `audit.json`.

- Check every visible assertion against the frozen evidence, including actor,
  ownership, scope, dates, status, quantities and units. Count known errors or
  unsupported claims in `unsupported`, pending evidence in `unverified`.
  Flag any `private_disclosure`. Keep claim-level citations and reasons private.
- Mark `complete_sections` against the approved sections and consents. Count
  `mandatory_edits`. Mark `letter_ok` and `a4_ok` only for one clean page each
  with complete selectable text, readable type, no clipping or overflow and
  correct margins and dates. Check the originals.
- For each frozen duty use `demonstrated`, `mentioned`, `absent` or
  `unresolved`. Only a supported, demonstrated action earns coverage.
  Separately document missing authorized evidence and available proof lost
  during selection, wording or fitting using the private generation report.

### Blind and score

```bash
uv run --with pymupdf python benchmark_resume.py packet "$R"
# After collecting three independent ballots per nonempty packet
uv run python benchmark_resume.py score "$R" > "$P/dev-01-result.json"
```

`packet` requires all records and completed audits for successful runs. It
creates two independent packets with randomized A/B order and opaque pair IDs.
Both sides get image-only copies of both paper sizes. For `A.txt` and `B.txt`
the CLI extracts selectable text from the corresponding Letter PDF, ignores
accessibility replacements and nonprinting spans, and normalizes whitespace
per line. This keeps raw Markdown, export headers and private text files out
of the packet. An empty extraction stops packet creation. Keep all original
files unchanged, including `resume.txt`.

**Check every page, text file and posting before sharing.** Compare the text
with the rendered Letter page. Extraction can miss text, reorder columns or
expose obscured content. Visible headers, prose or layout can identify a
generator. Withhold unsafe or misleading material.

| Trial | Copy only the contents of | Save returned ballots under |
|---|---|---|
| Actual | `review/actual/blind/` | `review/actual/` |
| Matched | `review/matched/blind/` | `review/matched/` |

Distribute each packet separately under a neutral name, without its parent
directory or trial label. Prefer different reviewers for each trial so no one
sees the same posting twice. Keep the key, checksums, audits and originals
private. Leave both blank templates unchanged. For each nonempty packet,
three independent reviewers each complete a copy of `ballot.json` with a
distinct reviewer ID and every pair in that packet. Choose `A`, `B` or `tie` for
interview **first**. Then score both sides in whole points from zero through
each maximum.

| Criterion | Maximum |
|---|---:|
| Job relevance | 4 |
| Ownership and impact | 2 |
| Credibility and communication | 2 |
| Completeness and readability | 2 |

Name the returns `1.json`, `2.json` and `3.json` in the corresponding trial
directory, beside `blind/`. The scorer checks reviewer IDs within each trial
and rejects missing, mixed or cross-trial votes.
A failure, unsupported assertion, unresolved factual verification or private
disclosure on either side excludes that pair from distribution, keeps it
in the report and blocks a pass. A trial with no eligible pairs needs no
ballots. Missing runs or invalid ballots stop scoring. Checksums detect
accidental changes. They cannot authenticate the owner or establish reviewer
independence, factual support or first-attempt provenance.

### Read the proposed decision

The JSON result reports both trials separately, model differences, setup,
per-job audits, effort, costs, fallback and failure counts, votes and mean
scores. Inspect `passes` for the outcome. A successful command only means
scoring completed. Two of three interview votes win a job. A split without a
majority is a tie. Ties never count as wins. The mean paired advantage is
Shortlist minus Hermes averaged over the three reviewers and equally over
reviewed postings, including ties. An incomplete mean is descriptive only.

- For **actual**, require eight majority wins in ten and at least +0.5 points
  mean advantage. Larger panels use at least 80% wins, rounded up.
- For **matched**, interpret parity as at least as many wins as losses and a
  nonnegative mean advantage.
- In both trials require all pairs eligible, at least equal demonstrated
  coverage per job, no essential duty demonstrated by Hermes lost by Shortlist,
  no higher active minutes per job, complete approved Shortlist sections, zero
  mandatory edits and clean Letter and A4 exports. Setup is reported separately.
- Only a holdout with at least ten postings can pass. Replicate on fresh
  postings before generalizing. The older 8.5 target below is historical.

Run the synthetic tests with
`uv run --with pymupdf python -m pytest tests/test_benchmark_resume.py`.
They verify the workflow and decision logic, without measuring writing quality.

## Reproducing a Shortlist run in phases 9B–9H

### Prepare the evidence

For a master-only run, confirm the master and select its authorized sources.
For a separate enriched run, open **Supporting documents** and choose the
index and the corresponding notes together. Shortlist resolves exact wiki
references within that selection. An index alone supplies mapping hints.
Use explicit public sections in the notes, for example

```markdown
Role: Example Studio
Project: Billing
Dates: 2024
Ownership: shared
As of: 2025-03-01

## Public facts
- Co-designed invoice validation with the billing team.
- Wrote regression tests for duplicate invoices.
```

**Safe to claim** and **Resume bullets** also work. Unmarked material stays
available for individual review. The local server previews the submitted files
without a model call. Check names and confidential details yourself. Review
each selected excerpt, public wording, role, dates and contribution. Resolve
conflicts before saving. New facts start private. Choose résumé permission for
facts that may be shared with the model and printed. Corroborating a fact
preserves its existing permission. Batch acceptance rechecks the comparison
and saves the selected facts together. Use **Supporting excerpts** to withdraw
a source. Previously saved versions can become stale.

For shared work, describe your contribution or confirm the specific wording.
Editing that wording clears the confirmation. Matching project titles, dates
and permissions must agree across the batch. Review checks both the role and
its projects for conflicting quantities. Units retain their case, so MB and
Mb cannot corroborate each other.

New citations retain fingerprints of the applicable “Do not claim” phrases,
including rules from mapped peers. Those restrictions follow the citation
through edits and revisions. Withdrawing one peer leaves rules retained by
other approved citations in place. Shortlist cannot reconstruct restrictions
discarded by earlier imports. Review and reapprove the affected notes with
their restrictions before using them in a comparison.

### Inspect the initial export

Generate once and preserve the download before changing any selection or
answering a question. The existing job extraction pass can supply quoted
duties. Existing v3 cache entries for the same account, posting and model
remain usable with local duty parsing. Shortlist compares whole
pages, including the original wording, edits, an optional introduction and
compact skills. It keeps the original type size. Tests of proposed wording
and page selection run locally around the existing writer and reviewer calls.

Open **Generation report** for counts, estimated page heights and usage on
completed passes. Inspect **Review selection** for the individual sources.
When a reviewer rejects a bullet, its cited facts remain available in their
original wording. Shortlist excludes alternative edits and introductions
using those facts for that run. Results with recognized status or ownership
qualifications stay under the relevant heading. A folded
skill or an achievement moved to the introduction retains its source ID.
Unchecking an edit and saving creates another version without a provider call.
Responsibility coverage is recalculated from the visible text. A summary alone
counts as a mention. Use independent human labels for the benchmark.

If the posting, applicable profile settings, evidence, or saved provider
connection changes during generation, Shortlist stops before another model
attempt or rejects the final save. Record the interrupted attempt as a failure
for a frozen trial. A subsequent build belongs to a new run.

For an offline investigation, keep the authorized variant response private.
Its `validation_report_json.generation` contains input fingerprints,
per-pass model and prompt identifiers, usage and page diagnostics. The
`choices` array records eligible IDs, revisions, ranking, promotions,
wording decisions and final outcomes. Ineligible records contribute counts
only. Record failed runs separately. A missing pass has unknown usage.

## Historical master-only and enriched trials

Keep all applications and full job descriptions outside the repository. Freeze one posting, model IDs/settings and a dated set of candidate-approved facts. Do not send private project notes, variant logs or previous applications to either generator.

Run twice: (A) a conventional master only, (B) that master plus the same reviewed project details in both systems. For B, first record any answers to Shortlist’s follow-ups, then give both systems exactly those facts. Use a clean profile or explicitly restrict resume sources. Confirm headings, degree, skills and contact consent. Generate once per system per trial. Record the original and approved wording separately. Save the variant ID, prompt hash, model, selected IDs, approval indices and evidence alongside the outputs privately.

For GitLab Intermediate Backend Engineer, judge concrete examples of ownership through production, API compatibility, background work, migrations/query performance, tests, debugging, reliability, communication/review and AI output validation. Optional technologies are not prerequisites. For other roles, freeze the requirements before reading either output.

1. Print Letter and A4 at 100%, no browser headers. Check for missing approved sections, overflow, clipping and selectable text. `cd backend && uv run --with playwright --with pymupdf python -m pytest tests/test_resume_print.py` exercises a synthetic layout with Chromium installed.
2. Blind the generator names and randomize order. Mark each requirement demonstrated (2), merely named (1) or absent (0). Report unsupported requirements separately from available evidence left out. Compare each claim against the frozen evidence, including ownership, time, amounts, units and scope. Any unsupported claim fails that run.
3. Have reviewers choose the stronger application and independently score out of 10. Require no unsupported facts, complete approved sections, no layout failures and at least equal demonstrated coverage before calling parity. Record disagreements; never substitute a code-review score for an output score.

## Phase 4 first-download check

Use trial A for the primary comparison. Download the initial v6 export before
touching the selection, accepting wording or answering follow-ups. Keep the
private generation report with the run. Record automatic edits separately from
later approvals. Do not give these diagnostics to the blind reviewers.

For the GitLab regression, check earlier relevant employment, migration and
integration evidence, backend skills, redundant AI highlights and project dates.
Use the omission beside each verified entry to distinguish the candidate limit,
model ranking, repetition and page pressure. Check the actual rendered document
as well. A selected entry can lose detail when condensed.

Give each of three independent reviewers the same posting and anonymized plain
text. Score job relevance out of 4, ownership and impact out of 2, credibility
and communication out of 2, and completeness and readability out of 2. Record
individual scores, rankings and the mean. The quality target is at least 8.5
out of 10 on the initial download with no unsupported claims. A historical
comparison produced using additional evidence must be labeled separately.

For a local regression without a provider, run the following from the backend
directory. The API tests simulate model rankings and check restoration, wording,
source restrictions, omissions and reversibility. The print tests also check
the earlier role when its bullets come last. These tests cannot establish a
blind quality score.

```bash
uv run python -m pytest tests/test_variants.py tests/test_experience_variants.py tests/test_resume_print.py
```


## Phase 5 composition check

Use the same blinded rubric on the initial v7 download. Record both request
outcomes, the number of proposed edits, local filters, supported edits,
prioritized entries and applied edits. A review fallback is a separate result
from a completed two-pass run. Compare each rendered sentence to its cited
sources, including all originals collapsed into a single bullet. Check whether
the summary fits without displacing relevant career history, and whether older
temporary positions add evidence missing from recent work.

The offline checks in `backend/tests/test_composition.py` exercise the provider
boundary, combined bullets, review failures, reversions and coverage changes
with fixed model responses. Use actual provider outputs for judging writing.

## Phases 6–8 first-download check

Use the original trials and rubric above for the v8 writer and v2 reviewer.
Keep trial A primary. For each trial, record the model settings, prompt hashes,
provider attempts including retries and repairs, elapsed time, tokens, cost and
review outcome. Keep fallback runs separate. Save the private coverage report
and initial output before making any edits.

- **Selection.** Compare against a frozen human rubric. Count missed posting
  duties separately from available examples omitted by selection or lost to
  shortening. Check that a tool mention cannot replace a demonstrated action.
  The three small postings in `test_responsibilities.py` hold rankings and page
  budgets fixed. They exercise the selection logic with synthetic evidence.
- **Discovery.** Independently measure a project collection with known public
  facts, private instructions and disputed claims. Count correct proposals,
  false proposals, approvals and human review time. Confirm that a declined
  preview leaves no stored facts and that withdrawing a version updates the
  saved export warning. Use identical approved facts for both generators in B.
- **Writing.** Audit each visible assertion against its own evidence, including
  the title in the summary, ownership qualifiers and complete measurements.
  Record coverage after merges, reversions and revisions separately from the
  first download.
- **Print.** For Letter and A4, compare measured text bounds with the estimate
  for that paper and font. Report mean and maximum absolute error by font.
  Check complete selectable text, one page, margins, wrapping of dates and
  retention of the strongest project. Record estimated and render-checked
  results separately.

Run the focused checks from `backend` with Chromium installed.

```bash
uv run --with playwright --with pymupdf python -m pytest tests/test_responsibilities.py tests/test_resume_revisions.py tests/test_support.py tests/test_writing.py tests/test_composition.py tests/test_resume_print.py
```

The release target combines the three blind reviewers’ mean of at least 8.5/10
with at least equal demonstrated coverage, complete approved sections, zero
unsupported claims and successful Letter and A4 prints. Offline checks alone
cannot establish that result.
