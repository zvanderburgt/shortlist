import { useEffect, useRef, useState } from "react";
import { ChevronDown } from "lucide-react";
import {
  api,
  ApiError,
  dismissalReasons,
  milestones,
  type Job,
  type Run,
  type Summary,
} from "./api";
import type { Navigate } from "./hooks/useNavigation";
import { useUnsaved } from "./hooks/useUnsaved";
import { localDate } from "./ActionAgenda";

type Stage = keyof typeof milestones;
const stages = Object.keys(milestones) as Stage[];

export function latestMilestone(job: Job) {
  const last = stages.filter((key) => job.outcomes?.[key]).at(-1);
  return last && milestones[last] + " · " + job.outcomes?.[last];
}

export type ApplicationDraft = {
  original: NonNullable<Job["outcomes"]>;
  revision?: number;
  dates: NonNullable<Job["outcomes"]>;
  resume: string;
  next: Job["next_action"];
  finishing?: boolean;
};

function fromJob(job: Job): ApplicationDraft {
  return {
    original: job.outcomes ?? {},
    dates: job.outcomes ?? {},
    revision: job.tracking_revision,
    resume: job.submitted_variant_id ?? (job.external_resume ? "external" : ""),
    next: job.next_action ?? null,
  };
}

export function HistoryEditor({
  job,
  run,
  saved,
  navigate,
  fragment,
  draft,
  retain,
}: {
  job: Job;
  run: Run;
  saved: (job: Job) => void;
  navigate?: Navigate;
  fragment?: string;
  draft?: ApplicationDraft;
  retain?: (draft?: ApplicationDraft) => void;
}) {
  const [local, setLocal] = useState<ApplicationDraft>();
  const store = retain ?? setLocal;
  const pending = retain ? draft : local;
  const dirty = !!pending;
  const [lastSaved, setLastSaved] = useState<Job>();
  const value = pending ?? fromJob(!retain && lastSaved ? lastSaved : job);
  const { original, dates, revision, resume, next, finishing } = value;
  const [confirmed, confirm] = useState(false);
  const [conflict, setConflict] = useState<Job>();
  const latest =
    conflict ?? (revision !== job.tracking_revision ? job : undefined);
  const [expanded, expand] = useState(dirty);
  const [versions, setVersions] = useState<Summary[]>();
  const [failed, fail] = useState(false);
  const applied = useRef<HTMLInputElement>(null);
  const due = useRef<HTMLInputElement>(null);
  const [focus, move] = useState<"applied" | "action">();
  useUnsaved(dirty && !retain);
  function edit(fields: Partial<ApplicationDraft>) {
    store({ ...value, ...fields });
    confirm(false);
  }
  function dateChange(key: Stage, date: string) {
    const changed = { ...dates };
    if (date) changed[key] = date;
    else delete changed[key];
    edit({
      dates: changed,
      ...(key === "applied" && !date ? { resume: "" } : {}),
    });
  }
  function start(target: "applied" | "action") {
    expand(true);
    move(target);
  }
  useEffect(() => {
    const record = new URLSearchParams(fragment).get("record");
    if (
      record &&
      (!pending ||
        pending.resume === fromJob(job).resume ||
        pending.resume === record ||
        window.confirm(
          "Replace the résumé in your unsaved application with this version?",
        ))
    ) {
      // A new export can be created while this job stays mounted behind Tailor.
      setVersions(undefined);
      fail(false);
      edit({ resume: record });
      start("applied");
    } else if (fragment === "action") start("action");
    if (record || fragment === "action")
      navigate?.("/shortlist/" + job.id, true);
  }, [fragment]);
  useEffect(() => {
    if (focus) {
      (focus === "action" ? due : applied).current?.focus();
      move(undefined);
    }
  }, [focus]);
  useEffect(() => {
    if (
      !expanded ||
      (!job.package_built && (!resume || resume === "external")) ||
      versions ||
      failed
    )
      return;
    const controller = new AbortController();
    api<Summary[]>(
      "/jobs/" + job.id + "/variants",
      undefined,
      "GET",
      controller.signal,
    )
      .then((items) => {
        if (!controller.signal.aborted)
          setVersions(items.filter((s) => s.kind === "export"));
      })
      .catch(() => {
        if (!controller.signal.aborted) fail(true);
      });
    return () => controller.abort();
  }, [expanded, job.id, job.package_built, resume, versions, failed]);

  function save() {
    run("Saving application history", async () => {
      const timezone =
        Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
      const tracking =
        revision === undefined
          ? {}
          : {
              tracking_revision: revision,
              submitted_variant_id:
                resume && resume !== "external" ? resume : null,
              external_resume: resume === "external",
              next_action: next,
            };
      try {
        const updated = await api<Job>(
          "/jobs/" + job.id + "/outcomes",
          { original, outcomes: dates, timezone, ...tracking },
          "PUT",
        );
        saved(updated);
        if (!retain) setLastSaved(updated);
        store(undefined);
        setConflict(undefined);
        confirm(true);
      } catch (error) {
        if (
          error instanceof ApiError &&
          error.status === 409 &&
          revision !== undefined
        ) {
          const current = await api<Job>("/jobs/" + job.id);
          setConflict(current);
          return;
        }
        throw error;
      }
    });
  }
  function discard() {
    if (latest) saved(latest);
    setConflict(undefined);
    store(undefined);
    confirm(false);
  }
  const savedAction = job.next_action;
  return (
    <div className="stack">
      <div className="row">
        <button className="secondary" onClick={() => start("applied")}>
          {job.outcomes?.applied ? "Edit application" : "Record application"}
        </button>
        {job.submitted_variant_id && navigate && (
          <button
            className="secondary"
            onClick={() =>
              navigate(
                "/shortlist/" +
                  job.id +
                  "/tailor#variant=" +
                  job.submitted_variant_id,
              )
            }
          >
            Open submitted résumé v{job.submitted_version}
          </button>
        )}
        {job.external_resume && <span className="tag">External résumé</span>}
        {!savedAction && (
          <button
            className="ghost"
            onClick={() => {
              if (!next)
                edit({ next: { title: "Follow up", due: "", note: "" } });
              start("action");
            }}
          >
            Plan next action
          </button>
        )}
      </div>
      {savedAction && (
        <div className="inset spread">
          <div>
            <strong>{savedAction.title}</strong> · {savedAction.due}
            {job.application_state !== "in_progress" &&
              job.application_state && <small> · Paused while archived</small>}
          </div>
          <div className="row">
            <button
              className="secondary"
              onClick={() => {
                edit({ next: null, finishing: true });
                expand(true);
              }}
            >
              Done
            </button>
            <button
              className="ghost"
              onClick={() => {
                if (!next) edit({ next: savedAction, finishing: false });
                start("action");
              }}
            >
              Reschedule
            </button>
            <button
              className="ghost"
              onClick={() => {
                edit({ next: null, finishing: false });
                expand(true);
              }}
            >
              Clear
            </button>
          </div>
        </div>
      )}
      <details
        open={expanded}
        onToggle={(event) => expand(event.currentTarget.open)}
      >
        <summary>
          Application history{" "}
          {latestMilestone(job) && " · " + latestMilestone(job)}
          {dirty && <span className="tag">Unsaved changes</span>}
          <ChevronDown size={16} />
        </summary>
        <form
          className="stack"
          onSubmit={(event) => {
            event.preventDefault();
            save();
          }}
        >
          {next && (
            <fieldset className="inset stack">
              <legend>Next action</legend>
              <div className="columns">
                <label>
                  Action
                  <input
                    required
                    maxLength={120}
                    value={next.title}
                    onChange={(event) =>
                      edit({ next: { ...next, title: event.target.value } })
                    }
                  />
                </label>
                <label>
                  Due date
                  <input
                    ref={due}
                    type="date"
                    required
                    value={next.due}
                    onChange={(event) =>
                      edit({ next: { ...next, due: event.target.value } })
                    }
                  />
                </label>
              </div>
              <label>
                Private note (optional)
                <textarea
                  maxLength={1000}
                  value={next.note}
                  onChange={(event) =>
                    edit({ next: { ...next, note: event.target.value } })
                  }
                />
              </label>
              <small>
                Only the action and due date appear in your in-app Digest. This
                reminder stays out of email and model requests. Completing or
                clearing it removes its note.
              </small>
            </fieldset>
          )}
          {savedAction && !next && (
            <p role="status" className="info">
              {finishing
                ? "Optionally add a milestone date below, then save to complete this action and remove its note."
                : "Save to clear this reminder and its note."}
            </p>
          )}
          <p>
            Enter dates for events that already happened. Clear a date to remove
            it. Only an application date counts as a submission.
            {job.submitted_variant_id || job.external_resume
              ? " Removing the application date also removes the résumé link."
              : ""}
          </p>
          <div className="columns">
            {stages.map((key) => (
              <label key={key}>
                {milestones[key]}
                <input
                  ref={key === "applied" ? applied : undefined}
                  type="date"
                  name={key}
                  max={localDate()}
                  required={key === "applied" && !!resume}
                  value={dates[key] ?? ""}
                  onChange={(event) => dateChange(key, event.target.value)}
                />
              </label>
            ))}
            <label>
              Submitted résumé
              <select
                value={resume}
                onChange={(event) => edit({ resume: event.target.value })}
              >
                <option value="">Unknown</option>
                <option value="external">External résumé</option>
                {resume &&
                  resume !== "external" &&
                  !versions?.some((v) => v.id === resume) && (
                    <option value={resume}>
                      {resume === job.submitted_variant_id
                        ? "Saved v" + job.submitted_version
                        : "Selected export"}
                    </option>
                  )}
                {versions?.map((v) => (
                  <option key={v.id} value={v.id}>
                    Saved v{v.version_num} ·{" "}
                    {new Date(v.created_at).toLocaleDateString()}
                  </option>
                ))}
              </select>
            </label>
          </div>
          {failed && (
            <div className="warning">
              Couldn’t load saved versions.{" "}
              <button
                type="button"
                className="ghost"
                onClick={() => fail(false)}
              >
                Retry
              </button>
            </div>
          )}
          {latest && (
            <div className="warning stack" role="alert">
              <strong>
                Another tab updated this application. Your draft is still above.
              </strong>
              <div>
                <p>Latest saved details</p>
                {stages.map(
                  (key) =>
                    latest.outcomes?.[key] && (
                      <p key={key}>
                        {milestones[key]} · {latest.outcomes[key]}
                      </p>
                    ),
                )}
                {!Object.keys(latest.outcomes ?? {}).length && (
                  <p>No milestone dates</p>
                )}
                <p>
                  {latest.submitted_variant_id
                    ? "Résumé v" + latest.submitted_version
                    : latest.external_resume
                      ? "External résumé"
                      : "No résumé recorded"}
                </p>
                <p>
                  {latest.next_action
                    ? [
                        latest.next_action.title,
                        latest.next_action.due,
                        latest.next_action.note,
                      ]
                        .filter(Boolean)
                        .join(" · ")
                    : "No next action"}
                </p>
              </div>
              <button
                type="button"
                className="secondary"
                onClick={() => {
                  saved(latest);
                  edit({
                    original: latest.outcomes ?? {},
                    revision: latest.tracking_revision,
                  });
                  setConflict(undefined);
                }}
              >
                Keep my draft for review
              </button>
              <small>
                Saving it will replace the latest details. Discard to use the
                saved version.
              </small>
            </div>
          )}
          <div className="spread">
            <small>
              Recording a milestone leaves the job in its current list.
            </small>
            <div className="row">
              {dirty && (
                <button type="button" className="ghost" onClick={discard}>
                  Discard
                </button>
              )}
              <button disabled={!dirty || !!latest}>Save history</button>
            </div>
          </div>
          {confirmed && <p role="status">Application history saved.</p>}
        </form>
      </details>
    </div>
  );
}

