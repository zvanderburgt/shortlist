# Opportunity ranking implementation plan

## Goal and decision

An eligible job must have a path to review even with zero technology overlap. Keep evidence coverage for applications separate from discovery potential. Compare A (keep posting extraction first and add a fair queue plus evidence improvements) with B (compressed, batched opportunity review for every eligible group, followed by selective full reviews). The Pi council chose B unanimously for an opt-in trial. Do not silently turn on paid work.

## Implementation sequence

1. **Baseline and compression.** Benchmark against raw descriptions using a held-out employer template sample. Preserve sanitized block boundaries from structured descriptions without changing the text used for eligibility, identity, display, applications or tailoring. Existing flat text needs a conservative sentence fallback. Remove exact duplicates, confidently classified employer introductions, perks and legal boilerplate. Learn common edge sentences across distinct titles at the same employer. Repetition alone never suffices. Preserve responsibilities and requirements verbatim, alternatives, negations, numbers, credentials, work arrangements, eligibility, pay and uncertain spans. Fall back to the original when uncertain. Bound CPU and memory. Record lengths and savings. Never truncate to a head/tail excerpt for model review.
2. **Permission and scheduling.** Add explicit opt-in opportunity review in Fast settings. Standard Fast rechecks missing eligibility facts through extraction when automatic Watch review is enabled. Explain exactly which sanitized verified evidence and posting fields leave the device. Honor hard rules, exclusions, Watch opt-out, handled groups, duplicates and expiration. Allow unresolved location/pay through with visible warnings, never silently clear them. Do not block on similarity, wording, role title overlap or provisional score. Prioritize new arrivals while rotating in old unassessed work. Persist position across small budgets. Preserve daily continuation, provider limits, stop and user scoping.
3. **Broad review.** Reuse the existing provider, structured prompt loader, request and dollar ledger. Send a compact set of safe verified claims with stable references and token-bounded batches of compressed postings (up to eight to start). Distinguish adjacent-stack evidence from mandatory tool experience. Require a tier (strong, good, stretch, weak or unclear), short grounded reason, gap or uncertainty and evidence references. Treat each posting as untrusted. Validate IDs and citations per item. Isolate failed items, bound retries and leave failures pending. Cache by owner, stage, model, prompt, permitted evidence and posting. Check current inputs before publication.
4. **Deep review.** Use the original JD and larger evidence set in a single-job review. Request the strongest supporting and opposing evidence and recommendation. Let users request it for any eligible listing. Protect capacity for broad review. Interleave roughly 70% promising, 20% oldest, 10% exploratory deep reviews across runs, reclaim empty slots, honor caps and retry delays. Deep results supersede preliminary tiers. Never alter claims or imply verified dates, credentials or experience from a tier. Keep original full-text extraction, manual qualification coverage and tailoring intact.
5. **Delivery.** Show tiers, reason, evidence, uncertainties, pending/backlog and manual review action in Inbox. Separate review status from hard exclusions. Sort by potential before exact coverage, then preferences and freshness. Include newly completed reviews in digest even for old groups, avoid duplicate notices and keep sensitive evidence out of email. Preserve old mode semantics and report cache, cost, failures and compression stats.
6. **Validation and rollout.** Test real scheduler paths with mock providers, small budgets, injection/malformed output, cancellations, consent changes, tenant isolation, duplicates, cache invalidation, stale listings, UI and late digest. Benchmark cold/warm token savings and audit dropped sentences. Include a StackAdapt-style case with middle requirements and counterexamples. Compare at equal spend in shadow before changing defaults. Blind-label promoted, displaced, common and neither samples. Weight by stratum sizes. Track first review within 24/72h, expired unseen jobs, cost per useful result, NDCG@5 (floor 0.80), recall (goal 95%), verbatim retention of all mandatory and eligibility facts, and zero confirmed hard-filter leaks. No live provider calls or default migration without approval. If calibration is incomplete keep the feature experimental, with a rollback to legacy ranking.

