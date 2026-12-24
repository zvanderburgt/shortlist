import { ErrorNotice } from "./ErrorNotice";
import { SettingToggle } from "./SettingToggle";
import { Matching } from "./Matching";
import { DiscoveryCoverage } from "./DiscoveryCoverage";
import { CompressionComparison } from "./CompressionComparison";
import { originLabels, ScopeSummary, type RunScope } from "./ScopeSummary";
import { useEffect, useState } from "react";
import { useUnsaved } from "./hooks/useUnsaved";
import { Clock, Download } from "lucide-react";
import { api, cost, date, Run } from "./api";

export type Schedule = {
  recurrence?: "daily" | "weekdays";
  enabled: boolean;
  at: string;
  timezone: string;
};
type QueueState = {
  ready: number;
  cooling: number;
  exhausted: number;
  next_retry_at?: string;
};
type Activity = {
  scope?: RunScope;
  fast_enabled?: boolean;
  allowance?: {
    skip_daily_limits: boolean;
    requests_left: number | null;
    discovery_left: number | null;
    workspace_left: number | null;
    tokens_left: number | null;
    output_reserve: number;
    discovery_usd_left: number | null;
    daily_usd_left: number | null;
    monthly_usd_left: number | null;
  } | null;
  worker: "online" | "offline" | "queue_unavailable";
  next_at: string | null;
  next_timezone?: string | null;
  default_next_at?: string | null;
  cursors?: Record<string, string | null>;
  runs: Array<{
    id: string;
    trigger: "scheduled" | "manual" | "ranking";
    queued_at: string;
    status: "queued" | "running" | "completed" | "partial" | "failed";
    attempts: number;
    last_fast_error?: string | null;
    report:
      | {
          kind: "discovery";
          preview?: boolean;
          resume_daily?: boolean;
          ranking?: {
            top_titles?: string[];
            opportunity_preview?: boolean;
            compare_shared_passages?: boolean;
            exhausted?: number;
            queue_states?: { initial: QueueState; upgrade: QueueState };
            failed_initial?: number;
            failed_upgrade?: number;
            clarification?: number;
            clarification_reviewed?: number;
            clarification_reasons?: Record<string, number>;
            reviewed?: number;
            deferred_unreviewed?: number;
            sources?: Record<
              string,
              { checked: number; filtered: number; held: number }
            >;
            comparison?: {
              newly_filtered: number;
              newly_eligible: number;
              examples: { title: string; reason: string }[];
            };
            filtered?: number;
            today_slots?: number;
            deferred_reasons?: {
              watch: number;
              similarity: number;
              budget: number;
            };
            selected?: number;
            deferred?: number;
            requests?: number;
            screening_error?: string;
            cap?: string;
            count?: number;
            mode?: string;
            pending?: number;
            cached?: number;
            raw_chars?: number;
            sent_chars?: number;
            section_history?: {
              structured_titles: number;
              repeated_sections: number;
              protected_sections: number;
              limited: boolean;
            };
            full?: number;
            computed?: number;
            elapsed_ms?: number;
            rules_ms?: number;
            fallback?: string;
            fast_error?: string;
            invalid_streak?: number;
            review_rejections?: Record<string, number>;
          };
          new: number;
          seen: number;
          boards: number;
          coverage?: { eligible: number; filtered: number; unassessed: number };
          results: {
            source: string;
            company: string;
            origin?: keyof typeof originLabels;
            new?: number;
            seen?: number;
            skipped?: number;
            incomplete?: number;
            expired?: number;
            error?: string;
            excluded?: boolean;
          }[];
        }
      | {
          kind?: "source_check";
          boards: number;
          feeds: number;
          sources: string[];
        }
      | null;
    error_code: string | null;
  }>;
};

type DiscoveryReport = Extract<
  Activity["runs"][number]["report"],
  { kind: "discovery" }
>;

function SourceResults({ report }: { report: DiscoveryReport }) {
  return (
    <details>
      <summary>
        {report.new} new · {report.seen} found · {report.results.length}/
        {report.boards} sources reported
      </summary>
      {report.results.map((b, i) => (
        <p key={i} style={{ overflowWrap: "anywhere" }}>
          {!b.source || b.company === b.source
            ? b.company
            : b.company + " · " + b.source}{" "}
          ·{" "}
          {b.excluded
            ? "Excluded at run time"
            : b.error
              ? b.error.replaceAll("_", " ")
              : `${b.new} new of ${b.seen}`}
          {(b.error || b.excluded) &&
            !!b.new &&
            ` · ${b.new} new before interruption`}
          {!!b.skipped && ` · ${b.skipped} skipped`}
          {!!b.incomplete && ` · ${b.incomplete} incomplete snippets`}
          {!!b.expired && ` · ${b.expired} expired`}
        </p>
      ))}
    </details>
  );
}

