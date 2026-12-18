# Where the career record came from

**Status** — Reference for how the private career record was built from its sources, and the trust rules that follow. Shape and rules: [experience-model.md](experience-model.md). Claims mapping: [experience-claims-import.md](experience-claims-import.md).

Every fact in the record traces to one of three authorities: an **original document**, **repository evidence**, or an **owner correction**. Anything with none of those is a gap.

## Sources

| Source | What it supplied | Trust |
| --- | --- | --- |
| Exported resume PDF (text layer recovered) | Contact, employer history, education, first-generation skills and bullets | Baseline. Owner-written at the time; carries the original wording. |
| Employer source repositories (git history) | Sole/partial authorship per path, first and last commit dates, commit volume, release tags, AI-scaffold commit prefixes | Strong for code ownership and timeline. Blind to design work, meetings and collaboration. |
| Owner corrections | Design partnership, prototyping workflow, wrong-repository findings, factual scope | Overrides anything derived, including git readings. |
| Public GitHub API | Public repository list, profile README, contributor statistics, history rewrite | Verified at a stated date; facts about public presence go stale and are re-checked. |
| Job postings (ATS board APIs, manual saves) | Target roles, gap keywords, variant emphasis | Target context only. Never evidence of experience. |
| Generated application packages | Outcomes: tailored variant, letter, check results, gap notes | Derived record. Summarised into the variant log, never a new fact source. |

## How the record was built

1. **Recovery.** The original exported resume PDF was converted to Markdown by recovering its text layer and restructuring into the master template. This fixed the roles, education, contact block and a first set of bullets. It had no project-level detail and no evidence.
2. **Evidence pass.** One note per project was written from the source repositories: stack, repository layout, architecture, data model, integrations, build, risks. Facts the code could not show were written as unknown. Each note started as a plain technical overview.
3. **Career pass.** Each evidence note gained a career layer above the technical body: a career summary, per-commit contribution and outcome lines, and an explicit **Safe to claim** / **Do not claim** pair. An index note mapped every master-resume entry to its evidence note with a confidence, and listed every ownership claim the repositories could evidence.
4. **Owner corrections.** Where git misled, the owner corrected in writing and the correction was written into both the affected note and the index so it travels with the text:
   - A project whose initial code came from a colleague was **co-designed** by the two of them from day one (database design, user flows, system and UI design) and then completed, stabilised and launched by the owner alone during the colleague's absence. Git sees only the colleague's early commits; the record now says "core developer from first design, carried it through launch" and never "solo".
   - A project whose early history showed very many AI-tool commits was **rapid UI prototyping**, after which the frontend was rebuilt by hand and the backend and integration were written outside the tool. Commit volume read inversely: fewer later commits meant larger changes. The record states the prototyping and the engineering plainly, without either "AI wrote it" or a raw commit-count boast.
   - One evidence note had been generated against the wrong repository and found no owner commits. It was voided and regenerated against the correct repository, showing the owner extended a colleague's small service into a working internal tool.
5. **Public-presence check.** The owner's GitHub account was queried through the API at fixed dates (repository list, contributor statistics, profile README). Results were written into the master with the check date. A later re-check corrected the count from four repos to three and invalidated older portfolio claims, which were annotated rather than deleted.
6. **Application builds.** Each application package is built from three inputs only: the master, the matching evidence note, and the posting snapshot. The build writes the tailored resume and letter, runs page/word/coverage/layout checks, records the results in the working notes and appends one variant-log line to the master.
7. **Ongoing scans.** Daily and weekly job scans evaluate postings against a rules file and record each posting's decision, reasons and recurring gap keywords. These feed which projects get emphasized and which gaps are worth closing — they never edit experience claims.

## Rules of provenance

- **One claim, one source.** If a fact is neither in the original document, provable from a repository, nor stated by the owner, it is a gap, not a claim.
- **Corrections outrank derivations**, are dated, and are written beside the claim they correct (note and index both). A wrong derivation is removed from bullets; the correction's reasoning stays with the claim.
- **Evidence is a snapshot; the record is open-ended.** Repository checks record "as of" dates. Continuing work still reads `YYYY – Present` — a snapshot never ends a project.
- **Absence of evidence is unknown, not false.** Git cannot see design sessions; a repo without tests cannot say tests were never written. Unknown stays unknown until the owner answers.
- **No inferred outcomes.** Business results, savings and metrics are never derived from code. They exist only when the owner supplies them; otherwise the gaps section carries the question.
- **Successful checks are dated.** A coverage or public-presence check is only good for the date it ran. Re-run before reusing an old claim.