## Debugging a partial run

Open **Usage → Discovery runs → Export diagnostics** on the affected run. This downloads JSON without reranking or calling a provider. It contains the run totals and up to the last 50 Fast ledger entries in chronological order. `attempts_truncated` indicates older entries were omitted. `time_window_only` is a historical match by owner and time, not proof that the attempt belonged to this run. `budget_blocked` means no provider call was made.

`provider_status: succeeded` means the response passed the outer format check. Look at `validation.valid_reviews`, `rejections`, `invalid_fields` and `quote_issues` to see why individual results were rejected. A review can have several invalid fields. Older workers did not record per-attempt validation, so missing data does not mean zero failures. The export excludes posting text, claims, prompts, replies, credentials and custom model names; timestamps and usage counts are included.

Full-run aggregates cover linked attempts, not just the last 50. Compare like prompt versions, formatting revisions, depths and batch sizes. A provider error is not a batch with zero valid citations. Attempts that fail outer validation may have a requested job count but no returned-item metrics. `failed_initial` and `failed_upgrade` count failed actions; queue states describe remaining groups, not additional failures.

`validation.returned_items` counts raw items, including extra or malformed ones. `reason_checks` distinguishes `within_500`, `over_500` (501–800), `too_long`, `missing`, `not_text` and `blank`. Older exports used a 400-character target. `job_issues` counts missing or duplicated expected indices and invalid returned indices. `claim_issues` distinguishes an out-of-range claim from the wrong tier or nonempty evidence with `-1`. A single result can have multiple issues. `other_claim`, `other_job`, `title_company` and `cross_field` identify possible sources of a misquote, never permission to reassign it.

Each request gives the exact job count and separate job and claim ranges in its instructions and schema descriptions. The formatting revision does not change the scoring prompt or invalidate already accepted results. Runtime validation still checks every index and citation, salvaging valid siblings. A zero-valid response isolates the next request; a single collapse does not lower the batch limit for the rest of the run. Budget and output-limit splitting still apply.

## Decision after review

Neon, Opus 5.5 and Astra 6.3 independently voted B with conditions. The experimental path ships behind its own Fast consent. Both recall and ranking floors block promotion. The following decisions supersede the draft where they differ.

- Neon recommended stateless compression. The stateless benchmark fell short. After a separate retention check, the experiment also uses conservative same-employer templates as described below. Keep sanitized boundaries alongside the original and verify alignment. Batch composition never enters a posting's cache key.
- Opus required per-item isolation, citations and precise permission. Use random delimiters, isolate suspicious postings, validate verbatim JD and verified claim excerpts and retry failed items individually. Send only title, company, description and selected verified claim text with temporary indices. No private notes, source headers, employer metadata from the profile, contact fields or permanent claim IDs. Use the existing contact and prohibited-text checks. No tier above unclear without evidence. These controls reduce risk but cannot prove semantic correctness or rule out prompt injection.
- Astra required durable scheduling and delivery. Persist queue state independently of numeric coverage. Rotate newest/oldest broad access and drain ready initial work first. Earn one automatic full attempt for every five successful initial reviews. Invalid upgrade responses spend that credit, but blocked requests and outages do not. Explicit **Rank unranked jobs** skips upgrades; daily continuation is distinct. Keep the deep selection cursor across runs. Honor manual full review without a score cutoff. Use a per-group notification marker to avoid duplicate digest entries. Existing minimum thresholds use explicit ordinal bands, never presented as measured percentages.
- Keep both review depths on the configured Fast connection and discovery ledger. A full review refers to reading the original job and a larger evidence selection. Keep all existing accounts on their current mode. No default rollout on synthetic results.

## Implementation and state

Apply Alembic revision `0023_opportunities` before starting the new API and worker. It adds nullable structure and digest columns on listings and scheduling state on users. No posting rewrite or paid backfill runs at migration time. Old postings take the flat-text path. Restore the previous app only after stopping the worker and disabling the experimental mode. Downgrading the schema removes the new columns.

