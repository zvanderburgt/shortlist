# Trakstar Hire feasibility review

Reviewed 17 December 2026 for [discovery step 7](discovery-decisions.md#implementation-order-and-module-changes).

**Recommendation — defer automated discovery.** Keep manual paste available. Trakstar documents a promising public JSON interface for employer careers pages. The reviewed documentation leaves scheduled third-party collection, retention and the applicable request quota unresolved. A separate decision is needed before implementing an adapter.

## What would work

The Hermes reference in `region_scan.py` lines 232–247 extracts links and titles from hosted HTML. It leaves description, location and posting date empty. Porting it would violate the [sourcing constraints](../PLAN.md#job-sourcing--adapter-design) and turn missing descriptions into misleading skill and eligibility results. A title alone cannot support a Match, Watch, Reject or gap observation.

| Interface | Evidence and suitability |
| --- | --- |
| Public openings JSON | The [developer portal](https://developers.recruiterbox.com/) presents its JavaScript API for building careers pages. The [frontend reference](https://apiv1.recruiterbox.com/frontend_api.html) documents opening list and detail requests under `jsapi.recruiterbox.com/v1/openings/` with a required `client_name`. Its examples use no secret. This is the candidate for a future read-only integration. |
| Account API | The [v2 access guide](https://developers.recruiterbox.com/reference/recruiterbox-public-api) requires a customer API key with Basic authentication and sets a quota of 100 requests per IP per five minutes. A job seeker following an employer has no such entitlement. Keep account credentials, private openings, applicant records and application submission out of scope. |
| Hosted careers page | Trakstar [describes the published openings and excluded statuses](https://support.hire.trakstar.com/article/220-recruiterbox-hosted-site-new-version). Keep this page as the destination for human review. Avoid dependence on its markup. |

## Access and operational limits

[Trakstar’s subscription terms §1.7](https://mitratech.com/legal-notice/trakstar/trakstar-terms-and-conditions/) restrict customer screen scraping and excessive use. Its [acceptable use policy](https://mitratech.com/legal-notice/trakstar/acceptable-use-policy/) restricts unauthorized access, interference and collection of third-party personal data. Neither document establishes a general license for a job seeker’s server to poll multiple employers, keep descriptions or redistribute excerpts. Confirm the scope with the provider and check employer-specific terms before a pilot.

Direct reads of both robots files returned HTTP 200 on the review date. The wildcard rules on the [API host](https://jsapi.recruiterbox.com/robots.txt) allowed the openings path and excluded `/prepare*`. The [reference employer host](https://rideco.hire.trakstar.com/robots.txt) also excluded `/published_jobs_list_v2*`. Neither listed a crawl delay. These observations apply to those hosts only. Robots rules can change and do not grant reuse rights. No live opening or applicant data was requested.

The public frontend reference gives a default page size of 20 and a maximum of 250. It provides no request quota. Keep the v2 quota separate. If approved, share rate limiting across all tenants using the same API host. Recheck robots, honor crawl delays and HTTP 429 backoff, reject redirects, validate public destinations and enforce response caps through [Shortlist’s board client](../backend/app/jobs/boards.py). Stop on denied access or an incomplete snapshot.

## Evidence needed to proceed

1. Confirm permitted server-side use, storage, display and request budget. Limit any pilot to explicitly followed employers. Use only list and detail reads on the documented host.
2. Compare an authorized sample with the published board. The [frontend schema](https://apiv1.recruiterbox.com/frontend_api.html) includes descriptions, structured location, remote allowance and a closing date. Verify that descriptions are complete after sanitization. Leave the posted date unknown when absent. Remote allowance alone cannot establish Canadian eligibility. Exclude incomplete text from scoring and gap history.
3. Use provider, canonical tenant and opaque opening ID for identity. Validate the hosted link separately. The example ID differs from the hosted URL suffix, and [administrators can rename a site](https://support.hire.trakstar.com/article/220-recruiterbox-hosted-site-new-version). Verify identity across edits, closure, reopening and hostname changes before merging aliases.
4. Test offset pagination, duplicate IDs, repeated pages, truncation and timeouts. The reference uses both `meta.total` and `meta.total_count`. Require consistent totals and complete coverage before advancing missing counters. Measure the 18-second source budget, including any detail requests. Treat schema or coverage changes as source failures and retain existing listings.

Maintenance would center on the older frontend API contract, tenant URL changes and pagination consistency. Revisit this decision when the usage terms and quota are clear and a representative sample passes these checks.