function originSummary(rows: DiscoveryReport["results"]) {
  const failed = rows.filter((r) => r.error).length;
  const excluded = rows.filter((r) => r.excluded).length;
  const successful = rows.filter((r) => !r.error && !r.excluded);
  const parts = [`${successful.length} succeeded`];
  if (failed) parts.push(`${failed} failed`);
  if (excluded) parts.push(`${excluded} excluded`);
  const partial = rows.reduce(
    (n, r) => n + (r.error || r.excluded ? (r.new ?? 0) : 0),
    0,
  );
  if (partial) parts.push(`${partial} new before interruption`);
  const metrics = {
    new: "new",
    seen: "found",
    skipped: "skipped",
    incomplete: "incomplete snippets",
  };
  for (const key of Object.keys(metrics) as (keyof typeof metrics)[]) {
    if (successful.length && successful.every((r) => r[key] != null)) {
      const total = successful.reduce((sum, r) => sum + r[key]!, 0);
      parts.push(`${total} ${metrics[key]}`);
    }
  }
  return parts.join(" · ");
}

function LatestDiscovery({ runs }: { runs: Activity["runs"] }) {
  const latest = runs.find(
    (r) =>
      r.trigger !== "ranking" &&
      r.status !== "queued" &&
      r.status !== "running" &&
      (r.report?.kind === "discovery"
        ? !r.report.preview
        : !r.report && r.status === "failed"),
  );
  if (!latest) return null;
  const report = latest.report?.kind === "discovery" ? latest.report : null;
  const coverage = report?.coverage;
  return (
    <div className="inset setting-group">
      <div className="spread">
        <h3>Latest discovery</h3>
        <small>
          {latest.trigger === "manual" ? "Manual" : "Scheduled"} ·{" "}
          {latest.status} · {date(latest.queued_at)}
        </small>
      </div>
      {latest.error_code && (
        <p className="warning">
          {errors[latest.error_code] ?? "Search failed. Try again."}
        </p>
      )}
      {report && (
        <>
          {Object.entries({
            ...originLabels,
            unknown: "Origin not recorded",
          }).map(([origin, label]) => {
            const rows = report.results.filter(
              (r) => (r.origin ?? "unknown") === origin,
            );
            return (
              rows.length > 0 && (
                <p key={origin}>
                  {label}: {originSummary(rows)}
                </p>
              )
            );
          })}
          <SourceResults report={report} />
          {report.ranking?.fallback && (
            <p className="warning">
              {fallbackMessage(report.ranking) ??
                "Ranking was incomplete. See Usage for details."}
            </p>
          )}
          {report.results.some((r) => !r.error && !r.excluded) && (
            <p>
              Unique available jobs from successful sources, excluding dismissed
              and handled jobs:{" "}
              {coverage
                ? `${coverage.eligible} eligible · ${coverage.filtered} filtered · ${coverage.unassessed} unassessed`
                : "eligible and filtered counts unknown."}
            </p>
          )}
        </>
      )}
      <small>
        See Usage → Discovery runs for full history and ranking details.
      </small>
    </div>
  );
}

const clarificationLabels: Record<string, string> = {
  confirm_remote_eligibility: "remote eligibility in Canada",
  confirm_location: "location",
  confirm_salary: "salary",
};

const fallback: Record<string, string> = {
  stopped:
    "Stopped. Completed scores are saved. Choose Rank unranked jobs to continue.",
  rate_limited:
    "The provider rate-limited Fast. Wait for the provider limit to reset before retrying.",
  budget:
    "Discovery or workspace limit reached. Unscored jobs stay pending until the next run.",
  skipped_jobs:
    "Fast skipped jobs that failed or timed out. Choose Rank unranked jobs to retry them.",
  timed_out_jobs:
    "Fast skipped jobs that timed out. Choose Rank unranked jobs to retry them.",
  repeated_timeouts:
    "Fast timed out repeatedly. Check the connection in Settings, then choose Rank unranked jobs to continue.",
  fast_unavailable:
    "Fast could not finish scoring. Check the connection in Settings, then choose Rank unranked jobs to continue.",
  profile_changed:
    "Your experience, preferences or scoring settings changed. Choose Rank existing jobs to apply the latest changes.",
  ranking_failed: "Ranking failed. Retry with Rank existing jobs.",
};
const opportunityFallback: Record<string, string> = {
  stopped: "Stopped. Completed reviews are saved.",
  budget: "Discovery or workspace limit reached. Completed reviews are saved.",
  skipped_jobs: "Some opportunity reviews failed. Existing scores are saved.",
  timed_out_jobs: "Some opportunity reviews timed out.",
  repeated_timeouts:
    "Fast timed out repeatedly. Check the connection in Settings.",
  fast_unavailable:
    "Fast could not finish reviewing. Check the connection in Settings.",
  ranking_failed: "Ranking failed. Check run details before retrying.",
};
function fallbackMessage({
  mode,
  fallback: code,
}: NonNullable<DiscoveryReport["ranking"]>) {
  if (!code) return;
  return mode === "opportunity"
    ? (opportunityFallback[code] ?? fallback[code])
    : fallback[code];
}
const opportunityActions =
  "For opportunity review, Rank unranked jobs handles only ready, unscored jobs and never upgrades scores. Rank existing jobs can also upgrade scores after first passes earn credit. Daily continuation is opt-in. For a manual full review, use the Inbox.";

