# Importing the career record into the claims ledger

**Status** — Target mapping from the private career record ([model](experience-model.md), [provenance](experience-provenance.md)) onto Shortlist's `profile_claims`. The record is the authoritative input; anything extracted by a model is a draft until the user verifies it.

## Target shape

`ProfileClaim` already carries the fields the record needs. Import fills them like this:

| Record fact | `category` | `employer_or_context` | `date_range` | `claim_text` |
| --- | --- | --- | --- | --- |
| Role heading | `role` | employer name | role range verbatim (`March 2021 – August 2024`) | `Role title · location` |
| Project heading | `project` | `<Employer> · <Project name>` | project range verbatim (`2026 – Present`) | `Project name · ownership tag` (e.g. `solo developer`, `core developer`) |
| Project bullet | `project` | same as its project | same as its project | the bullet line, as written |
| `Stack:` line | `project` | same as its project | same as its project | `Stack: <terms>` |
| Technical skills line | `skill` | `Skills` (or the group label) | empty | the term list for that category |
| Education entry | `education` | institution | range or year verbatim | degree line |
| `Key achievements` line | `role` or `project` per what it cites | the employer or project it belongs to | the cited range | the line |
| `metric` | — | — | — | only from a number the owner stated; none exist in the record today |

`verified_by_user` is `true` only for claims the user confirmed in Shortlist. Extracted drafts stay `false`, with `source_doc_id` pointing at the imported document.

## Must survive the import

- **Context binding.** A project claim shares its employer context with its role, and every bullet shares its project's context. Cross-context citation on a generated bullet stays impossible — the record is already authored this way (project nested under role), so extraction should not flatten roles and projects into one list.
- **Open date ranges.** `2026 – Present` is imported verbatim. Never convert it to a closed range from the source document's creation date, and never store a computed "N years" string as a claim.
- **Ownership wording.** `solo developer`, `core developer from first design`, `co-designed` are claim text, not metadata to normalise. Do not collapse them into a generic "developer" and do not upgrade a co-designed project.
- **Project stack.** Each project keeps its stack line as its own claim so scoring can see which technologies a specific project used, distinct from the declared skills list.
- **The record's ceilings.** **Do not claim** lists and `## Gaps and open questions` are negative evidence. Store them outside the claim set (profile-level banned facts / open questions, alongside the existing gap records) and never emit them as claims or as synonyms in tailored text.
- **Missing metrics stay missing.** No numbers are invented to fill score or tailoring gaps. Tailoring may strengthen wording only up to the cited Safe-to-claim fact.
- **Confidential internals stay out.** Internal hostnames, server/database names, credential locations, vendor names and unmeasured savings never enter a claim, prompt or exported document.

## What not to do on import

- Do not treat a posting's keywords as claims. Postings are target context only.
- Do not re-close an open range because an evidence note has a snapshot date.
- Do not deduplicate across employers: same wording at two employers is two claims.
- Do not merge two bullets into one; one line stays one claim so citation and approval stay per-line.

## Test fixture shape

Offline tests should cover the Markdown the vault emits (synthetic sample, no real data):

```markdown
## Experience

### <Role> — <Employer>

<City> · January 2024 – Present

#### <Project A> · 2025 – Present · solo developer

- <Accomplishment line>
- Stack: <frontend> · <backend>

#### <Project B> · 2024 – 2025 · core developer

- <Accomplishment line>
```

Expected: one `role` claim, `project` claims per project sharing the role's employer context, stack claims attached to their project, ranges preserved verbatim, and the project heading's ownership wording intact.
