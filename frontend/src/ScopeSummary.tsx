export const originLabels = {
  catalog: "Catalog boards",
  followed: "Followed boards",
  feed: "Remote feeds",
  search: "Google Jobs searches",
};

const reasons = {
  disabled: "Source disabled in Boards & feeds",
  followed_only: "Excluded by “Exclude built-in catalog and remote feeds”",
  remote_off: "Remote work excluded in Job Preferences",
  needs_key: "Google Jobs needs a JSearch key",
};

export type RunScope = {
  targets: {
    url: string;
    name?: string;
    origin: keyof typeof originLabels;
    reason: keyof typeof reasons | null;
  }[];
};

export function ScopeSummary({ scope }: { scope?: RunScope }) {
  if (!scope) return null;
  const ready = scope.targets.filter((target) => target.reason === null);
  const excluded = scope.targets.length - ready.length;
  const boardsOnly =
    ready.length > 0 &&
    ready.every(({ origin }) => origin === "catalog" || origin === "followed");
  return (
    <div className="inset setting-group">
      <h3>Run now · {ready.length} ready</h3>
      <p>
        {Object.entries(originLabels)
          .map(
            ([origin, label]) =>
              `${label}: ${ready.filter((t) => t.origin === origin).length}`,
          )
          .join(" · ")}
      </p>
      {!ready.length ? (
        <p className="warning">
          No targets ready. In Boards & feeds, enable a source and follow a
          board or set up a Google Jobs search with a JSearch key.
        </p>
      ) : boardsOnly ? (
        <p>
          Employer boards only. Your preferences screen postings but don’t
          search the web for local jobs. In Boards & feeds, follow more local
          employers or save a Google Jobs search for your role and city.
        </p>
      ) : (
        <p>Change what Run now checks in Boards & feeds.</p>
      )}
      <small>
        Scheduled runs check only due targets. Pausing a schedule does not
        exclude a target from Run now.
      </small>
      {excluded > 0 && (
        <details>
          <summary>{excluded} excluded · Why?</summary>
          {Object.entries(reasons).map(([reason, label]) => {
            const items = scope.targets.filter((t) => t.reason === reason);
            return (
              items.length > 0 && (
                <div key={reason}>
                  <strong>
                    {label} ({items.length})
                  </strong>
                  <ul style={{ overflowWrap: "anywhere" }}>
                    {items.map((item) => (
                      <li key={item.url}>
                        {originLabels[item.origin]} · {item.name ?? item.url}
                      </li>
                    ))}
                  </ul>
                </div>
              )
            );
          })}
        </details>
      )}
      <details>
        <summary>Source limits</summary>
        <p>
          Boards cover individual employers. Narrow Workday boards over 100 jobs
          with a keyword. Remote feeds show a rolling selection, not every
          remote job.
        </p>
        <p>
          Google Jobs uses one JSearch request per ready search (up to five):
          one page of postings from the past week. Your plan’s charges apply.
          Snippets under 400 characters are incomplete and aren’t scored. Adzuna
          is a separate manual search.
        </p>
      </details>
    </div>
  );
}