- **Input.** Source postings retain sanitized block boundaries separately. Use those boundaries only if flattening reproduces the original text. Keep unknown sections. Reject a reduction that leaves too little text. Do not send markup, URLs from separate fields, or the profile contact header. Text inside an original job can contain links and contact information.
- **Compression.** The first stateless parser saved 0.6% of description tokens. After refining conventional notices the stateless version saved 1.3%. The optional review path also fingerprints recognizable employer introductions, benefits, and recruiting notices from up to 64 distinct titles per employer per run. A sentence must occur across at least five titles and 40% of sampled titles. Consider learned deletions only near the edges, with protections for requirements and eligibility. Fingerprints live only in memory within the owner's scan. Never invalidate an unchanged posting because another job arrived. Update the compressor version when changing its semantics.
- **Review.** Initial batches fit an estimated 8,000 posting tokens plus evidence and prompt overhead. A larger job goes alone. The output reservation can reduce the eight-posting maximum. Round-robin verified claim categories within 4,800 characters for initial review or 24,000 for full review. Whole claims only. The request ledger rechecks consent for every reservation. A single invalid item does not discard valid siblings. Missing, duplicated or ungrounded results wait for individual retry on a later run. Three failures stop automatic retry for that input. Manual requests can retry. Unclear can carry no claim when the posting gives insufficient evidence. Weak can omit the claim for a concrete mismatch supported by a posting passage.
- **Scheduling.** The normal scan selects two newest then one oldest, persisting the cursor. Automatic full reviews use seven priority selections, two oldest and one random in each ten. The ledger has final say on each call. Oversized batches split, and individual jobs that exceed token or cost limits wait while smaller jobs proceed. A transport failure stops the run without charging retries to the postings. The latest validated result, depth, input fingerprint and retry metadata live on the listing group copies. The worker rebuilds the available queue across slices so dismissal, expiry and user filters are rechecked. A full result supersedes the initial cache entry. Changing model, prompt, protected evidence, profile, compressor version or relevant posting fields triggers reassessment. Turning the feature off clears these results and resets the rotation.
- **Delivery.** Tier, preferences, feedback and recency determine order. Soft Watch jobs with a recommendation can reach the main digest. Unresolved eligibility stays in Watch. A clear disjoint occupation or a leadership role above the configured maximum stays filtered in both modes. Explicit adjacent occupations are included in the target set. Weak recommendations remain accessible in All results and are omitted from the default Inbox and digest. Digest preparation marks selected groups, including their copies, in the snapshot transaction. Previews never mark deliveries. No AI rationale or claim passages go into email. The existing personalized digest setting still controls shared terms.

## Evaluation record

A fixed split of 4,030 saved groups gave 2,015 held-out flat descriptions. Using `o200k_base` on descriptions alone produced 2,244,408 original tokens, 2,214,145 with stateless compression, and 2,161,632 with templates. The final reduction was 82,776 tokens (3.69%). Of the held-out descriptions, 1,711 got shorter. An automated audit of 11,339 sentences flagged by experience, salary, eligibility and requirement markers retained every flagged sentence. This is a proxy check on the development corpus. It does not establish recall, semantic equivalence, performance on structured HTML or total provider cost. The 30–50% compression target remains unmet.

### Why flat descriptions compress poorly

On the same held-out set, counting tokens sentence by sentence, about 85% of text matched at least one protection rule and 24% fell in spans longer than 600 characters. These categories overlap. Flattened headings and bullets can merge marketing and requirements into a single protected span. The boilerplate and template rules recognized about 11% of the text, of which about two thirds was protected. Repeated sentences within individual jobs represented only 0.32%. Sentence-level token counts differ slightly from whole-description totals.