type Report = {
  first: string | null;
  last: string | null;
  totals: Partial<
    Record<
      "applied" | "progressed" | "pending" | "withdrawn" | "rejected",
      number
    >
  >;
  minimum: number;
  qualification: Record<
    "progressed" | "rejected",
    { count: number; mean: number }
  > | null;
  cohorts: { mode: string; known: number; progressed: number }[];
  recurring: { reason: keyof typeof adjustments; count: number }[];
};

const adjustments = {
  role: "target roles",
  seniority: "seniority limits",
  skills: "core skills",
  compensation: "minimum salary",
  commute: "commute radius",
  work_mode: "preferred work arrangements",
  industry: "work context",
  management: "roles to avoid",
};

export function FeedbackReport({
  run,
  navigate,
}: {
  run: Run;
  navigate: Navigate;
}) {
  const [report, set] = useState<Report>();
  const totals = report?.totals;
  const top = report?.cohorts[0];
  const runnerUp = report?.cohorts[1];
  const coverage = report?.qualification;
  return (
    <details className="card">
      <summary>
        Application results and dismissal patterns <ChevronDown size={16} />
      </summary>
      <div className="stack">
        <p>
          Review your recorded applications and recurring dismissal reasons
          across both lists. Recommendations leave preferences unchanged.
        </p>
        <button
          className="secondary"
          onClick={() =>
            run("Checking local patterns", async () =>
              set(await api<Report>("/jobs/feedback")),
            )
          }
        >
          {report ? "Refresh results" : "Show results"}
        </button>
        {report && totals && (
          <>
            {report.first ? (
              <>
                <strong>
                  {report.first} – {report.last} · {totals.applied} applied
                </strong>
                <p>
                  {totals.progressed ?? 0} progressed · {totals.rejected ?? 0}{" "}
                  rejected without recorded progress · {totals.pending ?? 0}{" "}
                  pending · {totals.withdrawn ?? 0} withdrawn
                </p>
                <small>
                  Progress means a recorded screen, interview, offer or
                  acceptance. Comparisons exclude pending and withdrawn
                  applications.
                </small>
                {coverage && (
                  <div className="info">
                    <strong>Qualification at intake</strong>
                    <p>
                      Average coverage was {coverage.progressed.mean}/100 for{" "}
                      {coverage.progressed.count} applications that progressed
                      and {coverage.rejected.mean}/100 for{" "}
                      {coverage.rejected.count} rejected before a recorded
                      screen.
                    </p>
                    <small>
                      {coverage.progressed.mean > coverage.rejected.mean
                        ? "Try sorting by Qualification to review jobs with stronger evidence first."
                        : "Consider reviewing adjacent roles alongside close matches."}{" "}
                      These averages describe only applications with recorded
                      scores and outcomes.
                    </small>
                  </div>
                )}
                {top && runnerUp ? (
                  <>
                    <ul>
                      {report.cohorts.map(({ mode, progressed, known }) => (
                        <li key={mode}>
                          <span className="capitalize">{mode}</span> ·{" "}
                          {progressed} of {known} progressed
                        </li>
                      ))}
                    </ul>
                    {top.progressed / top.known >
                      runnerUp.progressed / runnerUp.known && (
                      <p>
                        Consider prioritizing {top.mode} jobs. Your recorded
                        applications progressed most often in this group. Other
                        differences between jobs could explain the pattern.
                      </p>
                    )}
                  </>
                ) : (
                  <small>
                    Comparisons need at least {report.minimum} known results in
                    each of two work arrangements.
                  </small>
                )}
              </>
            ) : (
              <p>
                No application dates recorded. Open a job and add a date in
                Application history.
              </p>
            )}
            {report.recurring.map(({ reason, count }) => (
              <p key={reason}>
                {dismissalReasons[reason]} · {count} dismissals. Review your{" "}
                {adjustments[reason]}.
              </p>
            ))}
            {!report.recurring.length && (
              <small>
                Suggestions appear after three dismissals for the same
                preference.
              </small>
            )}
            <button
              className="secondary"
              onClick={() => navigate("/experience/preferences")}
            >
              Review job preferences
            </button>
          </>
        )}
      </div>
    </details>
  );
}
