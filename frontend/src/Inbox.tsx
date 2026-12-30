import { ErrorNotice } from "./ErrorNotice";
import { BuildDisclosure } from "./ResumeBuild";
import { BuildEstimate } from "./JobReadiness";
import {
  Bookmark,
  ChevronDown,
  RefreshCw,
  RotateCcw,
  Search,
  SlidersHorizontal,
  X,
} from "lucide-react";
import {
  RankingPriorities,
  FactorDetails,
  type Factors,
  type Priorities,
  type Presets,
} from "./RankingPriorities";
import { JobDescription, rolePreview } from "./JobDescription";
import { DiscoveryHistory } from "./DiscoveryHistory";
import { FilterSimulation } from "./FilterSimulation";
import { Adzuna } from "./Adzuna";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import { DismissJob, FeedbackNote } from "./DismissJob";
import {
  ApiError,
  Assessment,
  Claim,
  Feedback,
  api,
  date,
  readable,
} from "./api";
import { Evidence, Rating } from "./Assessment";
import type { Navigate } from "./hooks/useNavigation";

export type Posting = {
  title: string;
  company: string;
  description: string;
  location?: string;
  work_mode?: string;
  url: string;
  salary_min?: number | null;
  salary_max?: number | null;
  salary_currency?: string | null;
  salary_period?: string | null;
};

type PostingLink = { source: string; url: string };

function sourceLabel(link: PostingLink, links: PostingLink[] = []) {
  const peers = links.filter((other) => other.source === link.source);
  if (peers.length < 2) return link.source;

  const host = new URL(link.url).hostname;
  const sameSite = peers.filter(
    (other) => new URL(other.url).hostname === host,
  );
  const number =
    sameSite.length > 1 ? ` · Link ${sameSite.indexOf(link) + 1}` : "";
  return `${host} (via ${link.source})${number}`;
}

function salary(posting: Posting, expanded: boolean) {
  const low = posting.salary_min?.toLocaleString("en-CA");
  const high = posting.salary_max?.toLocaleString("en-CA");
  if (!low && !high) return expanded && <small>Salary unavailable</small>;
  const amount = !low
    ? `Up to ${high}`
    : !high
      ? `From ${low}`
      : low === high
        ? low
        : `${low}–${high}`;
  return (
    <strong>
      Salary · {amount} {posting.salary_currency}
      {posting.salary_period && ` / ${posting.salary_period}`}
    </strong>
  );
}

const views = { inbox: "Inbox", saved: "Saved", dismissed: "Dismissed" };
type View = keyof typeof views;
const workModes = new Map([
  ["remote", "Remote"],
  ["hybrid", "Hybrid"],
  ["onsite", "On site"],
]);
const fitLabels = new Map([
  ["location", "Hide location conflicts"],
  ["all", "All results"],
  ["eligible", "Passed filters"],
  ["filtered", "Filtered out"],
  ["awaiting", "Awaiting review"],
  ["pending", "Pending score"],
  ["queued", "Fast queued"],
  ["deferred", "Deferred"],
  ["retry", "Retry Fast"],
]);
const defaults = {
  q: "",
  source: "",
  decision: "",
  work_mode: "",
  fit: "",
  min_fit: "",
  sort: "fit",
};
type Evidence = { id: string; context: string; text: string; alias: boolean };
type Page = {
  focused_view?: View;
  priorities?: Priorities;
  priority_presets?: Presets;
  opportunity_pending?: number;
  run_active: boolean;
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
    links?: PostingLink[];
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
    queued?: boolean;
    scores?: { priority: number; desirability: number | null } | null;
    fit_detail?: {
      factors?: Factors;
      opportunity?: {
        tier: string;
        reason: string;
        concern: string;
        passage: string;
        claim_id?: string;
        depth: "initial" | "full";
      };
      lowered_for?: string;
      rules: number;
      filters: string[];
      points: Record<string, number>;
      matched: string[];
      role: string;
      mode?: string;
      deferred?: boolean;
      deferred_reason?: string;
      closest_title_role?: string;
      description_boost?: boolean;
      retry?: boolean;
      failures?: number;
      similarity?: number;
      clarification?: string[];
      assessment?:
        (Assessment & { qualification: number | null }) | LegacyAssessment;
      profile_version: number;
    } | null;
    posting: Posting;
  }[];
};

type LegacyAssessment = {
  score: number;
  role: string;
  points: Record<string, number>;
  weights: Record<string, number>;
  required: { matches: string[]; gaps: string[] };
  preferred: { matches: string[]; gaps: string[] };
};

