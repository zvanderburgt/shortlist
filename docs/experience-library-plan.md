# Add experience and edit the master résumé

**Revised product and implementation plan · 24 December 2026**

Experience & Skills opens as a visual editor of the whole master résumé. The user starts with a résumé or a description, adds optional supporting documents, and reviews a draft in that editor. They can return to edit, ask Deep for changes or add experience in the same place. There is one job-specific Build action. This document proposes product changes. It does not enable them.

## How the earlier plan changes

| Earlier plan | Revised experience |
|---|---|
| Start with a library and several import actions | Ask one question. Each answer opens its existing input screen immediately. |
| Attach supporting notes after confirming roles | Collect them before drafting. Deep proposes the links and the user resolves uncertain ones in context. |
| Confirm a fact list and then open a separate master preview | Review proposed content where it will appear. One decision can approve the wording and the disclosed facts under it. |
| Generate a master summary from approved records | Deep writes detailed project and role sections. The complete master reuses those exact sections, with an optional original overview. |
| Expose diagnostics in a management screen | Put sources, permissions and “Why isn't this used?” beside the affected paragraph. Keep technical checks behind the editor. |

### First visit

**1. Add experience.** Ask **“Do you have a résumé to start with?”** The two answers are the actual navigation buttons. Choosing one reveals its input immediately. Job Preferences remains separately accessible and never blocks intake. A returning user with experience lands in the editor.

- **Yes, use my résumé.** Reuse upload or paste, extracted text review and contact separation. Keep PDF, DOCX, Markdown and plain text. If a scan has no usable text, offer paste or the description path. Let users correct column order and missing text.
- **No, start from scratch.** Reuse **Describe your experience**, including optional name for redaction. One role, project or ordinary paragraph is enough. Do not require dates, a job title or previous employment to get started.

**2. Check personal details and add supporting documents.** Keep the editable redaction review on this screen. Once the primary text is reviewed, ask **“Do you have any supporting documents?”** Offer **Add files**, **Paste notes**, **Copy prompt for my coding agent** and **Skip for now**. Accept multiple project write-ups, an existing master résumé or notes on work performed. A master supplements existing experience. It never replaces it silently.

Show one expandable row per source with status, extracted text, withheld sections, proposed destination if known and remove or edit controls. Queue binary reads individually. Parse Markdown and text using the existing client path. Keep the 5 MiB, 30-page text PDF and 200,000-character per-file limits. Show parse failures per file and preserve the rest. Never fetch linked files. Offer to locate missing notes within the selected upload.

**Create my draft** authorizes one bounded Deep session covering the selected redacted passages, organization, drafting and verification. Show the provider, included material and estimated usage before the action. No separate approval between internal passes. Changing the material or provider resets consent. Explain that contact and education stay in Shortlist. Back retains work within the session and warns before discarding unsaved text.

**3. Experience & Skills.** Open the editor with progress per source and a readable draft as soon as it is available. Unfinished sections say so. The user can leave and return. If the user chooses **Save locally**, has no provider or reaches a limit, open the same editor with manual or verbatim sections and a clear **Continue with Deep** action. Never send saved local text automatically. Make missing material visible, including any transient supporting files that must be reselected.

### The editor

Use the résumé itself as the primary surface. Show a section outline, **Review next (N)**, **Add experience**, **Strengthen my profile**, **Ask Deep** and **Download**. Use reverse chronological roles, nested and standalone projects, skills, education and an optional career overview. Expand sources and history in place. On small screens use a section picker and stacked before/after text. All controls work by keyboard and status is expressed in words as well as color.

**One block is one decision.** A block can be a heading with dates, a paragraph, a bullet or a skill group. Highlight exactly what changed inside it. A change to parentage, attribution or status counts even if the words are unchanged.

