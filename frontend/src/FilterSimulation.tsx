import { ChevronDown } from "lucide-react";
import { useState } from "react";
import { api, readable } from "./api";
import type { Navigate } from "./hooks/useNavigation";

const changes = {
  titles: "Include other occupations and titles",
  work_mode: "Allow all work arrangements",
  location: "Ignore city and commute limits",
  salary: "Remove minimum and posted pay requirements",
  seniority: "Remove seniority bounds",
};
const states = { match: "Eligible", watch: "Needs review", reject: "Excluded" };
type State = keyof typeof states;
type Counts = Record<string, number>;
type Report = {
  total: number;
  truncated: boolean;
  before: Counts;
  after: Counts;
  excluded: Counts;
  held: Counts;
  transitions: Counts;
  examples: {
    title: string;
    company: string;
    reason: string;
    previous: State;
    current: State;
  }[];
};

const labels: Record<string, string> = {
  above_max_seniority: "above your seniority limit",
  below_min_seniority: "below your seniority minimum",
  below_min_salary: "below your minimum salary",
  canada_ineligible: "outside Canadian eligibility",
  location_conflict: "outside your preferred area",
  work_mode_conflict: "work arrangement excluded",
  role_conflict: "outside your target roles",
  confirm_remote_eligibility: "remote eligibility unclear",
  confirm_location: "location unclear",
  confirm_salary: "pay missing",
  title_not_included: "title outside your criteria",
  level_excluded: "seniority excluded by your criteria",
  thin_stack_signal: "one core skill matched",
  no_core_overlap: "no core skills matched",
  reject_to_match: "newly eligible",
  reject_to_watch: "moved from excluded to review",
  watch_to_match: "moved from review to eligible",
  match_to_watch: "moved from eligible to review",
  match_to_reject: "moved from eligible to excluded",
  watch_to_reject: "moved from review to excluded",
};

function reasonLabel(reason: string) {
  return labels[reason] ?? readable(reason);
}

function reasons(counts: Counts) {
  return Object.entries(counts)
    .sort((a, b) => b[1] - a[1])
    .map(([reason, count]) => count + " " + reasonLabel(reason))
    .join(" · ");
}

export function FilterSimulation({ navigate }: { navigate?: Navigate }) {
  const [report, setReport] = useState<Report>();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  return (
    <details>
      <summary>
        Why jobs are filtered <ChevronDown size={16} />
      </summary>
      <form
        className="stack"
        onChange={() => setReport(undefined)}
        onSubmit={async (event) => {
          event.preventDefault();
          const selected = new FormData(event.currentTarget).getAll("change");
          setBusy(true);
          setFailed(false);
          setReport(undefined);
          try {
            setReport(
              await api<Report>("/profile/simulate", { changes: selected }),
            );
          } catch {
            setFailed(true);
          } finally {
            setBusy(false);
          }
        }}
      >
        <p>
          Check your saved rules or try a wider search. This preview uses stored
          postings, including saved jobs, regardless of inbox filters. It makes
          no AI calls and saves no changes.
        </p>
        <div className="review-filters">
          {Object.entries(changes).map(([key, label]) => (
            <label className="check" key={key}>
              <input
                type="checkbox"
                name="change"
                value={key}
                disabled={busy}
              />
              {label}
            </label>
          ))}
        </div>
        <small>
          Country restrictions, blocked terms and explicit exclusion rules still
          apply. Fast reviews may uncover additional requirements.
        </small>
        <div className="row">
          <button type="submit" className="secondary" disabled={busy}>
            {busy ? "Checking…" : "Preview filter impact"}
          </button>
          {navigate && (
            <button
              type="button"
              className="ghost"
              onClick={() => navigate("/experience/preferences")}
            >
              Edit job preferences
            </button>
          )}
        </div>
        {failed && <p role="alert">Couldn’t preview filters. Try again.</p>}
        {report && (
          <div className="stack" role="status">
            <strong>
              {report.truncated ? "Partial sample · " : ""}
              {report.total} distinct{" "}
              {report.total === 1 ? "posting" : "postings"} checked
            </strong>
            {report.truncated && (
              <small>
                The preview stopped at 500 jobs or the time limit. Counts only
                cover this sample.
              </small>
            )}
            {report.total > 0 && (
              <>
                <div className="review-filters">
                  {Object.entries(states).map(([key, label]) => (
                    <div key={key}>
                      <strong>{label}</strong>
                      <p>
                        {report.before[key] ?? 0} → {report.after[key] ?? 0}
                      </p>
                    </div>
                  ))}
                </div>
                <small>
                  Saved rules → Preview. Each job counts once under its first
                  reason.
                </small>
                {report.before.reject > 0 && (
                  <p>Currently excluded · {reasons(report.excluded)}</p>
                )}
                {report.before.watch > 0 && (
                  <p>Currently need review · {reasons(report.held)}</p>
                )}
                {!report.examples.length ? (
                  <p>No jobs changed groups.</p>
                ) : (
                  <>
                    <strong>{reasons(report.transitions)}</strong>
                    <ul>
                      {report.examples.map((item, i) => (
                        <li key={i}>
                          {item.title} · {item.company} —{" "}
                          {reasonLabel(item.reason)} ({states[item.previous]} →{" "}
                          {states[item.current]})
                        </li>
                      ))}
                    </ul>
                  </>
                )}
              </>
            )}
          </div>
        )}
      </form>
    </details>
  );
}
