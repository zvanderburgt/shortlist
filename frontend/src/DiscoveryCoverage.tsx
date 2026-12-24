import { ErrorNotice } from "./ErrorNotice";
import { useEffect, useState } from "react";
import { api } from "./api";

const names = {
  catalog: "Employer catalog",
  followed: "Followed boards outside the catalog",
  feed: "Remote feeds",
  search: "Google Jobs",
  other: "Other boards",
};
type Counts = {
  groups: number;
  unassessed: number;
  eligible: number;
  outside: number;
  copies: number;
  modes: Record<string, number>;
  locations: [string, number][];
  outcomes: Record<string, number>;
};
type Coverage = {
  days: number;
  pasted: number;
  sources: Record<string, Counts>;
  runs: { complete: number; empty: number | null; searches: number | null };
};

function breakdown(entries: [string, number][]) {
  return entries.map(([key, n]) => `${key} ${n}`).join(" · ");
}

function Results({ data }: { data: Coverage }) {
  const { sources, runs } = data;
  const { eligible, outside, groups, unassessed, copies } = sources.all;
  const google = sources.search?.eligible;
  return (
    <div className="stack">
      <p>
        Last {data.days} days · Local records only. Counts use the latest saved
        scores for groups first seen in this period, including expired jobs.
      </p>
      {!groups ? (
        <p>No retained groups first seen in this period.</p>
      ) : (
        <p>
          {groups > unassessed ? (
            <strong>
              {eligible} eligible groups · {outside} without a catalog copy
            </strong>
          ) : (
            "No assessed groups yet."
          )}
          {unassessed > 0 && ` ${unassessed} unassessed.`}
          {copies > 0 &&
            ` ${copies - eligible} of ${copies} postings in eligible groups were duplicates (${Math.round((100 * (copies - eligible)) / copies)}%).`}
        </p>
      )}
      {Object.entries(names).map(([origin, label]) => {
        const row = sources[origin];
        if (!row) return null;
        return (
          <div key={origin}>
            <strong>{label}</strong>
            <p>
              {row.groups === row.unassessed
                ? "Not yet assessed"
                : `${row.eligible} eligible`}
              {origin !== "catalog" &&
                row.eligible > 0 &&
                ` · ${row.outside} outside catalog · ${row.eligible - row.outside} also in catalog`}
              {row.unassessed > 0 && ` · ${row.unassessed} unassessed`}
            </p>
            {row.eligible > 0 && (
              <small>
                Work mode: {breakdown(Object.entries(row.modes))}
                <br />
                Top locations: {breakdown(row.locations)}
                <br />
                Outcomes:{" "}
                {breakdown(Object.entries(row.outcomes)) || "none linked"}
              </small>
            )}
          </div>
        );
      })}
      {groups > 0 && (
        <small>
          Groups can appear under multiple sources. Catalog overlap uses current
          board URLs, not employer names or historical settings. Jobs can count
          as outside even if the catalog was off. Each group uses one eligible
          copy’s mode and location. Outcomes require a matching posting link.
        </small>
      )}
      <div>
        <strong>Search activity</strong>
        <p>
          {runs.empty === null
            ? "No fully assessed search reports in this period."
            : `${runs.empty} of ${runs.complete} fully assessed runs had no eligible groups.`}{" "}
          These counts exclude dismissed and handled jobs. Scheduled runs may
          cover just one board. Compare runs with the same sources and job
          preferences.
        </p>
        <p>
          {runs.searches === null ? (
            "No successful Google Jobs requests recorded."
          ) : (
            <>
              {runs.searches} successful Google Jobs searches recorded in
              finished runs.
              {google > 0 &&
                ` About ${(runs.searches / google).toFixed(2)} per new eligible Google Jobs group.`}{" "}
              This estimate excludes failures and finder lookups. It isn’t a
              billing total.
            </>
          )}
        </p>
        <p>
          Manual jobs saved without a URL: {data.pasted}. Pasted jobs with links
          can’t be reliably distinguished from discovered jobs.
        </p>
        <p>
          Only investigate another provider after three comparable, complete
          runs return no eligible jobs and you independently confirm missed
          jobs. A paste alone doesn’t prove a miss.
        </p>
      </div>
    </div>
  );
}

function Report() {
  const [data, show] = useState<Coverage>();
  const [error, report] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    api<Coverage>("/sources/coverage", undefined, "GET", controller.signal)
      .then((result) => {
        if (!controller.signal.aborted) show(result);
      })
      .catch((e) => {
        if (!controller.signal.aborted) report(e.message);
      });
    return () => controller.abort();
  }, []);
  if (error) return <ErrorNotice message={error} />;
  return data ? (
    <Results data={data} />
  ) : (
    <p role="status">Loading coverage…</p>
  );
}

export function DiscoveryCoverage() {
  const [open, toggle] = useState(false);
  return (
    <details className="inset" onToggle={(e) => toggle(e.currentTarget.open)}>
      <summary>Discovery coverage</summary>
      {open && <Report />}
    </details>
  );
}