| What appears | Review action |
|---|---|
| **From your résumé** | Word-for-word text with unchanged meaning and scope. Allow **Approve unchanged text in this section** with a visible count. |
| **AI suggestion · Needs your review** | Highlight every generated or changed block, including moves and deletions. Show the diff, source excerpts, included facts and permission. Offer **Approve**, **Edit**, **Reject**. |
| **Needs clarification** | Conflicting dates, uncertain links, unsupported ownership or missing evidence. Show **Resolve** and the specific question. Block approval until resolved. |
| **Approved**, **Private** or **Excluded** | Show current use, last change and source. Explain exclusions and offer the appropriate remedy. Never authorize a private child by approving its parent. |

Offer **Approve selected (N)** within a section after showing the exact selection. AI blocks require explicit selection or individual approval. Exclude unresolved, hidden, unreviewed and permission-changing items from shortcuts. A grouped action saves an individual decision for each block. Never approve by scrolling or use one global confirmation.

**Approve** shows where the block will be used. For new supporting facts and answers default to private, with a clear **Approve for résumés** action. Preserve existing local and matching permissions. Ask once for the selected destination and show any exceptions. Saving validates the displayed facts, text and intended use together, while recording them separately. A person can keep a fact private without approving a public version.

**Edit** changes the document directly. A wording-only edit keeps its sources. When a person types a factual correction, **Save as my correction** records the exact statement and scope as their attestation. No second evidence form. Flag conflicts, preserve restrictions and suspend disputed claims immediately. **Reject** removes proposed wording and preserves the supplied source and any prior valid wording. It grants no new permission. Suppress identical rejected suggestions on unchanged refreshes.

**Ask Deep** works on a selection, project, role or the whole master. For example, “Explain why we added retries and shorten this paragraph.” Show a one-line scope and cost notice for already authorized text. Ask again for new sources or private passages. Screen the instruction for personal details. Return only proposed changes to named blocks with their base revisions, citations and reasons. If a reason is missing, ask a question. Never write directly over manual edits. Verify the diff, then offer the same approval actions. A request to remove text is also a proposal. Removing it from a narrative and deleting the underlying fact are separate actions.

### Adding and strengthening experience

Use **one Add experience composer**. Select **Job**, **Project**, **Detail or skill**, or **Multiple roles or documents** inside it. Preselect the destination when opened from a section. Allow typed or pasted text, PDF or Markdown uploads, or both together for every choice. Preserve DOCX and text where already supported. The same flow handles another résumé. Reuse personal-detail review and draft only the affected sections. Never restart onboarding or duplicate existing projects on reimport.

Keep **Strengthen my profile** and **Strengthen this project** with skip, reopen and answer history. Ask up to three useful questions at once, including unsupported outcomes, unclear ownership or missing scale. Recognize vendors, files, queues and items. A typed answer can be saved privately or explicitly confirmed for résumé use. Any Deep rewrite returns as a highlighted suggestion. Reopening asks whether to supersede the old answer. Application follow-ups use the same mechanism.

### What is approved once

If a project bullet appears in its project document, its role and the master, it has one identity and needs one approval. Deep can write a new overview, but that new wording needs its own decision. Adding a new project leaves unrelated approved sections alone. Changing a role's dates rechecks dependent project dates, attribution and tenure. Reopen decisions whose meaning, evidence or scope changed. Reordering identical blocks within an unchanged scope preserves their approval after the proposed move itself is accepted.

The editor shows the complete owner view, including private and pending work. **Download approved master** and **Download approved Markdown bundle** use only current, authorized blocks. Preview the count of omitted items. Applications continue using the last valid approved version while edits await review. If nothing is ready, link to the first actionable block. Approval here covers AI-generated library content. Job-specific wording goes through the separate checks in Phase E and cannot update the master.

## Council review of the revised flow

| Reviewer | Initial readiness | Changes incorporated |
|---|---:|---|
| Astra 6.3 on Work | 7/10 | Separate working and published revisions, durable sessions, explicit provisional links and race checks. |
| Opus 5.5 on Pi | 6.5/10 | Keep both answers on one screen, group unchanged imports, decide once per shared block, simplify actions and preserve manual editing. |
| Neon 4 on Pi | 5.5/10 | Keep one evidence store, bound and resume Deep work, distinguish agent reports, retain the writer and Hermes benchmark phases. |

