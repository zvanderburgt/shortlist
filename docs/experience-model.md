# How the career record stores work experience

**Status** — Reference for the private career record that feeds Shortlist's claims ledger. The record lives in a private Obsidian vault, not in this repo. This file defines its shape and the rules a claim must follow. [Provenance](experience-provenance.md) covers where each fact came from; [claims import](experience-claims-import.md) maps it onto `profile_claims`.

The record is layered. Each layer has one job, and a fact is authored in exactly one of them.

| Layer | Holds | Rule |
| --- | --- | --- |
| **Master resume** | Every role, project, skill, bullet, gap, variant log line | Single source of truth. Edits land here first. |
| **Evidence notes** | One note per project: git-derived ownership, timeline, scale, stack, safe-to-claim / do-not-claim | Proof and limits. Bullets draw on these; they are never bullets themselves. |
| **Application variants** | Per-posting resume and cover letter | Derived output. Never the place a fact is fixed. |

Job-search records (postings, scan decisions, application links, gap rankings) sit beside the record as context. They are never evidence about experience.

## Shape of the master resume

Markdown with YAML frontmatter. The heading levels are load-bearing — Shortlist's Markdown intake expects the same `## Experience` → `### Role — Employer` → `#### Project` nesting.

```markdown
---
type: master-resume
owner: <name>
career_start: YYYY-MM        # anchor every "N+ years" is computed from
source: <where the first version came from>
updated: YYYY-MM-DD
---

# Master resume — <name>

## Contact                   # personal details; never imported into claims
## Positioning               # one paragraph; states the computed years
## Technical skills          # bold category labels, comma-separated terms
## Experience                # reverse-chronological employers
### Software Developer — <Employer>
City, Province (mode) · September 2024 – Present

#### <Project name> · <date range> · <ownership tag>

> Evidence check — dated note on what git proves and what the owner corrected

- One accomplishment per line
- Stack: <frontend terms> · <backend terms>

## Education
## Key achievements
## Project library           # links to the evidence notes
## Gaps and open questions
## Variants
## Variant log
## Build tooling
```

### Roles and projects

- **Roles** run reverse-chronological. Relevance to a posting reorders bullets inside a role, never the roles themselves.
- A **role** is `### Role title — Employer`, then `Location · start – end`.
- A **project** is `#### Project name · date range · ownership tag` nested under its role. Every role has at least one project entry or an explicit role-level bullet list.
- **Ownership tag** is part of the record, not decoration: `solo developer`, `core developer`, `co-designed`. Wording must match the evidence note. A project co-designed with a colleague is `core developer`, never `solo`. A project taken over is described by what was built and carried, not by authorship of the codebase.
- **Stack** is a line, kept with its project, so each project's real tech surface survives into scoring and tailoring.

### Dates

- Continuing work reads an **open range**: `2026 – Present`. Closed ranges are used only once the work ended.
- An evidence note may carry a snapshot date (the last commit it saw). That snapshot never shortens an open range.
- Years of experience are computed from `career_start`, at generation time. No variant types a year count by hand.
- Role-level dates can be wider than the project dates inside them (e.g. a title change mid-way through a project).

### Claims and gaps

- Each bullet is **one claim, one line**, achievement-shaped, in past tense, no invented numbers.
- **Metrics:** none are written unless the owner supplied the number. Missing metrics are a gap, not an invitation. Volatile counts are quoted as floors (`20+`).
- Every evidence note ends its claim section with two lists: **Safe to claim** (the ceiling for any bullet) and **Do not claim** (hard floor: things the generator must never write). A bullet that cannot cite a Safe-to-claim fact does not exist.
- `## Gaps and open questions` records what is unknown (scope, scale, numbers, team size). Variants never fill a gap by guessing; the gap travels with the record until the owner answers it.
- Confidential internals — internal hostnames, server and database names, credential locations, third-party vendor names, unmeasured savings — belong to the evidence notes only and never to an outbound document.

### Variants

- One folder per company under `Applications/`, named files `Name_Resume_<Role>_<Company>` and `Name_CoverLetter_<Role>_<Company>`, each `.md` with a matching `.pdf`. The posting snapshot and working notes live in the same folder; batches of postings at one company are grouped by date and role, and dropped packages are archived rather than deleted.
- Each variant earns one line in `## Variant log`: posting reference, date, what was emphasized, which gaps were named, letter word count, and the layout/coverage check results.
- Variants are rendered from Markdown by the vault's build script. One page by default; overflow is fixed by trimming content, never by shrinking type, and a fix is made once in the master before regenerating.

## What this means for storing experience in Shortlist

The ledger (`profile_claims`) is a faithful projection of the master plus its safe-to-claim facts — not a re-invention of the resume. The import contract keeps roles, projects, open ranges, ownership wording and gap rules intact: see [experience-claims-import.md](experience-claims-import.md).