The offline experiments below use the same held-out descriptions. Savings are relative to raw description tokens. They exclude evidence, system messages, model outputs and any new instructions needed to interpret references.

| Experiment | Tokens | Saved | Retention check |
| --- | ---: | ---: | --- |
| Current compressor | 2,161,632 | 3.69% | All flagged spans retained |
| Remove frequent employer sentences with protection rules | 2,086,796 | 7.02% | All flagged spans retained |
| Remove frequent employer sentences unconditionally | 1,520,962 | 32.23% | Lost 3,939 flagged spans in 1,404 jobs |
| Share exact text after current compression, shuffled order | 2,120,401 | 5.53% | Exact reconstruction |
| Share exact text, group by employer within 32 jobs | 1,987,402 | 11.45% | Exact reconstruction |
| Share exact text, group entire sample by employer | 1,752,625 | 21.91% | Exact reconstruction |

The two deletion experiments replace the current compressor. They use sentences of at least 45 characters appearing across at least five distinct titles and 40% of the same employer's sampled titles, anywhere in the document. The guarded variant also preserves protected and long spans. Flagged passages include false positives and miss some responsibilities. Repetition alone cannot establish that a sentence is safe to delete.

The sharing simulation keeps exact sentences of at least 80 characters once per employer per batch, with integer references in each job. It checks reconstruction against the current compressed text and falls back to plain text when encoding costs more. Batches approximate eight jobs and 8,000 estimated posting tokens. The simulation omits runtime isolation, retry and budget constraints. Employer concentration and arrival order affect savings. Grouping the entire sample can starve jobs and serves as a comparison only.

### Initial review implementation and replay

Neon and Opus recommended sharing exact passages first. Astra preferred guarded deletion first. The experimental ranker now groups jobs from the same employer within each 32-job selection. The order of employer groups follows their first appearance. A batch can finish one selection and start the next without moving a job across the boundary. The worker saves remaining IDs after each broad request so new arrivals cannot displace that work. Suspicious jobs, retries and full reviews stay separate.

Each repeated sentence must match exactly across at least two jobs from the same normalized employer and contain at least 80 characters. The worker expands all references locally before sending. It uses the shared prompt only when every description matches and the rendered request saves at least 120 estimated input tokens including instructions and delimiters. Citation checks use each job's own compressed text. The new prompt changes the initial review cache key once. Subsequent changes to batch membership leave keys alone. Existing full reviews retain their keys.

On the same 2,015 held-out descriptions, an offline replay measured the following rendered message contents with `o200k_base`. The simulated queue uses the seeded shuffle as arrival order, empty candidate evidence, deterministic delimiters and no retries. The uncompressed comparison uses the same batch membership as the new scheduler.

| Rendered initial review prompts | Input tokens | Requests |
| --- | ---: | ---: |
| Uncompressed, new grouping | 2,462,233 | 426 |
| Previous compressor and queue | 2,378,774 | 424 |
| Previous compressor, new grouping | 2,379,344 | 426 |
| Compressor with exact passage sharing | 2,246,300 | 426 |

Sharing activated in 324 batches. The new path saved 132,474 input tokens (5.57%) versus the previous queue and 8.77% versus uncompressed prompts. The earlier 11.45% simulation counted description content and a simplified reference format. The replay includes actual instructions and the savings threshold. Live billing, model attribution, recall and queue age still need validation with representative evidence and provider responses.

### Phase 5: optional comparison of ordinary and shared text

`compare_shared_passages` defaults to false. With it off, the normal 120-token sharing rule is unchanged. With it on, only initial batches that already satisfy the reconstruction and savings checks qualify. Both formats use the same queue, scoring policy, evidence and local validation. Ordinary (`v1`) repeats the compressed text in each job. Shared (`v2`) sends exact repeated passages once. Neither is a raw-description baseline.