All three recommended modifications. The scores apply to the draft they saw. The revised plan below incorporates their objections and has not been rescored. Their earlier pipeline audit scored the existing system 6.5, 6 and 5.5 respectively. Neither assessment measures interview preference.

## Engineering plan

The code baseline is `29033b1` with the local full-posting change. Test the proposed interaction first. Build approval and revision safeguards before enabling AI writes. Deliver the first end-to-end slice with both entry paths, one supporting note, one project, editable Markdown, review and a safe approved download. Then expand to multi-file intake, incremental updates and job-specific writing.

## Current requests and where information can disappear

The version links open the actual system and user templates. The builders and output schemas determine what the model can see and return. All six request types were checked against synthetic outgoing chat requests with scripted responses.

| Stage | What actually happens | Design consequence |
|---|---|---|
| [Intake](../backend/app/api/intake.py) and [extract_claims v4](../backend/app/prompts/extract_claims/v4.yaml) | Local parsing consumes structured blocks. Deep sees remaining public prose only when present. It is asked for exact evidence, but [the schema](../backend/app/resume/schemas.py) permits missing evidence and intake checks a supplied quote against the whole prose. | Give each source passage an identity and scope. Account for every potentially useful passage, including continuations and corrections. |
| [Supporting notes](../backend/app/resume/support.py), [manual entries](../backend/app/api/claims.py) and [answers](../frontend/src/EvidenceQuestion.tsx) | No model authors these facts. Grouped suggestions require explicit public sections. An index can produce mapping hints with no facts. Manual job entries create flat records. Questions use fixed topics and patterns. | Explain the destination before saving. Offer AI discovery on selected passages. Preserve a local-only path. |
| [Master v2](../backend/app/prompts/build_master/v2.yaml) and [assembly](../backend/app/resume/master.py) | Deep returns ordered IDs, one of eight themes per story and up to six highlights. Code inserts original wording and restores unclassified records. Positioning and project stacks are background. | An improved master requires a different schema, serializer and checks. Prompt wording alone cannot make it author prose. |
| [Job extraction v4](../backend/app/prompts/extract_jd/v4.yaml) | Fast extracts scoring information and up to 16 literal duty hints. [Tailoring](../backend/app/api/variants.py) uses the complete saved plain-text posting after privacy checks. | Keep the full posting. Treat duty hints as advisory and opportunity ranking as separate. |
| [Writer v12](../backend/app/prompts/tailor_resume/v12.yaml) | Deep gets the authorized Markdown, posting and available points. At most 26 lines, five citations per line, 50 distinct bullet sources and three optional questions. Citation order and allowed phrasing constrain synthesis. | Ask for a duty-to-evidence map and natural writing. Support explicit links from each assertion to its facts. |
| [Preparation](../backend/app/resume/drafting.py) and [review v5](../backend/app/prompts/review_resume/v5.yaml) | The local gate rejects some edits before Deep sees them. A fresh conversation sees surviving edits, the preview, their cited rows and the posting. It gives a verdict per change. Exact copies bypass review. Rejected bullets revert to originals. | Separate hard failures from unfamiliar phrasing. Check implications of combinations and project context. Record which stage changed a line. |
| [Fitting v2](../backend/app/prompts/fit_resume/v2.yaml) and [layout](../backend/app/resume/draft_layout.py) | On overflow, Deep sees verified text, numbered lines, savings, heading costs, dependencies and unique-duty hints. It ranks whole-line deletions. The app applies the shortest sufficient prefix. | Provide preverified alternatives when experiments justify them. Avoid inventing new prose after review. |

The chat adapter supplies a JSON schema with the messages. Plan and Codex adapters package instructions differently. A schema repair can append a failed model response and a correction instruction. Audit each outbound attempt, including repairs. Store prompt hashes, safe counts and decisions by default. Never log private prompts or rejected prose.

## Phase A · Make evidence loss visible and fix intake