function PreviousAssessment({ value }: { value: LegacyAssessment }) {
  return (
    <>
      <p>
        Previous application score · {value.score}/100 · Role {value.role}
      </p>
      {Object.entries(value.points).map(([label, n]) => (
        <p key={label} className="capitalize">
          {label} · {n}/{value.weights[label]}
        </p>
      ))}
      {(["required", "preferred"] as const).map((k) => (
        <div key={k}>
          <strong className="capitalize">{k} skills</strong>
          <p>Matched · {value[k].matches.join(", ") || "None"}</p>
          <p>Gaps · {value[k].gaps.join(", ") || "None"}</p>
        </div>
      ))}
    </>
  );
}

const deferredReasons: Record<string, string> = {
  watch: "Watch jobs were excluded from automatic scoring.",
  similarity: "Below the semantic similarity cutoff for this run.",
  budget: "Higher-priority jobs filled this run’s request slots.",
};

function fastAssessment(detail: Page["items"][number]["fit_detail"]) {
  return detail?.mode === "fast" &&
    detail.assessment &&
    "qualification" in detail.assessment
    ? detail.assessment
    : undefined;
}

function pendingLabel(
  detail: { deferred?: boolean; retry?: boolean },
  queued?: boolean,
) {
  if (queued) return "Fast queued";
  return detail.deferred
    ? "Deferred"
    : detail.retry
      ? "Retry Fast"
      : "Fast pending";
}