const capNames: Record<string, string> = {
  discovery_daily: "Discovery daily requests or cost",
  discovery_requests: "Discovery daily requests",
  discovery_cost: "Discovery daily cost",
  max_daily_requests: "Workspace daily requests",
  max_daily_tokens: "Workspace daily tokens",
  daily_usd_cap: "Workspace daily cost",
  monthly_usd_cap: "Workspace monthly cost",
  discovery_disabled: "Fast scoring disabled",
};

const rejectionLabels: Record<string, string> = {
  empty: "empty review list",
  malformed: "invalid review fields",
  job_index: "missing, invalid or duplicate job index",
  passage: "invalid job description quote",
  protected: "privacy or content check",
  claim_index: "invalid verified claim reference",
  evidence: "invalid verified claim quote",
  response_format: "unusable response format",
};

function fastFailure(code: string) {
  if (code === "no_valid_reviews")
    return "The last reply contained no reviews that passed validation.";
  if (code === "configuration")
    return "Check the Fast model and connection in Settings.";
  if (code === "output_limit") return "Fast reached its response length limit.";
  if (code === "transport_error" || code === "connect_timeout")
    return "The connection to Fast failed.";
  if (code === "timeout") return "Fast timed out.";
  if (code === "request_failed") return "The Fast request failed.";
  if (code === "incomplete_stream")
    return "The Fast response ended early or lacked usage data.";
  if (/^http_\d{3}$/.test(code)) {
    const status = Number(code.slice(5));
    const advice = [401, 403, 428].includes(status)
      ? "Check account access in Settings."
      : status === 429 || status >= 500
        ? "Try again later."
        : "Check the selected model and request settings.";
    return `Fast returned HTTP ${status}. ${advice}`;
  }
  return `Fast returned no usable reviews (${code.replaceAll("_", " ")}).`;
}

function queueSummary(state: QueueState) {
  const next =
    state.cooling && state.next_retry_at
      ? ` (earliest retry: ${nextTime(state.next_retry_at, "UTC")})`
      : "";
  return `${state.ready} ready · ${state.cooling} in cooldown${next} · ${state.exhausted} exhausted`;
}

function RunWarnings({ run }: { run: Activity["runs"][number] }) {
  const report = run.report;
  if (report?.kind !== "discovery") return null;
  const ranking = report.ranking;
  const queues = ranking?.queue_states;
  const exhausted = queues
    ? queues.initial.exhausted + queues.upgrade.exhausted
    : ranking?.exhausted;
  const failed = report.results.filter((source) => source.error).length;
  const skipped = report.results.reduce(
    (sum, source) => sum + (source.skipped ?? 0),
    0,
  );
  return (
    <>
      {ranking?.fallback && (
        <p className="warning">
          {ranking.fallback === "fast_unavailable" &&
          ranking.mode === "opportunity" ? (
            <>
              {!!ranking.invalid_streak &&
                `${ranking.invalid_streak} consecutive requests produced no valid reviews. `}
              {ranking.fast_error
                ? fastFailure(ranking.fast_error)
                : run.last_fast_error
                  ? `Last recorded attempt · ${fastFailure(run.last_fast_error)}`
                  : "Fast stopped without a detailed error."}{" "}
              Completed reviews are saved.
            </>
          ) : ranking.fallback === "no_evidence" ? (
            "Verify profile claims before running opportunity review."
          ) : (
            (fallbackMessage(ranking) ?? "Previous ranking was incomplete.")
          )}
          {ranking.fallback === "budget" &&
            ranking.cap &&
            ` ${capNames[ranking.cap] ?? ranking.cap}.`}
        </p>
      )}
      {(!!ranking?.failed_initial || !!ranking?.failed_upgrade) && (
        <p>
          Failed review actions this run · First pass:{" "}
          {ranking.failed_initial ?? 0} · Upgrades:{" "}
          {ranking.failed_upgrade ?? 0}
          {!!ranking.failed_upgrade && " (existing scores kept)"}
        </p>
      )}
      {ranking?.review_rejections && (
        <p>
          Rejected reviews this run ·{" "}
          {Object.entries(ranking.review_rejections)
            .map(
              ([reason, count]) =>
                `${rejectionLabels[reason] ?? "other"}: ${count}`,
            )
            .join(" · ")}
        </p>
      )}
      {report.resume_daily && (
        <p>Daily continuation requested for the next UTC day.</p>
      )}
      {queues && (
        <>
          <p>
            First pass · {ranking.pending} pending without a score ·{" "}
            {queueSummary(queues.initial)}
          </p>
          <p>
            Possible upgrades (already scored) · {queueSummary(queues.upgrade)}.
            Ready means no retry delay at the time of this run, not a guaranteed
            upgrade.
          </p>
        </>
      )}
      {!!exhausted && (
        <p className="warning">
          Automatic retries exhausted for {exhausted}{" "}
          {exhausted === 1 ? "job" : "jobs"}. Retries don’t reset automatically.
          Request a full review from the Inbox to try again.
        </p>
      )}
      {run.status === "partial" && (failed > 0 || skipped > 0) && (
        <p className="warning">
          {failed > 0 &&
            `${failed} ${failed === 1 ? "source" : "sources"} failed. `}
          {skipped > 0 &&
            `${skipped} ${skipped === 1 ? "posting was" : "postings were"} skipped. `}
          Expand the source results below for details.
        </p>
      )}
    </>
  );
}
const errors: Record<string, string> = {
  stop_requested: "Stopping after the current request…",
  all_failed: "All sources failed. Expand the results for details.",
  no_enabled_sources: "No targets were available. Check Boards & feeds.",
  worker_interrupted:
    "The worker stopped twice. Check worker health and try again.",
  invalid_settings: "Review your saved sources and try again.",
};
const zones = Intl.supportedValuesOf?.("timeZone") ?? [
  Intl.DateTimeFormat().resolvedOptions().timeZone,
];
function nextTime(value: string, timezone: string) {
  try {
    return (
      new Date(value).toLocaleString(undefined, {
        timeZone: timezone,
        dateStyle: "medium",
        timeStyle: "short",
      }) +
      " · " +
      timezone
    );
  } catch {
    return new Date(value).toUTCString();
  }
}

