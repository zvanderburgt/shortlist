# Shortlist résumé quality handoff

**24 December 2026 · Resume at Phase F** of the [experience library plan](experience-library-plan.md#phase-f--decide-what-improves-the-first-download).

The goal is to beat the user's Hermes workflow on the **first résumé someone downloads for a job**, before manual edits, extra answers or rerolls. A reviewer should be more likely to invite that person to interview. Every claim must be supportable, the page must print cleanly, and the user should spend no more time per application. The user explicitly rejected 8.5/10 as a sufficient target.

**Start with one controlled comparison.** Does Shortlist need richer approved evidence, better writing and selection, or both? Trace where the strongest examples disappear before changing prompts again.

## Where things stand

Phases A–E are already committed and pushed. Local and remote `main` both pointed to `df2e925` at handoff. This supersedes the earlier advice to commit and push. Deployment status is unknown. **Keep the new workflow out of production pending Phase F.** The new writer is already active on Build in this revision.

The implementation passed eight rounds of council review. Work Astra 6.3 gave it 10/10, Opus 5.5 gave it 9/10 and Gemini 4 Neon gave it 9.5/10. The last full run passed 1,099 backend tests including print checks, 176 frontend tests and eight repository tests. PostgreSQL migration, concurrency and reimport checks also passed. The build succeeded with a 620 kB bundle warning. Model responses were scripted. **No live quality win has been established for this revision.**

## What we tried and what failed

The original comparison was for [GitLab Intermediate Backend Engineer](https://weworkremotely.com/remote-jobs/gitlab-intermediate-backend-engineer). Hermes had access to a résumé and project write-ups prepared by an agent working in the repositories. It mapped experience to duties, wrote and revised the application, then inspected the rendered output. One early Shortlist retest used only the master Markdown file. Evidence access and editorial quality were both changing.

These are historical blind reviews of **individual exports**. The v-numbers below were filenames, independent of prompt versions. Compare scores within a review only. The evidence available to fact-checkers was incomplete.

| Experiment | What happened | Lesson |
|---|---|---|
| Early imports and layout, v1 → v3 | Shortlist rose from 5.8 to 6.2 against Hermes at 8.8. Contact, education and structure improved while backend relevance slipped. | Completeness alone did little for interview preference. |
| Selection, rewriting and project evidence through v6 | Production ownership and database work improved. All three reviewers still chose Hermes. A project appeared in the summary without a supporting example on the page. | Track demonstrated work separately from mentions. |
| Standard v7 vs first Full Draft v8 | Standard won 2–1. Full Draft wrote strong technical bullets but dropped shipped systems and support work while keeping an older internship. | A good sentence can displace a better career story. |
| Deep master and Deep choosing cuts, v9 | All three ranked it above earlier Shortlist exports. Hermes still won 2–1. Reviewers liked Shortlist's credibility and wanted broader technical evidence. | Keep the architecture. Inspect which examples survive the page limit. |
| Last PDF before this intake overhaul | In the same panel Hermes scored 9.20, v9 scored 9.00 and the new PDF scored 8.97. Operations documentation returned, but a concrete SQL and integration example disappeared. | The tiny score difference gives little guidance. Inspect the generation trace to find the cause. |

The old master largely ordered IDs and themes. It could not author detailed project prose. Imports could lose wrapped qualifications, literal checks could block valid paraphrases, and trimming the job description risked losing context. The user identified experience gathering as a likely bottleneck. **That remains a hypothesis.** Never copy a detail from Hermes into the evidence library without independent support.

## What to preserve

- **One intake and editor.** Start from a résumé or a description, review redactions, then add optional notes, a master or [repository reports](repository-experience-prompt.md). Keep Save locally, Continue with Deep, Add experience and Strengthen. A repository report alone cannot prove personal ownership.
- **Separate facts, permissions and wording.** Deep proposes changes in the visual editor. The owner reviews them. Approved originals and owner statements substantiate claims. Approved prose guides writing. Role, project and master Markdown share decisions. Job builds read the approved snapshot without refreshing it.
- **One Build action.** The user retired the Standard toggle and explicitly wanted Deep to choose cuts. Keep the full privacy-screened posting. Writer v13 maps duties to evidence, reviewer v6 checks assertions, and fitter v2 ranks whole-line removals on overflow. Preserve historical revision support.
- **Regression traps.** Reimporting unchanged material used to revive rejects or duplicate children after an approved heading changed. Editing a rewrite could overwrite its source fact. Local-to-Deep continuation could discard paid suggestions. Keep the [editor tests](../backend/tests/test_editor_workspace.py) and [session tests](../backend/tests/test_experience_sessions.py) close when changing these paths.

## Next steps for Phase F

1. **Prepare the diagnostic privately.** Locate the original saved posting, approved master, reviewed supporting details and first exports outside Git. Attachments may need to be supplied again. Freeze the duty rubric, evidence revisions, model/settings, prompt hashes, print template and budget before generating. Reserve untouched holdout postings now. Keep real résumés, provider traces, credentials and ballots out of the repository.
2. **Run four first attempts on one job.** Reuse one frozen v2 master within each row. Hold the full screened posting, model, settings and page budget constant.

   | Approved evidence | Writer v12 + reviewer v5 | Writer v13 + reviewer v6 |
   |---|---|---|
   | Existing library | A | B |
   | Same library plus owner-approved project detail | C | D |

   B vs A and D vs C isolate the writing workflow. C vs A and D vs B isolate evidence. Then vary only the master from v2 to v3. If only D improves, the changes work together. If nothing improves, trace the losses before adding model calls.

   **Implementation catch.** The previous revision `29033b1` calls `trim_job`. Running that checkout unchanged against current Build would also vary the posting. Verify the actual outgoing requests in an isolated diagnostic harness. Keep the comparison out of the product UI. The [benchmark CLI](../backend/benchmark_resume.py) records and scores runs offline. It does not generate them.
3. **Audit the first output.** Preserve failures and fallbacks. For each missing duty, check source availability → intake and permission → writer input → proposed wording → verifier restoration → page cuts → printed text. Start with production ownership, database scale, integration, deployment, observability and AI output validation. Record cost, attempts, active effort, latency and one-time setup separately. Have three blinded reviewers choose whom to interview before scoring. Use a separate fact checker.
4. **Qualify the release separately.** Follow the [paired benchmark](resume-benchmark.md). Its pinned control is `a738bad` (writer v11), distinct from diagnostic v12. Replace the sample prompt versions with the actual versions used. Require two nonfallback majority wins across three eligible matched jobs, including two unlike GitLab. Freeze the passing candidate for at least ten unseen Hermes comparisons.

   With each system's usual evidence, require at least 80% wins and a mean advantage of at least 0.5/10. With identical evidence, require at least as many wins as losses and a nonnegative mean. Require equal or better demonstrated coverage per job, no lost essential duties, no extra active time, no unsupported or private claims, no mandatory edits and one complete selectable page on both Letter and A4.

## Where to investigate

| Question | Start here |
|---|---|
| What reached Deep and why was something excluded? | [Sessions](../backend/app/api/sessions.py), [authoring](../backend/app/resume/authoring.py), [library](../backend/app/resume/library.py) |
| What did the user approve and what survived an edit? | [Editor](../frontend/src/MasterEditor.tsx), [publication](../backend/app/resume/publication.py), [documents](../backend/app/resume/documents.py) |
| Where did a strong example disappear? | Generation report, [job build](../backend/app/api/variants.py), [drafting](../backend/app/resume/drafting.py), [page fitting](../backend/app/resume/draft_layout.py) |

**Suggested opening request for the next thread**

> Read this handoff and the Phase F plan. Check which authorized inputs and generation traces are available, then prepare the four-build comparison. Show how you'll hold the posting and evidence constant, what the live runs would cost, and which inputs are missing before making paid calls. Keep the current product flow intact.