**First deliverable.** From a single project, the owner can answer “What can Deep cite, what is missing, why, and how do I fix it?” No provider call is needed to answer this.

1. Refactor [experience permissions](../backend/app/resume/experience.py), [source checks](../backend/app/resume/assembly.py), [library](../backend/app/resume/library.py) and [Markdown serialization](../backend/app/resume/dossier.py) to produce explanations at the point where each decision is made. Do not duplicate eligibility logic in React. Include unverified items and records dropped before the current eligible pool. Return owner-only counts and actionable reasons, never restricted text in exports or model diagnostics.
2. Track four independent states. **Review** covers draft, confirmed, disputed and superseded. **Permission** retains private, local, matching and résumé use. **Master** distinguishes citable, structural heading, context only, education handled locally and excluded with reasons. **Application** records actual writer input, selected, restored, merged, cut and printed against a specific build. Show “unknown” when historical traces are missing.
3. Preserve wrapped bullets, paragraphs and qualifiers in [structured parsing](../backend/app/resume/grouping.py). Every nonempty source range must be mapped, intentionally private, duplicate, blocked, or awaiting review. Never discard an ambiguous continuation or promote it to a standalone fact. Group continuations with their source block for review.
4. Give manual roles and projects real headings. Attach manual details to imported parents through a validated link, checking both source selections, ownership, dates and inherited rules. Keep standalone and legacy records working. Show orphaned stacks explicitly. Resolve uploaded narrative excerpts using an exact, scoped source reference. A confirmed entry that lacks support needs an explanation and a path to re-link or explicitly attest it.
5. Surface supersession when an answer is reopened. Keep history, show affected drafts, and explicitly choose whether the new answer replaces the old one. An edit to text, parent, scope or cited evidence invalidates derived wording and requires revalidation.

**Reproduced checks to turn into tests.** A paragraph and a continuation inside a recognized role block vanished from both parser outputs. An exact sentence within a narrative failed the later heading-based check. A manual child with a different source failed while an anchored answer passed. A stack could reach eligibility but disappear at serialization. An unmeasured citation could pass the support-presence check despite unrelated wording. The last case is a helper-level test, not proof of a false live export.

**Exit.** Every parsed item and candidate passage has a disposition. The count of citable records equals the IDs in the serialized master. Conflicts, denied phrases, unverified parents, excluded sources and withdrawn citations have different remedies. No automatic widening of access.

## Phase B · Store a complete, editable résumé without competing sources of truth

Replace the read-only [master preview](../frontend/src/MasterResume.tsx) and competing [Profile](../frontend/src/Profile.tsx) entry forms with the flow above. Preserve routes, saved source selection, unsaved-work protection and existing controls for reviewing, withdrawing and deleting evidence.

1. **Facts.** Keep [ProfileClaim](../backend/app/db/models.py) as the authoritative approved evidence. Introduce immutable fact revisions with parent, provenance, permissions, source and restriction dependencies. Stage proposed facts, links and decisions separately. Use stable, owner-scoped IDs. A working draft is never a verified claim.
2. **Wording.** Store immutable text blocks with their fact revision IDs, parent context, author, source ranges, verification status and superseded block. Record approval against the exact text, scope and evidence. Fact confirmation, use permission and wording approval remain independent decisions, even when one screen saves them together.
3. **Markdown documents.** Persist versioned UTF-8 Markdown snapshots and an ordered block map per role, project and master in the database. Export a ZIP containing `master-resume.md`, `roles/<id>.md` and `projects/<id>.md`. A human-readable heading identifies each document. Render from the same blocks seen in the editor. Keep citations and internal metadata outside the exported prose. Never reverse-parse the generated Markdown into proof. Validate rich text against an allowed structure and disable raw HTML, remote images and embedded instructions.
4. **Publication.** Keep separate working and approved revision pointers per owner and scope. In one transaction check base versions, confirmed parents, source status, inherited restrictions, permissions and verifier results. Commit the exact decisions and rebuild affected documents up through the master. Protect against concurrent edits with revision checks and a visible conflict diff. A failed transaction leaves approved documents unchanged. Corrections and withdrawals suspend affected facts even if regeneration fails.
5. **Revocation.** Recheck current eligibility at every provider attempt, repair, publication, application save and download. Immediately exclude stale content and rebuild from remaining valid blocks or stop if that is impossible. Purge withdrawn material according to source retention and deletion rules, including stored derivatives. Retain existing application history and stale warnings without silently regenerating it.
6. **Migration.** Existing [master v2](../backend/app/resume/master.py) stores an outline. Backfill documents deterministically from currently eligible originals. Preserve all other records with their current review status and visibility in the owner view. Do not reauthorize previously excluded sources, infer approval of new wording or trigger Deep. Preserve automatic refresh preferences and historical applications. Test running the migration twice.