type Target = { key: string; label: string; source: string; excluded: boolean };
type Overrides = Record<string, Schedule>;

function Timing({
  value,
  edit,
}: {
  value: Schedule;
  edit: (v: Schedule) => void;
}) {
  return (
    <div className="columns">
      <label>
        Repeat
        <select
          value={value.recurrence ?? "daily"}
          onChange={(e) =>
            edit({
              ...value,
              recurrence: e.target.value as Schedule["recurrence"],
            })
          }
        >
          <option value="daily">Daily</option>
          <option value="weekdays">Weekdays</option>
        </select>
      </label>
      <label>
        Run at
        <input
          required
          type="time"
          value={value.at}
          onChange={(e) => edit({ ...value, at: e.target.value })}
        />
      </label>
      <label>
        Time zone
        <select
          value={value.timezone}
          onChange={(e) => edit({ ...value, timezone: e.target.value })}
        >
          {[...new Set(["UTC", value.timezone, ...zones])].map((zone) => (
            <option key={zone}>{zone}</option>
          ))}
        </select>
      </label>
    </div>
  );
}

function ScheduleEditor({
  target,
  overrides,
  schedule,
  activity,
  save,
}: {
  target: Target;
  overrides: Overrides;
  schedule: Schedule;
  activity?: Activity;
  save: (v: Overrides) => void;
}) {
  const own = overrides[target.key];
  const parent =
    target.key !== target.source && overrides[target.source]
      ? target.source
      : null;
  const key = own ? target.key : parent;
  const effective = key ? overrides[key] : schedule;
  const next = key ? activity?.cursors?.[key] : activity?.default_next_at;
  const [mode, setMode] = useState(
    own ? (own.enabled ? "custom" : "paused") : "inherit",
  );
  const [draft, edit] = useState(effective);
  const updated =
    mode === "inherit" ? undefined : { ...draft, enabled: mode === "custom" };
  const changed =
    updated?.enabled !== own?.enabled ||
    updated?.recurrence !== own?.recurrence ||
    updated?.at !== own?.at ||
    updated?.timezone !== own?.timezone;
  useUnsaved(changed);
  return (
    <form
      className="stack"
      onSubmit={(e) => {
        e.preventDefault();
        const result = { ...overrides };
        if (updated) result[target.key] = updated;
        else delete result[target.key];
        save(result);
      }}
    >
      {target.key !== target.source && (
        <small style={{ overflowWrap: "anywhere" }}>{target.key}</small>
      )}
      <p>
        Effective schedule ·{" "}
        {own ? "Custom" : parent ? "From " + parent : "From default"} ·{" "}
        {effective.enabled
          ? (effective.recurrence === "weekdays" ? "Weekdays" : "Daily") +
            " at " +
            effective.at +
            " · " +
            effective.timezone
          : "Paused"}
      </p>
      {target.excluded ? (
        <small>Excluded by current source selection</small>
      ) : (
        effective.enabled &&
        next && <small>Next run {nextTime(next, effective.timezone)}</small>
      )}
      <label>
        Schedule mode
        <select value={mode} onChange={(e) => setMode(e.target.value)}>
          <option value="inherit">Inherit {parent ?? "default"}</option>
          <option value="custom">Custom schedule</option>
          <option value="paused">Pause automatic searches</option>
        </select>
      </label>
      {mode === "custom" && <Timing value={draft} edit={edit} />}
      {changed && (
        <div className="end">
          <button
            type="button"
            className="ghost"
            onClick={() => {
              setMode(own ? (own.enabled ? "custom" : "paused") : "inherit");
              edit(effective);
            }}
          >
            Cancel
          </button>
          <button>Save override</button>
        </div>
      )}
    </form>
  );
}

