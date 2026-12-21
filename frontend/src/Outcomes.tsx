import { useState } from "react";
import { ChevronDown } from "lucide-react";
import { api, dismissalReasons, milestones, type Job, type Run } from "./api";
import type { Navigate } from "./hooks/useNavigation";
import { useUnsaved } from "./hooks/useUnsaved";

const stages = Object.keys(milestones) as (keyof typeof milestones)[];

export function latestMilestone(job: Job) {
  const last = stages.filter((key) => job.outcomes?.[key]).at(-1);
  return last && milestones[last] + " · " + job.outcomes?.[last];
}

export function HistoryEditor({
  job,
  run,
  saved,
}: {
  job: Job;
  run: Run;
  saved: (job: Job) => void;
}) {
  // Keep the baseline paired with the uncontrolled inputs until a save succeeds.
  const [original, setOriginal] = useState(job.outcomes ?? {});
  const [dirty, change] = useState(false);
  const [confirmed, confirm] = useState(false);
  useUnsaved(dirty);
  return (
    <details>
      <summary>
        Application history{" "}
        {latestMilestone(job) && " · " + latestMilestone(job)}
        <ChevronDown size={16} />
      </summary>
      <form
        className="stack"
        onChange={() => {
          change(true);
          confirm(false);
        }}
        onSubmit={(event) => {
          event.preventDefault();
          const outcomes = Object.fromEntries(
            Array.from(new FormData(event.currentTarget)).filter(
              ([, value]) => value,
            ),
          );
          run("Saving application history", async () => {
            const timezone =
              Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
            const updated = await api<Job>(
              "/jobs/" + job.id + "/outcomes",
              { original, outcomes, timezone },
              "PUT",
            );
            setOriginal(updated.outcomes ?? {});
            saved(updated);
            change(false);
            confirm(true);
          });
        }}
      >
        <p>
          Enter only dates you know. Clear a date to remove it. Include the
          application date to count this job in your results.
        </p>
        <div className="columns">
          {stages.map((key) => (
            <label key={key}>
              {milestones[key]}
              <input
                type="date"
                name={key}
                defaultValue={original[key] ?? ""}
              />
            </label>
          ))}
        </div>
        <div className="spread">
          <small>
            Recording a milestone leaves the job in its current list.
          </small>
          <button disabled={!dirty}>Save history</button>
        </div>
        {confirmed && <p role="status">Application history saved.</p>}
      </form>
    </details>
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
