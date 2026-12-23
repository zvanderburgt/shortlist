# Paired resume benchmark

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