function useActivity(
  activePanel: boolean,
  version?: number,
  schedule?: Schedule,
) {
  const [activity, set] = useState<Activity>();
  const [failure, fail] = useState("");
  const [revision, refresh] = useState(0);
  useEffect(() => {
    if (!activePanel) {
      set(undefined);
      return;
    }
    const controller = new AbortController();
    let timer: number;
    async function poll() {
      let delay = 20000;
      try {
        const result = await api<Activity>(
          "/sources/runs",
          undefined,
          "GET",
          controller.signal,
        );
        if (controller.signal.aborted) return;
        set(result);
        fail("");
        if (
          result.runs.some(
            (r) => r.status === "queued" || r.status === "running",
          )
        )
          delay = 2000;
      } catch (error) {
        if (!controller.signal.aborted)
          fail(
            error instanceof Error
              ? error.message
              : "Check your connection and retry.",
          );
      }
      if (!controller.signal.aborted) timer = window.setTimeout(poll, delay);
    }
    void poll();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [revision, activePanel, version, schedule]);
  return { activity, failed: !!failure, failure, refresh };
}

export function Discovery({
  activePanel,
  schedule,
  version,
  targets,
  overrides,
  saveOverrides,
  save,
  run,
}: {
  schedule: Schedule;
  version: number;
  activePanel: boolean;
  targets: Target[];
  overrides: Overrides;
  saveOverrides: (v: Overrides) => void;
  save: (s: Schedule) => void;
  run: Run;
}) {
  const [chosen, choose] = useState("");
  const target = targets.find((t) => t.key === chosen);
  const [draft, edit] = useState(schedule);
  const { activity, failed, failure, refresh } = useActivity(
    activePanel,
    version,
    schedule,
  );
  const changed =
    draft.recurrence !== schedule.recurrence ||
    draft.enabled !== schedule.enabled ||
    draft.at !== schedule.at ||
    draft.timezone !== schedule.timezone;
  useUnsaved(changed);
  const allowance = activity?.allowance;
  const dollarsLeft = (v: number | null) =>
    v === null ? "Unlimited" : cost(String(v));
  const active = failed
    ? undefined
    : activity?.runs.find(
        (r) => r.status === "queued" || r.status === "running",
      );
  const current = active?.report?.kind === "discovery" ? active.report : null;
  const ranking = active?.trigger === "ranking" || current?.ranking;
  return (
    <div className="stack">
      <section className="card stack">
        <div className="setting-heading">
          <div className="spread">
            <div className="title">
              <Clock size={20} />
              <h2>Job discovery</h2>
            </div>
            <button
              disabled={
                !activity ||
                failed ||
                !!active ||
                activity.scope?.targets.every((t) => t.reason !== null)
              }
              onClick={() =>
                run("Queueing job discovery", async () => {
                  await api("/sources/runs", undefined, "POST");
                  refresh((v) => v + 1);
                })
              }
            >
              {!active
                ? "Run now"
                : current?.preview
                  ? "Previewing…"
                  : ranking
                    ? "Ranking…"
                    : "Searching…"}
            </button>
          </div>
          <p>
            Discovery checks eligibility and groups duplicate postings before
            scoring. Review results in Shortlist. Qualification compares the
            job’s requirements with confirmed experience. Preference fit is
            separate.
          </p>
        </div>
        {failed ? (
          <ErrorNotice
            message={failure}
            summary="Couldn’t refresh discovery status."
          >
            <button className="secondary" onClick={() => refresh((v) => v + 1)}>
              Retry
            </button>
          </ErrorNotice>
        ) : (
          activity && (
            <div
              className={activity.worker === "online" ? "info" : "warning"}
              role="status"
            >
              {activity.worker === "online"
                ? "Worker online"
                : activity.worker === "offline"
                  ? "Worker offline"
                  : "Queue unavailable"}
              {activity.worker !== "online" &&
                " · Queued searches will resume when the worker reconnects."}
              {activity.next_at && (
                <>
                  {" "}
                  · Next run{" "}
                  {nextTime(
                    activity.next_at,
                    activity.next_timezone ?? schedule.timezone,
                  )}
                </>
              )}
            </div>
          )
        )}
        {!failed && activity && (
          <>
            <ScopeSummary scope={activity.scope} />
            <LatestDiscovery runs={activity.runs} />
          </>
        )}
        <div className="setting-group">
          <p>
            Preview saved screening settings without spending Fast requests or
            changing scores. First use downloads the local model. View results
            in Usage → Discovery runs.
          </p>
          <button
            className="secondary"
            disabled={!!active}
            onClick={() =>
              run("Queueing screening preview", async () => {
                await api("/sources/rank?preview=true", undefined, "POST");
                refresh((v) => v + 1);
              })
            }
          >
            Preview screening
          </button>
        </div>
        <details>
          <summary>
            Which ranking option should I use for opportunity review?
          </summary>
          <p>{opportunityActions}</p>
        </details>
        <div className="end">
          {[false, true].map((unrankedOnly) => (
            <button
              key={String(unrankedOnly)}
              className="secondary"
              disabled={!!active}
              onClick={() =>
                run("Queueing ranking", async () => {
                  const query = unrankedOnly ? "?unranked_only=true" : "";
                  await api(`/sources/rank${query}`, undefined, "POST");
                  refresh((v) => v + 1);
                })
              }
            >
              {unrankedOnly ? "Rank unranked jobs" : "Rank existing jobs"}
            </button>
          ))}
        </div>
      </section>
      <section className="card setting-group">
        <Matching
          run={run}
          onSaved={() => refresh((v) => v + 1)}
          allowance={
            !failed &&
            activity?.fast_enabled &&
            (allowance ? (
              <div className="inset">
                <div className="spread">
                  <strong>Fast allowance today</strong>
                  <small>
                    {allowance.skip_daily_limits
                      ? "Daily limits skipped"
                      : "Daily limits reset at 00:00 UTC"}
                  </small>
                </div>
                <p>
                  {allowance.requests_left === null
                    ? "Unlimited requests"
                    : `Up to ${allowance.requests_left.toLocaleString()} ${allowance.requests_left === 1 ? "request" : "requests"} left`}{" "}
                  ·{" "}
                  {allowance.tokens_left === null
                    ? "Unlimited shared tokens"
                    : `${allowance.tokens_left.toLocaleString()} shared tokens left`}
                </p>
                {allowance.requests_left === 0 ? (
                  <p className="warning">
                    {allowance.discovery_left === 0 ? "Discovery" : "Workspace"}{" "}
                    request limit reached.
                  </p>
                ) : allowance.tokens_left !== null &&
                  allowance.tokens_left <= allowance.output_reserve ? (
                  <p className="warning">
                    Not enough tokens for the next job. Fast reserves{" "}
                    {allowance.output_reserve.toLocaleString()} output tokens
                    plus the input.
                  </p>
                ) : null}
                {(allowance.daily_usd_left === 0 ||
                  allowance.monthly_usd_left === 0) && (
                  <p className="warning">
                    Workspace{" "}
                    {allowance.monthly_usd_left === 0 ? "monthly" : "daily"}{" "}
                    spending limit reached.
                  </p>
                )}
                {allowance.discovery_usd_left === 0 && (
                  <p className="warning">
                    Discovery’s daily cost limit is used up. Only zero-cost
                    requests can proceed.
                  </p>
                )}
                <details>
                  <summary>What limits Fast?</summary>
                  <p>
                    Requests remaining:{" "}
                    {allowance.discovery_left?.toLocaleString() ?? "Unlimited"}{" "}
                    in Discovery and{" "}
                    {allowance.workspace_left?.toLocaleString() ?? "Unlimited"}{" "}
                    under the workspace share. The smaller allowance applies.
                    Repairs count separately.
                  </p>
                  <p>
                    Estimated USD remaining:{" "}
                    {dollarsLeft(allowance.discovery_usd_left)} in Discovery
                    today · {dollarsLeft(allowance.daily_usd_left)} shared today
                    · {dollarsLeft(allowance.monthly_usd_left)} shared this
                    month.
                  </p>
                  <p>
                    Finite shared limits reserve 20% for interactive work.
                    Token, cost and provider limits can stop scoring before
                    requests run out.
                  </p>
                </details>
              </div>
            ) : (
              <p className="warning">
                Fast allowance unavailable. Check the saved connection in
                Settings.
              </p>
            ))
          }
        />
      </section>
      <section className="card stack">
        <h2>Scheduling</h2>
        <form
          className="inset stack"
          onSubmit={(e) => {
            e.preventDefault();
            save(draft);
          }}
        >
          <SettingToggle
            title="Default schedule"
            description={
              draft.recurrence === "weekdays"
                ? "Weekday schedule for sources without an override."
                : "Daily schedule for sources without an override."
            }
            checked={draft.enabled}
            onChange={(e) => edit({ ...draft, enabled: e.target.checked })}
          />
          {draft.enabled && <Timing value={draft} edit={edit} />}
          {changed && (
            <div className="end">
              <button
                type="button"
                className="ghost"
                onClick={() => edit(schedule)}
              >
                Cancel
              </button>
              <button>Save schedule</button>
            </div>
          )}
        </form>
        <div className="inset setting-group">
          <div className="setting-heading">
            <h3>Board and source schedules</h3>
            <p>
              Boards inherit their source schedule. Sources inherit the default
              above. Pausing an automatic search does not affect Run now.
            </p>
          </div>
          <label>
            Board or source
            <select
              value={target?.key ?? ""}
              onChange={(e) => choose(e.target.value)}
            >
              <option value="">Choose a board or source</option>
              {targets.map((t) => (
                <option key={t.key} value={t.key}>
                  {t.label}
                  {overrides[t.key]
                    ? overrides[t.key].enabled
                      ? " · Custom"
                      : " · Paused"
                    : ""}
                </option>
              ))}
            </select>
          </label>
          {target && (
            <ScheduleEditor
              key={target.key + ":" + version}
              target={target}
              schedule={schedule}
              overrides={overrides}
              activity={activity}
              save={saveOverrides}
            />
          )}
        </div>
      </section>
    </div>
  );
}

async function downloadDiagnostics(id: string) {
  const data = await api(`/sources/runs/${id}/diagnostics`);
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }),
  );
  const link = document.createElement("a");
  link.href = url;
  link.download = `shortlist-ranking-${id.slice(0, 8)}.json`;
  link.click();
  setTimeout(URL.revokeObjectURL, 5000, url);
}