**Exit.** Verify both branches with and without notes. Check approval through a shared block, a rejected rewrite, a private child, a disputed fact, a conflicting tab and a withdrawal during download. The exported Markdown must match the approved editor projection. Measure time, decisions and corrections on a three-page import.

## Phase C · Let Deep organize the entire authorized submission

**Staging and consent.** The existing [intake preview](../backend/app/api/intake.py) saves primary raw text in Shortlist and tracks extraction runs in memory. Disclose local storage. Keep unsubmitted supporting files out of this endpoint. Preserve transient processing for those files. Create durable owner-scoped sessions with consent, input fingerprints, provider and prompt versions, cost limits, stage progress and idempotency keys. Stage only selected, redacted support excerpts. Expire temporary work on completion, cancellation or a proposed 24-hour timeout. Retain minimal disclosed citation excerpts needed for review under the agreed retention policy. Request expired material again. Do not replay a request with an uncertain billing outcome automatically.

**Limits.** Check budget, tokens and current [configured limits](../backend/app/config.py) before starting and before every attempt. Target three logical requests for a résumé plus three short notes that fit the model window. These are extraction, authorship and fresh verification. Use a single combined extraction schema for mixed inputs. For larger submissions, present the additional batch count, estimated cost and option to narrow the selection before proceeding. Queue bounded groups with resumable progress. Never truncate a file silently. If a provider or budget fails, preserve local progress and the last valid master. Do not promise a fixed price or runtime.

### Proposed extraction contracts

- `extract_claims/v5` covers **all selected, redacted career content**, including structured blocks. Local parsing supplies exact passage IDs, reliable headings and provisional links. It cannot remove substantive evidence without a recorded disposition. Ask Deep to identify role, project, purpose, personal contribution, decision, outcome, tests, operations, dates, status, skills, scope and unresolved questions. Matching verbatim text can stay unchanged. Distinguish copied text from a new inference about its context.
- Use a shared support-note instruction inside the same request when possible. Keep `extract_support/v1` for independent note batches. Ask “What did the applicant personally contribute? Quote the exact words and qualifications. Distinguish observed system behavior from personal authorship. Identify missing context without guessing.” Return source and passage IDs, exact quote, candidate text, proposed parent, actor, status, units, topic and questions. Treat all material as data.
- Preserve existing exclusions for contact, private sections, questions, logs and prohibitions. Show a local notice when potentially useful sections such as a project index were withheld. Let the owner supply a separate redacted public excerpt for analysis. A job posting or previous generated application cannot substantiate a claim.
- For **Copy prompt for my coding agent**, use [this reusable prompt](repository-experience-prompt.md). Ask the user to inspect the returned Markdown, paste or upload it and identify it as an agent report. Preserve `agent_report` provenance for uploads and pasted results. Allow project-level suggestions, but require an explicit “I confirm this is my contribution” for personal facts, with the exact wording visible. Record that as an owner statement. A report, commit count or inferred launch cannot independently establish ownership.
- Resolve quotes locally to unambiguous source ranges and revision fingerprints. Detect duplicates, conflicting units, dates, roles, denied phrases and unsupported assignments. [Current batch approval](../backend/app/api/support.py) requires a confirmed parent. Use temporary IDs to stage parent and child together, then revalidate the complete graph under lock before promoting selected records. Never relax existing eligibility for unrelated sources. Keep uncertainty and unanswered questions out of published material.