export function Inbox({
  claims,
  navigate,
  score,
  build,
  initialDecision = "",
  initialMinFit,
  initialListing,
  openRanked,
  active = true,
  query,
  updateQuery,
}: {
  claims?: Claim[];
  navigate?: Navigate;
  active?: boolean;
  query?: string;
  updateQuery?: (query: string) => void;
  build?: (p: Posting) => void;
  score?: (p: Posting) => void;
  initialDecision?: "" | "watch" | "match";
  initialMinFit?: number;
  initialListing?: string;
  openRanked?: (id: string) => void;
}) {
  const [local, setLocal] = useState(() =>
    new URLSearchParams({
      decision: initialDecision,
      min_fit: initialMinFit?.toString() ?? "",
      listing: initialListing ?? "",
    }).toString(),
  );
  const search = query ?? local;
  const [data, set] = useState<Page>();
  const {
    filters,
    view: requestedView,
    offset,
    listing,
  } = useMemo(() => {
    const params = new URLSearchParams(search);
    const filters = { ...defaults };
    for (const key of Object.keys(defaults) as (keyof typeof defaults)[])
      filters[key] = params.get(key)?.slice(0, 120) || defaults[key];
    const tab = params.get("view");
    const view: View = tab === "saved" || tab === "dismissed" ? tab : "inbox";
    const start = Number(params.get("offset"));
    const offset =
      Number.isInteger(start) &&
      start > 0 &&
      start <= 100000 &&
      start % 10 === 0
        ? start
        : 0;
    return { filters, view, offset, listing: params.get("listing") || null };
  }, [search]);
  const view =
    listing && data?.focused_view ? data.focused_view : requestedView;
  function update(values = filters, tab = view, start = 0) {
    const params = new URLSearchParams();
    if (tab !== "inbox") params.set("view", tab);
    if (start) params.set("offset", String(start));
    for (const key of Object.keys(defaults) as (keyof typeof defaults)[])
      if (values[key] !== defaults[key]) params.set(key, values[key]);
    (updateQuery ?? setLocal)(params.toString());
  }
  const undoButton = useRef<HTMLButtonElement>(null);
  const results = useRef<HTMLDivElement>(null);
  const [pending, wait] = useState(false);
  const panelId = useId();
  const filterButton = useRef<HTMLButtonElement>(null);
  const [filtersOpen, showFilters] = useState(false);
  useEffect(() => {
    if (!active) showFilters(false);
  }, [active]);
  function closeFilters() {
    showFilters(false);
    filterButton.current?.focus();
  }
  const [error, report] = useState("");
  const [confirmClear, setConfirmClear] = useState(false);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [clears, setClears] = useState(0);
  const [cleared, setCleared] = useState(false);
  async function clearAll() {
    wait(true);
    report("");
    try {
      await api("/sources/listings?confirm=all", undefined, "DELETE");
      offer(null);
      setRestored("");
      update(defaults, "inbox");
      set(undefined);
      setClears((n) => n + 1);
      setCleared(true);
      refresh((n) => n + 1);
    } catch (err) {
      report(
        err instanceof ApiError && err.status === 409
          ? "Wait for discovery and ranking to finish, then try again."
          : "Couldn’t clear discovered jobs. Refresh and try again.",
      );
    } finally {
      setConfirmClear(false);
      wait(false);
    }
  }
  const [selected, select] = useState<string[]>([]);
  const [restored, setRestored] = useState("");
  useEffect(() => select([]), [search, active]);
  const [undo, offer] = useState<{
    ids: string[];
    title: string;
    previous: View;
    feedback?: Feedback | null;
    target: View;
  } | null>(null);
  useEffect(() => {
    set(undefined);
    offer(null);
    setExpanded({});
    showFilters(false);
    setRestored("");
    setConfirmClear(false);
    report("");
  }, [listing]);
  function filter(changes: Partial<typeof defaults>) {
    update({ ...filters, ...changes });
  }
  async function move(
    ids: string[],
    title: string,
    target: View,
    reverse = false,
    dismissal?: Feedback,
    finish?: (saved: boolean) => void,
  ) {
    wait(true);
    report("");
    try {
      const single = ids.length === 1;
      await api(
        single
          ? `/sources/listings/${ids[0]}/review`
          : "/sources/listings/reviews",
        { state: target, dismissal, ids: single ? undefined : ids },
        "PUT",
      );
      finish?.(true);
      setRestored(reverse ? `${title} · Restored to ${views[target]}` : "");
      offer(
        reverse
          ? null
          : {
              ids,
              title,
              previous: view,
              target,
              feedback: data?.items.find((item) => item.id === ids[0])
                ?.dismissal,
            },
      );
      select((prev) => prev.filter((id) => !ids.includes(id)));
      set(
        (current) =>
          current && {
            ...current,
            items: current.items.filter((r) => !ids.includes(r.id)),
          },
      );
      refresh((v) => v + 1);
      requestAnimationFrame(() =>
        (reverse ? results.current : undoButton.current)?.focus({
          preventScroll: true,
        }),
      );
    } catch {
      if (finish) finish(false);
      else report("Couldn’t save your decision. Try again.");
    } finally {
      wait(false);
    }
  }
  function page(start: number) {
    update(filters, view, start);
  }
  function changePage(start: number) {
    set(undefined);
    page(start);
    results.current?.focus({ preventScroll: true });
    results.current?.scrollIntoView?.({ block: "start" });
  }
  const [state, setState] = useState<
    "loading" | "ready" | "failed" | "unavailable"
  >("loading");
  const loading = state === "loading";
  const defaultFit =
    !listing && requestedView === "inbox" && !filters.decision
      ? "eligible"
      : "all";
  const fitFilter = filters.fit || defaultFit;
  const [retry, refresh] = useState(0);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    setState("loading");
    const params = new URLSearchParams({
      view: requestedView,
      offset: String(offset),
    });
    for (const [key, value] of Object.entries({ ...filters, fit: fitFilter }))
      if (value) params.set(key, value);
    let timer = window.setTimeout(() => {
      api<Page>(
        "/sources/listings?" +
          (listing ? new URLSearchParams({ listing_id: listing }) : params),
        undefined,
        "GET",
        controller.signal,
      )
        .then((result) => {
          if (controller.signal.aborted) return;
          if (listing && result.items.length) {
            const id = result.items[0].id;
            setExpanded((old) =>
              old[id] !== undefined ? old : { ...old, [id]: true },
            );
          }
          if (!listing && offset > 0 && !result.items.length) {
            const lastPage = Math.ceil((result.total ?? 0) / 10) - 1;
            page(lastPage >= 0 && lastPage * 10 < offset ? lastPage * 10 : 0);
            return;
          }
          select((prev) =>
            prev.filter((id) => result.items.some((row) => row.id === id)),
          );
          set(result);
          setState("ready");
          if (result.run_active)
            timer = window.setTimeout(() => refresh((v) => v + 1), 5000);
        })
        .catch((error) => {
          if (controller.signal.aborted) return;
          if (
            listing &&
            error instanceof ApiError &&
            [404, 422].includes(error.status)
          ) {
            set(undefined);
            setState("unavailable");
          } else setState("failed");
        });
    }, 200);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [filters, fitFilter, requestedView, offset, retry, active, listing]);
  const selectable =
    !listing && score && view !== "dismissed" && !!data?.items.length;
  const selectionTitle = `${selected.length} selected ${selected.length === 1 ? "job" : "jobs"}`;
  const fitOnly =
    data?.priorities?.preset === "custom" &&
    !Object.entries(data.priorities.weights ?? {}).some(
      ([key, weight]) => key !== "fit" && weight > 0,
    );
  const applied = [
    {
      key: "decision",
      label: filters.decision && `Decision · ${filters.decision}`,
    },
    { key: "source", label: filters.source },
    {
      key: "work_mode",
      label: workModes.get(filters.work_mode) ?? filters.work_mode,
    },
    { key: "fit", label: fitLabels.get(filters.fit) ?? filters.fit },
    { key: "min_fit", label: filters.min_fit && `Fit ${filters.min_fit}+` },
    {
      key: "sort",
      label: filters.sort !== "fit" && `Sort by ${readable(filters.sort)}`,
    },
  ].filter(({ label }) => label);
  const filtered = !!(
    filters.q ||
    filters.source ||
    filters.decision ||
    filters.work_mode ||
    filters.min_fit ||
    (filters.fit && filters.fit !== "all")
  );
  return (
    <section className="stack inbox">
      <h2 className="sr-only">Discovered jobs</h2>
      <div className="spread inbox-toolbar">
        {listing ? (
          <div className="row">
            <strong>Digest recommendation</strong>
            {data?.focused_view && view !== "inbox" && (
              <span className="tag">{views[view]}</span>
            )}
            <button
              className="secondary"
              disabled={pending}
              onClick={() => update(defaults, "inbox")}
            >
              Browse inbox
            </button>
          </div>
        ) : (
          <div className="review-views" role="group" aria-label="Review status">
            {(Object.keys(views) as View[]).map((v) => (
              <button
                key={v}
                disabled={pending}
                className={view === v ? "" : "secondary"}
                aria-pressed={view === v}
                onClick={() => {
                  if (v !== view) {
                    update(filters, v);
                    set(undefined);
                    offer(null);
                    setRestored("");
                    report("");
                  }
                }}
              >
                {views[v]}
              </button>
            ))}
          </div>
        )}
        <button
          className="secondary refresh-button"
          aria-label="Refresh"
          title="Refresh postings"
          disabled={pending || loading}
          onClick={() => {
            setCleared(false);
            refresh((v) => v + 1);
          }}
        >
          <RefreshCw size={16} aria-hidden="true" />
          <span>Refresh</span>
        </button>
      </div>
      {data?.run_active && (
        <small role="status">
          Discovery or ranking is in progress. Results refresh automatically.
        </small>
      )}
      {cleared && <p role="status">Discovered jobs cleared.</p>}
      {score && confirmClear && (
        <div className="stack warning">
          <strong>Clear all discovered jobs? This can’t be undone.</strong>
          <p>
            This removes every listing across all pages and filters, including
            Saved and Dismissed, plus listing feedback, skill-gap history and
            cached Fast results. Applications, drafts, learning goals, past
            digests and sources stay intact.
          </p>
          <p>
            Future searches can find these jobs again and may use Fast credits
            to rescore them.
          </p>
          <div className="end">
            <button
              className="ghost"
              disabled={pending}
              id="cancel-clear"
              onClick={() => setConfirmClear(false)}
            >
              Cancel
            </button>
            <button
              className="secondary danger-text"
              disabled={pending}
              onClick={clearAll}
            >
              {pending ? "Clearing…" : "Permanently clear all"}
            </button>
          </div>
        </div>
      )}

      <div hidden={!!listing} className="inbox-search">
        <label>
          <span>
            Search jobs <small>by title, company, location or work mode</small>
          </span>
          <span>
            <Search size={17} aria-hidden="true" />
            <input
              type="search"
              placeholder="Keywords"
              maxLength={120}
              value={filters.q}
              onChange={(e) => filter({ q: e.target.value })}
            />
          </span>
        </label>
        <button
          ref={filterButton}
          className="secondary filters-toggle"
          aria-label="Filters & sorting"
          aria-controls={panelId}
          aria-expanded={filtersOpen}
          onClick={() => showFilters(!filtersOpen)}
          onKeyDown={(event) => {
            if (event.key === "Escape") closeFilters();
          }}
        >
          <SlidersHorizontal size={16} aria-hidden="true" />
          <span>
            Filters<span className="sorting-label"> &amp; sorting</span>
          </span>
          <ChevronDown size={16} aria-hidden="true" />
        </button>
      </div>
      <div
        className="stack filter-panel"
        id={panelId}
        hidden={!!listing || !filtersOpen}
        onKeyDown={(event) => {
          if (event.key === "Escape") closeFilters();
        }}
      >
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
                "Workday",
                "Recruitee",
                "Pinpoint",
                "Google Jobs",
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
              {Array.from(workModes, ([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label>
            Estimated fit
            <select
              value={fitFilter}
              onChange={(e) =>
                filter({
                  fit: e.target.value === defaultFit ? "" : e.target.value,
                  min_fit: "",
                })
              }
            >
              {Array.from(fitLabels, ([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label>
            Minimum fit
            <input
              type="number"
              min="0"
              max="100"
              placeholder="Any"
              disabled={[
                "pending",
                "awaiting",
                "queued",
                "deferred",
                "retry",
                "filtered",
              ].includes(filters.fit)}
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
              <option value="fit">
                {data?.priorities && data.priorities.preset !== "legacy"
                  ? "Saved priority"
                  : "Best fit"}
              </option>
              {(data?.priorities?.preset === "legacy" ||
                filters.sort === "priority") && (
                <option value="priority">
                  {data?.priorities?.preset === "legacy"
                    ? "Priority (balanced)"
                    : "Overall priority"}
                </option>
              )}
              <option value="qualification">Qualification</option>
              <option value="desirability">Desirability</option>
              <option value="newest">Newest first</option>
              <option value="company">Company</option>
            </select>
          </label>
        </div>
        {fitFilter === "eligible" && (
          <small>This view excludes jobs rated as weak opportunities.</small>
        )}
        {active && score && view === "inbox" && (
          <FilterSimulation key={`simulation-${clears}`} navigate={navigate} />
        )}
        {score && data?.priorities && data.priority_presets && (
          <RankingPriorities
            navigate={navigate}
            saved={data.priorities}
            presets={data.priority_presets}
            refresh={() => {
              filter({ sort: "fit" });
              refresh((v) => v + 1);
            }}
          />
        )}
        <div className="end">
          <button onClick={closeFilters}>Show results</button>
        </div>
      </div>
      {(applied.length > 0 || filters.q) && (
        <div className="row active-filters">
          {applied.map(({ key, label }) => (
            <button
              key={key}
              className="secondary"
              aria-label={`Remove ${label}`}
              onClick={() => {
                filter({ [key]: key === "sort" ? defaults.sort : "" });
                filterButton.current?.focus();
              }}
            >
              {label} <X size={14} aria-hidden="true" />
            </button>
          ))}
          <button
            className="ghost"
            onClick={() => {
              filter(defaults);
              filterButton.current?.focus();
            }}
          >
            Clear filters
          </button>
        </div>
      )}
      {!!data?.opportunity_pending && (
        <p className="info">
          {data.opportunity_pending} awaiting opportunity review.{" "}
          <button
            className="secondary"
            onClick={() => filter({ fit: "awaiting", min_fit: "" })}
          >
            Show pending jobs
          </button>
        </p>
      )}
      {error && <ErrorNotice message={error} />}
      {restored && (
        <p role="status" className="info">
          {restored}
        </p>
      )}
      {undo && (
        <div role="status" className="info spread undo-bar">
          <span>
            {undo.title} ·{" "}
            {undo.target === "inbox" ? "Review cleared" : views[undo.target]}
          </span>
          <button
            ref={undoButton}
            disabled={pending}
            className="secondary"
            onClick={() =>
              move(
                undo.ids,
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
      <div className="spread inbox-results" hidden={!!listing}>
        <small>
          {state === "ready" && data?.total != null && (
            <strong>
              {data.total} {data.total === 1 ? "job" : "jobs"}
            </strong>
          )}
          {fitFilter === "eligible" && !filters.fit && (
            <span>Passed filters</span>
          )}
        </small>
        {selectable && (
          <div className="row">
            <label className="check">
              <input
                type="checkbox"
                disabled={pending || state !== "ready"}
                checked={selected.length === data.items.length}
                onChange={(event) =>
                  select(
                    event.target.checked
                      ? data.items.map((item) => item.id)
                      : [],
                  )
                }
              />
              <span>
                Select all<span className="sr-only"> on this page</span>
              </span>
            </label>
            {selected.length > 0 && (
              <>
                <small>{selectionTitle}</small>
                {view === "inbox" && (
                  <button
                    className="secondary"
                    disabled={pending || state !== "ready"}
                    onClick={() => move(selected, selectionTitle, "saved")}
                  >
                    <Bookmark size={16} aria-hidden="true" /> Save selected
                  </button>
                )}
                <DismissJob
                  key={selected.join(",")}
                  bulk
                  title={selectionTitle}
                  active={active}
                  disabled={pending || state !== "ready"}
                  dismiss={(feedback, finish) =>
                    move(
                      selected,
                      selectionTitle,
                      "dismissed",
                      false,
                      feedback,
                      finish,
                    )
                  }
                />
              </>
            )}
          </div>
        )}
      </div>
      {state === "unavailable" ||
      (listing && state === "ready" && !data?.items.length) ? (
        <p className="empty-state" role="status">
          This posting is no longer in your discovery history. The original
          source link is still in Digest.
        </p>
      ) : state === "failed" ? (
        <p className="warning" role="status">
          Couldn’t load postings.{" "}
          {data?.items.length ? "Showing previous results. " : ""}Try
          refreshing.
        </p>
      ) : loading ? (
        <p role="status">{data ? "Updating postings…" : "Loading postings…"}</p>
      ) : !data?.items.length ? (
        <p className="empty-state">
          {filtered ? (
            "No jobs match these filters."
          ) : view === "saved" ? (
            "Save a job from your inbox to return to it here."
          ) : view === "dismissed" ? (
            "No dismissed jobs."
          ) : fitFilter === "all" ? (
            score ? (
              <>
                Your inbox is empty.
                {navigate && (
                  <button
                    className="secondary mx-auto mt-3"
                    onClick={() => navigate("/settings/schedules")}
                  >
                    Open search &amp; schedules
                  </button>
                )}
              </>
            ) : (
              "Your inbox is empty."
            )
          ) : (
            <>
              No jobs have passed the current filters yet.{" "}
              <button
                className="secondary mx-auto"
                onClick={() => filter({ fit: "all" })}
              >
                Show all jobs
              </button>
            </>
          )}
        </p>
      ) : null}
      <div
        className="stack"
        role="region"
        ref={results}
        tabIndex={-1}
        aria-label="Postings"
        aria-busy={loading}
      >
        {loading &&
          !data &&
          [1, 2, 3].map((key) => (
            <div
              key={key}
              className="inset review-job posting-placeholder"
              aria-hidden="true"
            >
              <span />
              <span />
              <span />
            </div>
          ))}
        {data?.items.map(
          ({
            id,
            posting: p,
            source,
            links,
            last_seen,
            fit,
            fit_detail: detail,
            scores,
            queued,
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
              <div className="posting-preview">
                <div className="row">
                  {selectable && (
                    <label className="posting-select">
                      <input
                        type="checkbox"
                        aria-label={`Select ${p.title} at ${p.company}`}
                        disabled={pending || state !== "ready"}
                        checked={selected.includes(id)}
                        onChange={(event) =>
                          select(
                            event.target.checked
                              ? [...selected, id]
                              : selected.filter((key) => key !== id),
                          )
                        }
                      />
                    </label>
                  )}
                  <h3>
                    <button
                      className="posting-title"
                      aria-controls={"posting-" + id}
                      aria-expanded={!!expanded[id]}
                      onClick={() =>
                        setExpanded((prev) => ({ ...prev, [id]: !prev[id] }))
                      }
                    >
                      {p.title}
                      <ChevronDown size={18} aria-hidden="true" />
                    </button>
                  </h3>
                </div>
                <div className="posting-company">
                  {[
                    p.company,
                    p.location,
                    p.work_mode && (workModes.get(p.work_mode) ?? p.work_mode),
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </div>
                <div className="row posting-match">
                  {expired && <span className="tag">No longer listed</span>}
                  {job_id && (
                    <span className="status-pill status-ready">
                      {package_built ? "Package built" : "Scored"}
                    </span>
                  )}
                  {external_package && (
                    <span className="tag">External package</span>
                  )}
                  {detail?.mode === "pending" ? (
                    <span className="status-pill status-pending">
                      {pendingLabel(detail, queued)}
                    </span>
                  ) : detail?.mode === "opportunity" ? (
                    <span className="status-pill capitalize">
                      {detail.opportunity
                        ? detail.opportunity.tier + " opportunity"
                        : detail.deferred
                          ? "Automatic review off"
                          : detail.retry
                            ? (detail.failures ?? 0) >= 3
                              ? "Automatic retries stopped"
                              : "Review incomplete"
                            : "Awaiting review"}
                    </span>
                  ) : fit == null && !fastAssessment(detail) ? (
                    <span className="tag capitalize">
                      {decision ?? "Not assessed"}
                    </span>
                  ) : (
                    <Rating
                      compact={!expanded[id]}
                      fit={fit}
                      discovery={detail?.mode === "fast" ? "fast" : "estimate"}
                      assessment={fastAssessment(detail)}
                    />
                  )}
                  {salary(p, !!expanded[id])}
                  {possible_package && !external_package && !package_built && (
                    <span className="tag">Possible external package</span>
                  )}
                  {!!detail?.clarification?.length && (
                    <span className="tag">Needs confirmation</span>
                  )}
                </div>
                {!expanded[id] && p.description && (
                  <p className="posting-excerpt">
                    {rolePreview(p.description)}
                  </p>
                )}
              </div>
              {score && (
                <div className="row">
                  {view !== "saved" && (
                    <button
                      disabled={pending}
                      className="secondary"
                      onClick={() => move([id], p.title, "saved")}
                    >
                      <Bookmark size={16} />
                      Save
                    </button>
                  )}
                  {view !== "dismissed" && (
                    <DismissJob
                      title={p.title}
                      disabled={pending}
                      active={active}
                      dismiss={(feedback, finish) =>
                        move(
                          [id],
                          p.title,
                          "dismissed",
                          false,
                          feedback,
                          finish,
                        )
                      }
                    />
                  )}
                  {view !== "inbox" && (
                    <button
                      disabled={pending}
                      className="ghost"
                      onClick={() => move([id], p.title, "inbox")}
                    >
                      <RotateCcw size={16} />
                      {job_id || expired
                        ? "Clear decision"
                        : "Restore to inbox"}
                    </button>
                  )}
                </div>
              )}
              <div
                id={"posting-" + id}
                hidden={!expanded[id]}
                className="stack"
              >
                {expanded[id] && (
                  <>
                    <div className="row posting-sources">
                      {(links ?? [{ source, url: p.url }]).map((link) => (
                        <a
                          key={link.url}
                          href={link.url}
                          target="_blank"
                          rel="noopener noreferrer"
                        >
                          View on {sourceLabel(link, links)} ↗
                        </a>
                      ))}
                      <small>
                        {source} · Last seen {date(last_seen)}
                      </small>
                    </div>
                    <FeedbackNote feedback={dismissal} />
                    {decision &&
                      (fit != null ||
                        fastAssessment(detail) ||
                        detail?.mode === "pending" ||
                        detail?.mode === "opportunity") && (
                        <strong className="capitalize">{decision}</strong>
                      )}
                    {scores && (
                      <div className="row">
                        <strong>Priority · {scores.priority}/100</strong>
                        <span>
                          Desirability ·{" "}
                          {fitOnly
                            ? "Not weighted"
                            : scores.desirability == null
                              ? "Unknown"
                              : scores.desirability + "/100"}
                        </span>
                        {data.priorities?.preset === "legacy" && (
                          <small>Balanced preview</small>
                        )}
                      </div>
                    )}
                    {detail?.mode === "opportunity" && (
                      <div className="stack">
                        {score &&
                          detail.deferred &&
                          detail.opportunity?.depth !== "full" && (
                            <p>
                              Automatic Watch reviews are off. You can still
                              request a full review.
                            </p>
                          )}
                        {detail.retry && !detail.deferred && (
                          <p className="warning">
                            {(detail.failures ?? 0) >= 3
                              ? score
                                ? "Three review attempts failed. Request a full review to try again."
                                : "Three review attempts failed. Automatic retries stopped."
                              : "Fast couldn't complete the review. A later ranking run can retry it."}
                          </p>
                        )}
                        {detail.opportunity && (
                          <>
                            <small className="capitalize">
                              {detail.opportunity.depth} review
                            </small>
                            <p>{detail.opportunity.reason}</p>
                            {detail.opportunity.concern && (
                              <p>
                                <strong>Worth checking</strong> ·{" "}
                                {detail.opportunity.concern}
                              </p>
                            )}
                            <details>
                              <summary>Review evidence</summary>
                              <p>Posting · {detail.opportunity.passage}</p>
                              {detail.opportunity.claim_id && (
                                <p>
                                  Verified experience ·{" "}
                                  {claims?.find(
                                    (c) =>
                                      c.verified_by_user &&
                                      c.id === detail.opportunity?.claim_id,
                                  )?.claim_text ??
                                    "Review your current profile and rerank."}
                                </p>
                              )}
                            </details>
                          </>
                        )}
                        {score &&
                          detail.opportunity?.depth !== "full" &&
                          !expired &&
                          view !== "dismissed" && (
                            <button
                              className="secondary"
                              disabled={pending || data.run_active}
                              onClick={async () => {
                                wait(true);
                                report("");
                                try {
                                  await api(
                                    "/sources/listings/" + id + "/opportunity",
                                    undefined,
                                    "POST",
                                  );
                                  refresh((v) => v + 1);
                                } catch {
                                  report(
                                    "Couldn’t queue a full review. Check opportunity settings and active runs.",
                                  );
                                } finally {
                                  wait(false);
                                }
                              }}
                            >
                              Request full review with Fast
                            </button>
                          )}
                      </div>
                    )}
                    {possible_package &&
                      !external_package &&
                      !package_built && (
                        <p className="warning">
                          Possible external package · Check the company and
                          title before applying.
                        </p>
                      )}
                    {!!detail?.clarification?.length && (
                      <p className="warning">
                        {detail.mode === "fast" || detail.opportunity
                          ? "Reviewed · "
                          : ""}
                        {detail.clarification
                          .map(
                            (reason) =>
                              (
                                ({
                                  confirm_remote_eligibility:
                                    "Confirm whether you can work remotely from Canada",
                                  confirm_location:
                                    "Confirm the office location",
                                  confirm_salary: "Confirm the posted salary",
                                  insufficient_requirements:
                                    "Too few requirements to score",
                                }) as Record<string, string>
                              )[reason] ?? readable(reason),
                          )
                          .join(" · ")}
                      </p>
                    )}
                    {result && !detail?.clarification?.length && (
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
                    <details>
                      <summary>
                        Match evidence and scoring details{" "}
                        <ChevronDown size={18} />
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
                          result?.region_note ===
                            "confirm_remote_eligibility" ||
                          result?.region_note === "confirm_location") && (
                          <p className="warning">
                            Confirm location and remote eligibility with the
                            employer.
                          </p>
                        )}
                        {metadata?.virtual && <p>Virtual location listed</p>}
                        {metadata?.requisition_id && (
                          <p>Requisition {metadata.requisition_id}</p>
                        )}
                        {expires_at && (
                          <p>Posting expires {date(expires_at)}</p>
                        )}
                        {detail && (
                          <div className="info">
                            <strong>
                              {detail.mode === "opportunity"
                                ? "Opportunity review"
                                : detail.mode === "fast"
                                  ? "Fast assessment"
                                  : detail.mode === "pending"
                                    ? pendingLabel(detail, queued)
                                    : "Provisional estimate"}{" "}
                              · Profile v{detail.profile_version}
                            </strong>
                            {scores && (
                              <FactorDetails factors={detail.factors} />
                            )}
                            {!!detail.filters?.length && (
                              <p>
                                Filtered ·{" "}
                                {detail.filters
                                  .map((f) => f.replaceAll("_", " "))
                                  .join(", ")}
                              </p>
                            )}
                            {detail.assessment &&
                              ("qualification" in detail.assessment ? (
                                <Evidence
                                  assessment={detail.assessment}
                                  claims={claims}
                                  navigate={navigate}
                                />
                              ) : (
                                <PreviousAssessment value={detail.assessment} />
                              ))}
                            {detail.similarity !== undefined && (
                              <p>
                                Semantic similarity ·{" "}
                                {detail.similarity.toFixed(3)} (not a fit
                                score).
                                {detail.closest_title_role &&
                                  ` Closest title match: ${detail.closest_title_role}.`}
                                {detail.description_boost &&
                                  " The description increased this job’s similarity."}
                              </p>
                            )}
                            {queued && (
                              <p>
                                Selected for the current Fast run. This list
                                refreshes automatically.
                              </p>
                            )}
                            {detail.mode === "pending" && !queued && (
                              <p>
                                {detail.deferred
                                  ? (deferredReasons[
                                      detail.deferred_reason ?? ""
                                    ] ??
                                    "Outside the current automatic screening selection.")
                                  : detail.retry
                                    ? "Fast could not score this job. Untried jobs take priority on the next run."
                                    : "Waiting for Fast. The next ranking run retries pending jobs."}{" "}
                                You can also score this job manually.
                              </p>
                            )}
                            {(!detail.mode || detail.mode === "provisional") &&
                              detail.points && (
                                <p>
                                  Rules {detail.rules}/100 · Role{" "}
                                  {detail.points.role}
                                  /45 · Confirmed terms {detail.points.evidence}
                                  /35 · Location {detail.points.location}/12 ·
                                  Work mode {detail.points.mode}
                                  /8
                                </p>
                              )}
                            {detail.lowered_for && (
                              <p>
                                Dismissal preference · up to 10 points off for
                                this {detail.lowered_for}
                              </p>
                            )}
                            {(!detail.mode || detail.mode === "provisional") &&
                              detail.matched && (
                                <>
                                  {detail.role && (
                                    <p>Closest role · {detail.role}</p>
                                  )}
                                  <p>
                                    Shared terms ·{" "}
                                    {detail.matched.join(", ") || "None found"}
                                  </p>
                                  {evidence && detail.matched.length > 0 && (
                                    <details>
                                      <summary>
                                        Confirmed experience{" "}
                                        <ChevronDown size={16} />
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
                                </>
                              )}
                          </div>
                        )}
                      </div>
                    </details>
                    <div className="row posting-actions">
                      {job_id
                        ? openRanked && (
                            <button onClick={() => openRanked(job_id)}>
                              Open ranked job
                            </button>
                          )
                        : score &&
                          !external_package &&
                          !expired &&
                          view !== "dismissed" && (
                            <>
                              <button
                                className={build ? "secondary" : ""}
                                onClick={() => score(p)}
                              >
                                {detail?.mode === "fast"
                                  ? "Save assessment"
                                  : "Score with Fast"}
                              </button>
                              {build && (
                                <>
                                  <button onClick={() => build(p)}>
                                    Build resume
                                  </button>
                                  <BuildDisclosure scoring />
                                  <BuildEstimate listing={id} active={active} />
                                </>
                              )}
                            </>
                          )}
                    </div>
                    <JobDescription text={p.description} />
                  </>
                )}
              </div>
            </article>
          ),
        )}
      </div>
      {!listing && state === "ready" && (offset > 0 || data?.more) && (
        <div className="spread inbox-pagination">
          <button
            className="secondary"
            disabled={!offset}
            onClick={() => changePage(offset - 10)}
          >
            Previous
          </button>
          Page {offset / 10 + 1}
          <button
            className="secondary"
            disabled={!data?.more}
            onClick={() => changePage(offset + 10)}
          >
            Next
          </button>
        </div>
      )}
      <DiscoveryHistory
        key={clears}
        readOnly={!score}
        claims={claims}
        navigate={navigate}
        changed={() => {
          set(undefined);
          page(0);
          refresh((v) => v + 1);
        }}
      />
      {score && !listing && <Adzuna score={score} />}
      {score && !listing && !confirmClear && (
        <div className="end">
          <button
            className="secondary danger-text"
            disabled={pending}
            onClick={() => {
              setCleared(false);
              setConfirmClear(true);
              requestAnimationFrame(() =>
                document.getElementById("cancel-clear")?.focus(),
              );
            }}
          >
            Clear all discovered jobs
          </button>
        </div>
      )}
    </section>
  );
}