export function DiscoveryRuns({ run }: { run: Run }) {
  const { activity, failed, failure, refresh } = useActivity(true);
  const [expanded, setExpanded] = useState(false);
  const runs = activity?.runs ?? [];
  const visibleRuns = expanded ? runs : runs.slice(0, 3);
  return (
    <section className="card stack">
      <h3>Discovery runs</h3>
      <DiscoveryCoverage />
      {failed && (
        <ErrorNotice
          message={failure}
          summary="Couldn’t refresh discovery runs."
        >
          <button className="secondary" onClick={() => refresh((v) => v + 1)}>
            Retry
          </button>
        </ErrorNotice>
      )}
      {!failed && !activity && <p>Loading discovery runs…</p>}
      {activity?.runs.length === 0 && (
        <p>
          No discovery runs yet. Start a search in Settings → Search &
          schedules.
        </p>
      )}
      {visibleRuns.some(
        (r) =>
          r.report?.kind === "discovery" &&
          r.report.ranking?.mode === "opportunity",
      ) && <small>{opportunityActions}</small>}
      {visibleRuns.map((r) => (
        <div key={r.id} className="inset">
          <div className="spread">
            <strong>
              {r.report?.kind === "discovery" && r.report.preview
                ? "Screening preview"
                : r.trigger === "ranking"
                  ? "Ranking"
                  : r.trigger === "manual"
                    ? "Manual"
                    : "Scheduled"}{" "}
              · {r.status}
            </strong>
            {date(r.queued_at)}
          </div>
          <RunWarnings run={r} />
          {r.report?.kind === "discovery" &&
            r.report.ranking?.compare_shared_passages &&
            r.status !== "running" &&
            r.status !== "queued" && (
              <CompressionComparison id={r.id} run={run} />
            )}
          {(r.trigger === "ranking" ||
            (r.report?.kind === "discovery" && r.report.ranking)) &&
            !(r.report?.kind === "discovery" && r.report.preview) && (
              <div className="row">
                <button
                  className="secondary"
                  onClick={() =>
                    run("Exporting ranking diagnostics", () =>
                      downloadDiagnostics(r.id),
                    )
                  }
                >
                  <Download size={16} /> Export diagnostics
                </button>
                <small>
                  JSON with timings, counts and recent Fast attempts. No job
                  text, profile details, prompts or replies.
                </small>
              </div>
            )}
          {r.attempts > 1 && <p>Attempt {r.attempts}</p>}
          {(r.status === "queued" || r.status === "running") &&
            r.report?.kind === "discovery" &&
            !r.report.preview &&
            (r.trigger === "ranking" || r.report.ranking) &&
            !r.error_code && (
              <button
                className="secondary"
                onClick={() =>
                  run("Stopping ranking", async () => {
                    await api(`/sources/runs/${r.id}/stop`, undefined, "POST");
                    refresh((v) => v + 1);
                  })
                }
              >
                Stop ranking
              </button>
            )}
          {r.error_code && (
            <p>{errors[r.error_code] ?? "Search failed. Try again."}</p>
          )}
          {r.report?.kind === "discovery" && r.report.ranking && (
            <>
              {r.report.preview && r.report.ranking.count !== undefined && (
                <p>
                  {r.report.ranking.count} checked ·{" "}
                  {r.report.ranking.filtered !== undefined &&
                    `${r.report.ranking.filtered} filtered · `}
                  {r.report.ranking.opportunity_preview ? (
                    <>
                      {r.report.ranking.pending} eligible for opportunity review
                      before cache checks.{" "}
                    </>
                  ) : (
                    <>
                      {r.report.ranking.cached} cached ·{" "}
                      {r.report.ranking.pending} eligible and uncached.{" "}
                    </>
                  )}
                  No Fast requests made.
                </p>
              )}
              {r.report.ranking.comparison && (
                <p>
                  Compared with the last ranking, initial screening would
                  exclude {r.report.ranking.comparison.newly_filtered} more and
                  admit {r.report.ranking.comparison.newly_eligible} previously
                  excluded jobs.
                  {r.report.ranking.comparison.examples.map(
                    ({ title, reason }, i) => (
                      <span key={i}>
                        <br />
                        {title} · {reason.replaceAll("_", " ")}
                      </span>
                    ),
                  )}
                </p>
              )}
              {r.report.ranking.sources && (
                <details>
                  <summary>
                    Initial screening by source ·{" "}
                    {r.report.ranking.clarification} need clarification
                    {r.report.ranking.clarification_reviewed != null &&
                      !!r.report.ranking.clarification &&
                      ` · ${r.report.ranking.clarification_reviewed} of these already reviewed`}
                  </summary>
                  {!!r.report.ranking.clarification &&
                    r.report.ranking.clarification_reasons && (
                      <p>
                        A job can have several open questions and still receive
                        a review.{" "}
                        {Object.entries(r.report.ranking.clarification_reasons)
                          .map(
                            ([reason, count]) =>
                              `${count} need confirmation of ${clarificationLabels[reason] ?? reason.replaceAll("_", " ")}`,
                          )
                          .join(" · ")}
                      </p>
                    )}
                  {Object.entries(r.report.ranking.sources).map(
                    ([source, counts]) => (
                      <p key={source}>
                        {source}: {counts.checked} unique jobs ·{" "}
                        {counts.filtered} excluded · {counts.held} flagged for
                        clarification
                      </p>
                    ),
                  )}
                </details>
              )}
              {r.report.ranking.selected !== undefined && (
                <p>
                  {r.report.ranking.selected} selected ·{" "}
                  {r.report.ranking.deferred} deferred ·{" "}
                  {r.report.ranking.requests} distinct inputs before token and
                  cost checks
                </p>
              )}
              {r.report.ranking.today_slots !== undefined && (
                <p>
                  Preview uses a fresh day’s request allowance. At preview time,
                  up to {r.report.ranking.today_slots.toLocaleString()} requests
                  remained today.
                </p>
              )}
              {r.report.ranking.deferred_reasons &&
                !!r.report.ranking.deferred && (
                  <p>
                    Deferred: {r.report.ranking.deferred_reasons.similarity}{" "}
                    below cutoff · {r.report.ranking.deferred_reasons.watch}{" "}
                    Watch excluded · {r.report.ranking.deferred_reasons.budget}{" "}
                    over request allowance
                  </p>
                )}
              {!!r.report.ranking.top_titles?.length && (
                <p>First in queue: {r.report.ranking.top_titles.join(" · ")}</p>
              )}
              {r.report.ranking.screening_error && (
                <p className="warning">
                  {r.report.ranking.screening_error === "no_roles"
                    ? "Set target roles in Job Preferences to screen jobs."
                    : "Local model unavailable. Check the worker’s model download."}{" "}
                  Using rules order instead.
                </p>
              )}
              {!r.report.preview && r.report.ranking.count !== undefined && (
                <p>
                  {r.report.ranking.count} checked ·{" "}
                  {r.report.ranking.filtered !== undefined &&
                    `${r.report.ranking.filtered} filtered · `}
                  {r.report.ranking.mode === "opportunity" ? (
                    <>
                      {r.report.ranking.reviewed != null
                        ? `${r.report.ranking.reviewed} unique jobs reviewed`
                        : `${r.report.ranking.computed} review actions`}{" "}
                      {!r.report.ranking.queue_states &&
                        r.report.ranking.pending != null &&
                        `· ${r.report.ranking.pending} pending`}
                      {!!r.report.ranking.deferred_unreviewed &&
                        ` · ${r.report.ranking.deferred_unreviewed} Watch jobs deferred`}{" "}
                      · {r.report.ranking.full ?? 0} full reviews this run ·{" "}
                      {r.report.ranking.cached} cached
                      {!!r.report.ranking.raw_chars && (
                        <>
                          {" "}
                          ·{" "}
                          {Math.round(
                            100 *
                              (1 -
                                (r.report.ranking.sent_chars ?? 0) /
                                  r.report.ranking.raw_chars),
                          )}
                          % fewer description characters
                        </>
                      )}
                    </>
                  ) : r.report.ranking.mode === "fast" ? (
                    `${r.report.ranking.computed} Fast · ${r.report.ranking.cached} cached · ${(r.report.ranking.pending ?? 0) - (r.report.ranking.deferred ?? 0)} pending`
                  ) : r.report.ranking.mode === "off" ? (
                    "Local rules"
                  ) : (
                    "Previous ranking"
                  )}{" "}
                  {r.report.ranking.elapsed_ms != null && (
                    <>
                      · {r.report.ranking.elapsed_ms} ms{" "}
                      {r.report.ranking.mode === "opportunity" &&
                      r.report.ranking.reviewed == null
                        ? "last worker slice"
                        : "processing"}
                    </>
                  )}
                  {r.report.ranking.rules_ms != null && (
                    <> · {r.report.ranking.rules_ms} ms rules</>
                  )}
                </p>
              )}
              {r.report.ranking.section_history && (
                <p>
                  {r.report.ranking.section_history.structured_titles ? (
                    <>
                      Compared{" "}
                      {r.report.ranking.section_history.structured_titles}{" "}
                      distinct titles with structured descriptions
                      {r.report.ranking.section_history.limited
                        ? " (sampled)"
                        : ""}
                      . Repeated sections ·{" "}
                      {r.report.ranking.section_history.repeated_sections} ·
                      Protected by content checks ·{" "}
                      {r.report.ranking.section_history.protected_sections}.{" "}
                      This comparison removes no text.
                    </>
                  ) : (
                    "No structured job descriptions available for section comparison."
                  )}
                </p>
              )}
            </>
          )}
          {r.trigger === "ranking" ? null : r.report?.kind === "discovery" ? (
            <SourceResults report={r.report} />
          ) : (
            r.report && (
              <p>
                Selection check · {r.report.boards} boards · {r.report.feeds}{" "}
                feeds · {r.report.sources.join(", ")}
              </p>
            )
          )}
        </div>
      ))}
      {runs.length > 3 && (
        <button
          className="secondary"
          aria-expanded={expanded}
          onClick={() => setExpanded(!expanded)}
        >
          {expanded ? "Show latest 3 runs" : `Show all ${runs.length} runs`}
        </button>
      )}
    </section>
  );
}