Within a run, the first eligible batch of each size starts a randomized pair. The next eligible batch of that size gets the opposite format. The pending assignments survive worker checkpoints. A blocked reservation does not consume a position. One batch is never sent twice for comparison; normal retries and output-limit splitting remain subject to existing budgets. Controls can increase input usage. No trial setting or assignment enters the review cache key.

In **Usage → Discovery runs → Compression comparison**, compare matching batch sizes. In the JSON export, use only `aggregates` rows with `compression_arm` (`ordinary` or `shared`) and matching `batch_size` and `format_revision`. A batch without a matching arm is not a comparison. `valid_reviews / attempted_jobs` measures yield including failed provider requests and retries; `zero_batches / validated_batches` isolates complete validation failures. Compare input and output tokens, cost and provider latency per valid result alongside `passage`, `claim_index` and `evidence` rejections. These are citation checks, not proof of recommendation quality. Review counts and uncertainty across multiple matched batches before drawing conclusions. Small runs, cached jobs and solo-only recovery runs may provide no usable comparison.

### Historical section comparison

Opportunity previews and automatic ranking runs report section counts in **Recent runs**. Each scan uses one available representative per listing group from the current user's ranking stream, including previously discovered jobs. Dismissed, handled and expired groups are outside that stream. Flat or misaligned descriptions are skipped. The comparison keeps only fingerprints and counts in memory, performs no extra database or model calls, and stores aggregate counts in the run report. Each section counts once per distinct normalized title at that employer. A match needs five *other* titles and 40% of the other sampled titles. For example, the same section across six different titles contributes six occurrences. Protected occurrences are a subset of repeated occurrences. Unprotected text still needs human review before any new deletion rule is enabled.

Sampling uses up to 64 structured titles per employer and 40,000 titles and section fingerprints each per scan. Titles with more than 32 distinct named sections are skipped. The report indicates when these caps limit the sample. Single-job manual reviews skip this comparison. The metrics describe the whole scan and are recomputed on each worker slice.

The offline section experiment uses the independent sample of already discovered jobs as employer history. It fingerprints complete named sections from aligned structured blocks across up to 64 distinct titles per employer. A section needs exact recurrence in at least five titles and 40% of the sample. The report counts protected sections and estimates the size of remaining candidates before any deletion. No section is removed by this experiment. The flat corpus had zero structured rows, so a representative structured sample is still needed. Repeated eligibility and qualification text stays subject to the existing protections.

### Reproducing and extending the audit

Use local JSON Lines with one unique group per line. Include string fields `company`, `title`, `description`, optional `description_blocks` and a `protect` list of required verbatim passages. From the backend directory run the following commands.

```sh
.venv/bin/python benchmark_opportunity.py /path/to/groups.jsonl
uv run --no-sync --with tiktoken python benchmark_opportunity.py /path/to/groups.jsonl --tokens --experiments --wire
```

The first command measures characters. The second uses an optional tokenizer and may download its vocabulary. Neither sends posting data to a provider. The held-out split uses seed 1. A missing annotated passage in the current compressor fails the command. Experimental losses are reported separately. The report counts annotated spans so an unlabelled file cannot be mistaken for retention evidence.

For an equal-spend shadow comparison, include boolean `baseline` and `opportunity` selections for each record, including unselected records. Use identical active groups and eligibility rules, and capture the actual paid usage independently. The tool does not purchase reviews or assume that equal request counts mean equal spend.

```sh
.venv/bin/python benchmark_opportunity.py /path/to/groups.jsonl --review-dir /private/new-sample
.venv/bin/python benchmark_opportunity.py /private/new-sample
```

Between commands, label the shuffled `review.json` against the same candidate profile without reading the selection key. Treat full job text as potentially sensitive. The summary weights each group's observed relevant share by population. Inspect uncertain labels and jobs missed by both methods. Compare rank quality and time to review independently using the original ordered selections and timestamps. Measure cost per useful job including retries, full reviews and later application extraction. Live-provider reliability, human-labelled recall and opportunity ranking quality remain open release gates.
