# Paired resume benchmark

Keep all applications and full job descriptions outside the repository. Freeze one posting, model IDs/settings and a dated set of candidate-approved facts. Do not send private project notes, variant logs or previous applications to either generator.

Run twice: (A) a conventional master only, (B) that master plus the same reviewed project details in both systems. For B, first record any answers to Shortlist’s follow-ups, then give both systems exactly those facts. Use a clean profile or explicitly restrict resume sources. Confirm headings, degree, skills and contact consent. Generate once per system per trial. Record the original and approved wording separately. Save the variant ID, prompt hash, model, selected IDs, approval indices and evidence alongside the outputs privately.

For GitLab Intermediate Backend Engineer, judge concrete examples of ownership through production, API compatibility, background work, migrations/query performance, tests, debugging, reliability, communication/review and AI output validation. Optional technologies are not prerequisites. For other roles, freeze the requirements before reading either output.

1. Print Letter and A4 at 100%, no browser headers. Check for missing approved sections, overflow, clipping and selectable text. `cd backend && uv run --with playwright --with pymupdf python -m pytest tests/test_resume_print.py` exercises a synthetic layout with Chromium installed.
2. Blind the generator names and randomize order. Mark each requirement demonstrated (2), merely named (1) or absent (0). Report unsupported requirements separately from available evidence left out. Compare each claim against the frozen evidence, including ownership, time, amounts, units and scope. Any unsupported claim fails that run.
3. Have reviewers choose the stronger application and independently score out of 10. Require no unsupported facts, complete approved sections, no layout failures and at least equal demonstrated coverage before calling parity. Record disagreements; never substitute a code-review score for an output score.
