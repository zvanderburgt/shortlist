import { Bookmark, ChevronDown, RotateCcw } from "lucide-react";
import { DiscoveryHistory } from "./DiscoveryHistory";
import { Adzuna } from "./Adzuna";
import { useEffect, useState } from "react";
import { DismissJob, FeedbackNote } from "./DismissJob";
import { Feedback, api, date, readable } from "./api";

export type Posting = {
  title: string;
  company: string;
  description: string;
  location?: string;
  work_mode?: string;
  url: string;
};
const views = { inbox: "Inbox", saved: "Saved", dismissed: "Dismissed" };
type View = keyof typeof views;
const defaults = {
  q: "",
  source: "",
  decision: "",
  work_mode: "",
  fit: "all",
  min_fit: "",
  sort: "fit",
};
type Evidence = { id: string; context: string; text: string; alias: boolean };
type Page = {
  total?: number;
  more: boolean;
  items: {
    id: string;
    dismissal?: Feedback | null;
    expired?: boolean;
    expires_at?: string | null;
    source_metadata?: {
      confirm_location?: boolean;
      virtual?: boolean;
      requisition_id?: string;
    } | null;
    package_built?: boolean;
    external_package?: boolean;
    possible_package?: boolean;
    job_id?: string | null;
    evidence?: Record<string, Evidence>;
    source: string;
    links?: { source: string; url: string }[];
    last_seen: string;
    decision?: "match" | "watch" | "reject" | null;
    decision_detail?: {
      reason: string;
      region_note?: string;
      stack_score: number | null;
      requirements: string[];
      reasons?: string[];
      core?: string[];
      adjacent?: string[];
      gaps?: string[];
    } | null;
    fit?: number | null;
    fit_detail?: {
      lowered_for?: string;
      rules: number;
      filters: string[];
      points: Record<string, number>;
      matched: string[];
      role: string;
      mode?: string;
      similarity?: number;
      profile_version: number;
    } | null;
    posting: Posting;
  }[];
};