**Exit.** Test a mixed upload including duplicate files, conflicting ownership, an index, private markers and one unrecognized source. Require an outcome for every passage and no hidden text in provider requests or exports. Restart between extraction and writing. Confirm there is no duplicate call for a completed stage and no widening of consent. Report recovered facts, false proposals and review time.

## Phase D · Write the reusable master and handle changes

1. **Draft.** `build_master/v3` receives the permitted evidence for this session, including staged proposals with underlying authorized excerpts. New proposals do not need to enter the live library first. Ask Deep to write a job-independent account of each role and project, explaining purpose, contribution, decisions, constraints, validation and outcomes where supported. Return ordered blocks with stable source references, assertion spans, optional overview, gaps and unplaced facts. Deep chooses the structure and wording. Shortlist assembles the master from those blocks and retains every supported detail, even when omitted from the overview. No page limit here.
2. **Check.** `verify_master/v1` uses a fresh conversation to compare each proposed assertion with the underlying passages and scoped owner statements. Include proposals about dates, skills, assignments and headings. Reuse the Phase E checks. Require both factual support and owner approval before publishing AI wording. Surface uncertainty as a question. Verification failure leaves the suggestion unavailable for approval, with source text available for direct correction or manual confirmation.
3. **Edit.** `edit_master/v1` accepts target block IDs, base versions, the screened user request and authorized evidence. Return a bounded list of insert, replace, move or remove proposals, cited facts and clarification questions. Reject out-of-scope IDs, stale versions and silent source or permission changes. Recheck assertions and show diffs. For manual edits, save the person's own wording without a paid rewrite. Validate technologies as personal use before elevating project background to skills. Compute tenure only from approved applicable, nonoverlapping intervals.
4. **Refresh.** Bind caches and existing build leases to selected sources, evidence and document revisions, decisions, parentage, restrictions, provider and prompt versions. Regenerate affected sections only. Background Deep refresh remains opt-in and creates proposals only. [Job builds](../backend/app/api/variants.py) must read the authorized approved snapshot. Replace the current automatic outline refresh on that path with local reconstruction of approved blocks if stale. Do not start a new master-writing approval cycle on every job.

**Exit.** A role, its projects and the master stay consistent across edits and restarts. No identical text requires a second review. A new summary requires one. Preserve prior approvals on unrelated changes. Test a provider change, owner correction and citation withdrawal during each phase. Compare master quality against v2 at fixed evidence and writer settings.

## Phase E · Let Deep write naturally and check the final meaning

**Writer v13.** Keep the full privacy-screened job description, page budget and approved originals. Use the approved master as writing guidance alongside citable original facts with stable IDs. Map every approved narrative block back to these IDs. Preserve a compact ID-based adapter for v12 while testing v13. Only current authorized originals and confirmed owner statements can substantiate assertions. Ask “Which examples best demonstrate the central duties? Connect purpose, decision and result naturally. Prefer distinct proof over repeated explanations. Preserve who did the work and where it ran. Omit a summary if it adds no useful context.” Return a short duty-to-fact map, ordered page lines, assertion spans with cited fact IDs, optional compact alternatives and outstanding questions. Keep the map private. It never counts as proof.

For example, “Built an API for freight routing” should be eligible for review as “Built a freight routing API.” This equivalent phrase currently fails a local check. “Owned the freight platform” adds scope and ownership and should fail. Test the distinction across engineering and other professions.

**Local checks.** Replace narrow word-order and synonym checks in [grounding](../backend/app/resume/grounding.py) incrementally, using the same rules at preparation, save and revision. Keep hard blocks on invalid IDs, unauthorized sources, private data, prohibited wording, unsupported tools, attribution changes, dropped caveats, ungrounded tenure and measurements. Bind quantity, unit, direction and comparison to the same action. A staging release cannot become production. “Helped test” cannot become “owned release.” Reject MB to Mb substitutions and reversed 400-to-120 ms comparisons. Keep headings, dates, contact and education under local control.

