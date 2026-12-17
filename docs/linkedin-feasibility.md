# LinkedIn discovery feasibility

Reviewed 17 December 2026 for [step 7](discovery-decisions.md#implementation-order-and-module-changes).

**Recommendation — keep LinkedIn manual.** I found no self-service LinkedIn permission for a job seeker’s scheduled searches across employers. LinkedIn also blocks general-purpose crawlers. Keep LinkedIn out of Shortlist’s provider list, worker schedules and URL fetchers. This review used published documentation and the supplied Hermes reference. It made no job searches or authenticated requests.

## Access and terms

- **Job seekers.** LinkedIn provides [daily or weekly job alerts](https://www.linkedin.com/help/linkedin/answer/a511279/job-alerts-on-linkedin?lang=en) by email or app notification. Users can review alerts themselves, then follow a supported employer board in Shortlist or manually enter job text they have permission to reuse. Shortlist [stores a supplied URL for reference](../frontend/src/Jobs.tsx) without fetching it.
- **Developers.** LinkedIn’s [open permissions](https://learn.microsoft.com/en-us/linkedin/shared/authentication/getting-access) cover member identity, email and social publishing. The [Job Posting API](https://learn.microsoft.com/en-us/linkedin/talent/job-postings/api/overview) lets approved partners publish on customers’ behalf under an agreement. LinkedIn directs prospective posting partners to Apply Connect. Neither that publishing workflow nor member sign-in grants Shortlist a general vacancy search feed.
- **Web access.** LinkedIn’s [robots.txt](https://www.linkedin.com/robots.txt) requires express permission and disallows the entire site for the wildcard agent. Shortlist has no documented exception. [User Agreement §8.2](https://www.linkedin.com/legal/user-agreement) restricts automated copying, circumventing access controls and reuse without the content owner’s consent. [LinkedIn’s software policy](https://www.linkedin.com/help/linkedin/answer/a1341387) covers unauthorized browser tools and AI agents too. Exclude guest-page extraction, session reuse and automated bookmarklet capture under the [project’s sourcing rules](../PLAN.md#job-sourcing--adapter-design).

## Fit with the discovery worker

| Requirement | Assessment |
| --- | --- |
| Coverage and descriptions | Hermes searches five keyword sets across four locations over 21 days, then caps detail retrieval at 12 candidates following throttling. Search omissions cannot establish closure. A title or alert snippet cannot reliably establish mandatory requirements, stack coverage or skill gaps. Never advance missing counters or score an absent description as zero overlap. |
| Identity and expiry | [Partner status checks](https://learn.microsoft.com/en-us/linkedin/talent/job-postings/api/check-job-posting-status) use an external ID scoped to the partner’s system and can return an optional listing URL and expiry. This does not establish a stable cross-employer search identifier or a complete inventory. Manual intake retains its [owner-scoped canonical URL matching](../backend/app/api/jobs.py). |
| Rate limits | Hermes’s 12-detail cap is an observation about that scanner. LinkedIn’s [API limits](https://learn.microsoft.com/en-us/linkedin/shared/api-guide/concepts/rate-limits) depend on the endpoint, application and applicable member quota. Daily counters reset at midnight UTC. HTTP 429 can indicate throttling. No authorized search quota was identified for sizing a Shortlist run. |
| Maintenance | An approved integration would need ongoing permission, version, retention and quota checks. The [posting status migration](https://learn.microsoft.com/en-us/linkedin/talent/job-postings/api/check-job-posting-status) illustrates the cost of changes to both request and response formats. A guest scraper would also depend on undocumented page behavior. |

## When to reconsider

Require a separate product decision if LinkedIn offers an authorized read interface or licensed feed for this use. Verify rights for self-hosted storage, scoring, optional model processing and digest delivery. Before scheduling it, test representative Canadian postings for complete descriptions, stable IDs, location evidence, pagination, closure signals and recovery from rate limits within the [worker budgets](discovery-decisions.md). Keep any partial results out of expiry reconciliation.