export function Inbox({
  score,
  build,
  initialDecision = "",
  initialMinFit,
  openRanked,
}: {
  build?: (p: Posting) => void;
  score?: (p: Posting) => void;
  initialDecision?: "" | "watch" | "match";
  initialMinFit?: number;
  openRanked?: (id: string) => void;
}) {
  const [view, show] = useState<View>("inbox");
  const [filters, change] = useState({
    ...defaults,
    decision: initialDecision as string,
    min_fit: initialMinFit?.toString() ?? "",
  });
  const [pending, wait] = useState(false);
  const [error, report] = useState("");
  const [undo, offer] = useState<{
    id: string;
    title: string;
    previous: View;
    feedback?: Feedback | null;
    target: View;
  } | null>(null);
  function filter(update: Partial<typeof defaults>) {
    set(undefined);
    change({ ...filters, ...update });
    page(0);
  }
  async function move(
    id: string,
    title: string,
    target: View,
    reverse = false,
    dismissal?: Feedback,
  ) {
    wait(true);
    report("");
    try {
      await api(
        "/sources/listings/" + id + "/review",
        { state: target, dismissal },
        "PUT",
      );
      offer(
        reverse
          ? null
          : {
              id,
              title,
              previous: view,
              target,
              feedback: data?.items.find((item) => item.id === id)?.dismissal,
            },
      );
      set(
        (current) =>
          current && {
            ...current,
            items: current.items.filter((r) => r.id !== id),
          },
      );
      refresh((v) => v + 1);
    } catch {
      report("Couldn’t save your decision. Try again.");
    } finally {
      wait(false);
    }
  }
  const [offset, page] = useState(0);
  const [data, set] = useState<Page>();
  const [failed, fail] = useState(false);
  const [retry, refresh] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    fail(false);
    const params = new URLSearchParams({ view, offset: String(offset) });
    for (const [key, value] of Object.entries(filters))
      if (value) params.set(key, value);
    const timer = setTimeout(() => {
      api<Page>(
        "/sources/listings?" + params,
        undefined,
        "GET",
        controller.signal,
      )
        .then((result) => {
          if (controller.signal.aborted) return;
          if (offset > 0 && !result.items.length) {
            page(Math.max(0, offset - 10));
            return;
          }
          set(result);
        })
        .catch(() => {
          if (!controller.signal.aborted) fail(true);
        });
    }, 200);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [filters, view, offset, retry]);
  const filtered = Object.entries(filters).some(
    ([k, v]) => v !== defaults[k as keyof typeof defaults],
  );
  return (
    <section className="card stack">
      <div className="spread">
        <h2>Discovered jobs</h2>
        <button className="secondary" onClick={() => refresh((v) => v + 1)}>
          Refresh
        </button>
      </div>
      {score && (
        <p>
          Open a title to review the posting. Building a package starts with a
          Fast score, then you choose when to generate a draft.
        </p>
      )}
      <div className="review-views" role="group" aria-label="Review status">
        {(Object.keys(views) as View[]).map((v) => (
          <button
            key={v}
            disabled={pending}
            className={view === v ? "" : "secondary"}
            aria-pressed={view === v}
            onClick={() => {
              if (v !== view) {
                show(v);
                set(undefined);
                page(0);
                offer(null);
                report("");
              }
            }}
          >
            {views[v]}
          </button>
        ))}
      </div>
      <label>
        Search by title, company, location or work mode
        <input
          type="search"
          maxLength={120}
          value={filters.q}
          onChange={(e) => filter({ q: e.target.value })}
        />
      </label>
      <details open={!!initialDecision || initialMinFit !== undefined}>
        <summary>
          Filters &amp; sorting {filtered && " · Active"}
          <ChevronDown size={16} />
        </summary>
        <div className="review-filters">
          <label>
            Discovery decision
            <select
              value={filters.decision}
              onChange={(e) => filter({ decision: e.target.value })}
            >
              <option value="">All decisions</option>
              <option value="match">Match</option>
              <option value="watch">Watch</option>
              <option value="reject">Reject</option>
            </select>
          </label>
          <label>
            Source
            <select
              value={filters.source}
              onChange={(e) => filter({ source: e.target.value })}
            >
              <option value="">All sources</option>
              {[
                "Greenhouse",
                "Lever",
                "Ashby",
                "Workable",
                "Dayforce",
                "We Work Remotely",
                "Remotive",
                "Himalayas",
              ].map((s) => (
                <option key={s}>{s}</option>
              ))}
            </select>
          </label>
          <label>
            Work mode
            <select
              value={filters.work_mode}
              onChange={(e) => filter({ work_mode: e.target.value })}
            >
              <option value="">All modes</option>
              <option value="remote">Remote</option>
              <option value="hybrid">Hybrid</option>
              <option value="onsite">On site</option>
            </select>
          </label>
          <label>
            Estimated fit
            <select
              value={filters.fit}
              onChange={(e) => filter({ fit: e.target.value, min_fit: "" })}
            >
              <option value="all">All results</option>
              <option value="eligible">Passed filters</option>
              <option value="filtered">Filtered out</option>
              <option value="pending">Not ranked yet</option>
            </select>
          </label>
          <label>
            Minimum fit
            <input
              type="number"
              min="0"
              max="100"
              placeholder="Any"
              disabled={["pending", "filtered"].includes(filters.fit)}
              value={filters.min_fit}
              onChange={(e) => {
                if (e.target.validity.valid)
                  filter({ min_fit: e.target.value });
              }}
            />
          </label>
          <label>
            Sort by
            <select
              value={filters.sort}
              onChange={(e) => filter({ sort: e.target.value })}
            >
              <option value="fit">Best fit</option>
              <option value="newest">Newest first</option>
              <option value="company">Company</option>
            </select>
          </label>
        </div>
      </details>
      <div className="spread">
        <small>
          {data?.total != null &&
            data.total + " " + (data.total === 1 ? "job" : "jobs")}
        </small>
        {filtered && (
          <button className="ghost" onClick={() => filter(defaults)}>
            Clear filters
          </button>
        )}
      </div>
      {error && (
        <p role="alert" className="warning">
          {error}
        </p>
      )}
      {undo && (
        <div role="status" className="info spread">
          <span>
            {undo.title} ·{" "}
            {undo.target === "inbox" ? "Review cleared" : views[undo.target]}
          </span>
          <button
            disabled={pending}
            className="secondary"
            onClick={() =>
              move(
                undo.id,
                undo.title,
                undo.previous,
                true,
                undo.feedback ?? undefined,
              )
            }
          >
            <RotateCcw size={16} />
            Undo
          </button>
        </div>
      )}
      {failed ? (
        <p role="alert">Couldn’t load postings. Try refreshing.</p>
      ) : !data ? (
        <p role="status">Loading postings…</p>
      ) : !data.items.length ? (
        <p>
          {filtered
            ? "No jobs match these filters."
            : view === "saved"
              ? "Save a job from your inbox to return to it here."
              : view === "dismissed"
                ? "No dismissed jobs."
                : score
                  ? "Your inbox is empty. Run discovery in Sources to find more jobs."
                  : "Your inbox is empty."}
        </p>
      ) : null}
      {data?.items.map(
        ({
          id,
          posting: p,
          source,
          links,
          last_seen,
          fit,
          fit_detail: detail,
          dismissal,
          decision,
          decision_detail: result,
          expired,
          expires_at,
          source_metadata: metadata,
          evidence,
          package_built,
          external_package,
          possible_package,
          job_id,
        }) => (
          <article className="inset review-job" key={id}>
            <div className="spread">
              <div>
                <h3>
                  <button
                    className="posting-title"
                    aria-controls={"posting-" + id}
                    onClick={() => {
                      const details = document.getElementById(
                        "posting-" + id,
                      ) as HTMLDetailsElement;
                      details.open = !details.open;
                    }}
                  >
                    {p.title}
                  </button>
                </h3>
                <FeedbackNote feedback={dismissal} />
                <p>
                  {[p.company, p.location, p.work_mode, source]
                    .filter(Boolean)
                    .join(" · ")}
                </p>
              </div>
              <div className="row">
                {expired && <span className="tag">No longer listed</span>}
                {decision && <span className="tag capitalize">{decision}</span>}
                {job_id && (
                  <span className="tag">
                    {package_built ? "Package built" : "Scored"}
                  </span>
                )}
                {external_package && (
                  <span className="tag">External package</span>
                )}
                {fit != null && (
                  <span className="tag">
                    {fit < 0 ? "Filtered" : fit + " / 100"}
                  </span>
                )}
              </div>
            </div>
            {possible_package && !external_package && !package_built && (
              <p className="warning">
                Possible external package · Check the company and title before
                applying.
              </p>
            )}
            {result && (
              <p>
                {[
                  readable(result.reason),
                  ...(result.reasons ?? [])
                    .filter((r) => r !== result.reason)
                    .map(readable),
                  ...result.requirements,
                  result.region_note &&
                    result.region_note !== result.reason &&
                    readable(result.region_note),
                  result.stack_score != null &&
                    "Stack " + result.stack_score + " / 100",
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </p>
            )}
            {score && (
              <div className="row">
                {view !== "saved" && (
                  <button
                    disabled={pending}
                    className="secondary"
                    onClick={() => move(id, p.title, "saved")}
                  >
                    <Bookmark size={16} />
                    Save
                  </button>
                )}
                {view !== "dismissed" && (
                  <DismissJob
                    title={p.title}
                    disabled={pending}
                    dismiss={(feedback) =>
                      move(id, p.title, "dismissed", false, feedback)
                    }
                  />
                )}
                {view !== "inbox" && (
                  <button
                    disabled={pending}
                    className="ghost"
                    onClick={() => move(id, p.title, "inbox")}
                  >
                    <RotateCcw size={16} />
                    {job_id || expired ? "Clear decision" : "Restore to inbox"}
                  </button>
                )}
              </div>
            )}
            <details id={"posting-" + id}>
              <summary>
                Review match and posting <ChevronDown size={18} />
              </summary>
              <div className="stack">
                {!!result?.core?.length && (
                  <p>Core skills · {result.core.join(", ")}</p>
                )}
                {!!result?.adjacent?.length && (
                  <p>Adjacent skills · {result.adjacent.join(", ")}</p>
                )}
                {!!result?.gaps?.length && (
                  <p>Gaps at assessment · {result.gaps.join(", ")}</p>
                )}
                {(metadata?.confirm_location ||
                  result?.region_note === "confirm_remote_eligibility" ||
                  result?.region_note === "confirm_location") && (
                  <p className="warning">
                    Confirm location and remote eligibility with the employer.
                  </p>
                )}
                {metadata?.virtual && <p>Virtual location listed</p>}
                {metadata?.requisition_id && (
                  <p>Requisition {metadata.requisition_id}</p>
                )}
                {expires_at && <p>Posting expires {date(expires_at)}</p>}
                {detail && (
                  <div className="info">
                    <strong>
                      Estimated fit · Profile v{detail.profile_version}
                    </strong>
                    {detail.filters.length > 0 && (
                      <p>
                        Filtered ·{" "}
                        {detail.filters
                          .map((f) => f.replaceAll("_", " "))
                          .join(", ")}
                      </p>
                    )}
                    <p>
                      Rules {detail.rules}/100 · Role {detail.points.role}/45 ·
                      Confirmed terms {detail.points.evidence}/35 · Location{" "}
                      {detail.points.location}/12 · Work mode{" "}
                      {detail.points.mode}
                      /8
                    </p>
                    {detail.lowered_for && (
                      <p>
                        Dismissal preference · up to 10 points off for this{" "}
                        {detail.lowered_for}
                      </p>
                    )}
                    {detail.role && <p>Closest role · {detail.role}</p>}
                    <p>
                      Shared terms · {detail.matched.join(", ") || "None found"}
                    </p>
                    {evidence && detail.matched.length > 0 && (
                      <details>
                        <summary>
                          Confirmed experience <ChevronDown size={16} />
                        </summary>
                        {detail.matched.map((term) => {
                          const claim = evidence[term];
                          return (
                            <p key={term}>
                              <strong>{term}</strong> ·{" "}
                              {claim ? (
                                <>
                                  {claim.alias ? "Alias · " : ""}
                                  {claim.context} · {claim.text}
                                </>
                              ) : (
                                "Evidence changed. Rank existing jobs again."
                              )}
                            </p>
                          );
                        })}
                      </details>
                    )}
                    {detail.similarity != null && (
                      <p>
                        {detail.mode} similarity ·{" "}
                        {Math.round(detail.similarity * 100)}% · 75% rules + 25%
                        similarity
                      </p>
                    )}
                  </div>
                )}
                <small>
                  {source} · Last seen {date(last_seen)}
                </small>
                <div className="spread">
                  <div className="row">
                    {(links ?? [{ source, url: p.url }]).map((link) => (
                      <a
                        key={link.url}
                        href={link.url}
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        View on {link.source} ↗
                      </a>
                    ))}
                  </div>
                  {score &&
                    (job_id ? (
                      <button onClick={() => openRanked?.(job_id)}>
                        Open ranked job
                      </button>
                    ) : (
                      !external_package &&
                      !expired &&
                      view !== "dismissed" && (
                        <>
                          <button
                            className={build ? "secondary" : ""}
                            onClick={() => score(p)}
                          >
                            Score with Fast
                          </button>
                          {build && (
                            <button onClick={() => build(p)}>
                              Build application package
                            </button>
                          )}
                        </>
                      )
                    ))}
                </div>
                <p style={{ overflowWrap: "anywhere" }}>{p.description}</p>
              </div>
            </details>
          </article>
        ),
      )}
      {(offset > 0 || data?.more) && (
        <div className="spread">
          <button
            className="secondary"
            disabled={!offset}
            onClick={() => {
              set(undefined);
              page(offset - 10);
            }}
          >
            Previous
          </button>
          Page {offset / 10 + 1}
          <button
            className="secondary"
            disabled={!data?.more}
            onClick={() => {
              set(undefined);
              page(offset + 10);
            }}
          >
            Next
          </button>
        </div>
      )}
      <DiscoveryHistory
        readOnly={!score}
        changed={() => {
          set(undefined);
          page(0);
          refresh((v) => v + 1);
        }}
      />
      {score && <Adzuna score={score} />}
    </section>
  );
}