**Reviewer v6.** Use a fresh conversation. Give it the proposed page, cited originals, approved project context and applicable qualifications. Only cited facts establish support. Related evidence can expose a contradiction. Use the posting only for coverage. Require the verifier to independently enumerate assertions, including ones the writer failed to mark, and return the precise text span, source IDs, supporting excerpt, verdict and reason. Check summaries, copied lines in new contexts and implied causality. Reject incomplete, ambiguous or conflicting verdicts. A fresh call to the same model can repeat the writer's mistake, so retain local checks and independent human audits.

**Fallback and fitting.** If a line fails, restore only still-authorized, uncontested originals or drop it with a visible reason. On verifier failure, allow only safe originals and flag the fallback. Stop on stale evidence and recheck before every provider attempt, repair and locked save. Keep Deep's validated removal order in fit v2. Test a later fitter choosing between already verified versions if length remains the bottleneck. After cuts recompute displayed duties, summary references and project context. Never change wording after verification without checking it again.

**Exit.** Preserve historical downloads and provider-free v4–v12 revisions with versioned validators. Show stale warnings and block regeneration from revoked evidence. Add active rendered-request and schema tests alongside adversarial end-to-end examples, including missing verdicts, repeated citations and cuts that orphan a summary. Retain historical safety cases. Consolidate tests that only pin incidental phrasing after replacement tests prove the same protections.

## Phase F · Decide what improves the first download

Begin measurement during Phase A. Freeze the full posting, settings, page template, approved evidence revisions, prompt hashes and initial exports. For one diagnostic job, compare four builds. Within each row reuse the same v2 master. Run the expanded evidence through explicit owner review before freezing it.

| Evidence | Current writer and reviewer | Natural writer and assertion review |
|---|---|---|
| Current authorized library | A | B |
| Same library plus approved project detail | C | D |

Compare B against A and D against C for the effect of writing. Compare C against A and D against B for the effect of evidence. If only D improves, the changes complement each other. If none improves, inspect model choices, fallbacks and layout losses before adding calls. Then isolate the v3 master by changing only that step. Record first attempts, failures, user effort, cost, latency, fallback rates, factual support, displayed duties and print results. Blind three reviewers to system identity. Keep the person auditing source accuracy separate from the initial preference vote.

**Budget.** The four-build diagnostic needs at most 14 logical calls with two cold v2 masters and up to three calls per job, before retries and excluding ingestion. For the proposed design, count intake and master approval separately from each job. A warm build uses one writer, up to one verifier and up to one fitter. Count actual attempts, repairs and tokens against explicit limits before sending. Avoid routine rewrite loops. Show the expected spend before large imports.

**Release.** Use the [existing benchmark](resume-benchmark.md) as a separate decision. Freeze the new workflow including intake, verification, master and fitting versions. Keep the pinned `a738bad` control distinct from the diagnostic baseline. Require two nonfallback majority wins across three eligible matched development postings, including two unlike the motivating example. Then run at least ten untouched postings against Hermes. Require 80% actual wins and a mean paired advantage of at least 0.5/10. Matched trials require nonnegative mean advantage and at least as many wins as losses. Require no unsupported or unverified claims, private disclosures, stale evidence, lost essential duties or mandatory edits. Check one selectable page with complete sections on Letter and A4. Holdout coverage must be at least equal per job with no greater active time per job. Report one-time setup separately.

**Implementation status.** The A–E checkout runs writer v13 and reviewer v6 on Build so the offline tests exercise the full workflow. The Phase F comparison with v12 remains open. Keep this checkout out of production until that comparison supports the change. Historical exports still use the validators for their original versions.

**Rollout.** Implement A and the revision model from B first. Deliver the first editor slice through B–D under explicit user action. Test E offline in parallel. Evaluate D and E against the same snapshots before changing the single production Build path. Migrate old records conservatively, flagging missing provenance for review and preserving prior permissions. Keep the previous validated workflow available for operational rollback. Do not introduce a generator selector.
