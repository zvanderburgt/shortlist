import { useEffect, useState } from "react";
import { ArrowRight } from "lucide-react";
import { api, type Job } from "./api";
import type { Navigate } from "./hooks/useNavigation";

export function localDate(offset = 0) {
  const value = new Date();
  value.setDate(value.getDate() + offset);
  const pad = (n: number) => String(n).padStart(2, "0");
  return [
    value.getFullYear(),
    pad(value.getMonth() + 1),
    pad(value.getDate()),
  ].join("-");
}

export function ActionAgenda({ navigate }: { navigate: Navigate }) {
  const [jobs, show] = useState<Job[]>([]);
  const [failed, fail] = useState(false);
  const [retry, refresh] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    fail(false);
    api<Job[]>("/jobs/agenda", undefined, "GET", controller.signal)
      .then((items) => {
        if (!controller.signal.aborted) show(items);
      })
      .catch(() => {
        if (!controller.signal.aborted) fail(true);
      });
    return () => controller.abort();
  }, [retry]);
  const [today, setToday] = useState(() => localDate());
  useEffect(() => {
    // A Digest left open overnight should be current when the user returns.
    const refresh = () => setToday(localDate());
    const timer = window.setInterval(refresh, 60000);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, []);
  const through = localDate(6);
  const groups: Record<string, Job[]> = {
    Overdue: [],
    Today: [],
    "This week": [],
  };
  const due = jobs
    .filter(
      (j) =>
        (j.application_state ?? "in_progress") === "in_progress" &&
        j.next_action &&
        j.next_action.due <= through,
    )
    .sort((a, b) => a.next_action!.due.localeCompare(b.next_action!.due));
  if (failed)
    return (
      <div className="warning spread" role="status">
        Couldn’t load upcoming actions.
        <button className="secondary" onClick={() => refresh((n) => n + 1)}>
          Retry reminders
        </button>
      </div>
    );
  if (!due.length) return null;
  for (const job of due) {
    const day = job.next_action!.due;
    groups[
      day < today ? "Overdue" : day === today ? "Today" : "This week"
    ].push(job);
  }
  return (
    <section className="card stack">
      <h2>Upcoming actions</h2>
      {Object.entries(groups).map(
        ([label, items]) =>
          items.length > 0 && (
            <div key={label}>
              <h3>{label}</h3>
              {items.map((job) => (
                <div className="spread" key={job.id}>
                  <div>
                    <strong>{job.next_action!.title}</strong> ·{" "}
                    {job.next_action!.due}
                    <p>
                      {job.title} · {job.company}
                    </p>
                  </div>
                  <button
                    className="secondary"
                    aria-label={"Open " + job.title + " at " + job.company}
                    onClick={() => navigate("/shortlist/" + job.id + "#action")}
                  >
                    Open job <ArrowRight size={16} />
                  </button>
                </div>
              ))}
            </div>
          ),
      )}
    </section>
  );
}
