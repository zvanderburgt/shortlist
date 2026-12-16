import { DigestSettings } from "./Digest";
import { Discovery, Schedule } from "./Discovery";
import { useEffect, useState } from "react";
import { Building2, Rss, Plus } from "lucide-react";
import { api, Run } from "./api";

type Board = { name: string; url: string };
type Preferences = {
  version: number;
  disabled: string[];
  followed: Board[];
  followed_only: boolean;
  schedule: Schedule;
};
type SourcesData = {
  preferences: Preferences;
  catalog: Board[];
  hosts: Record<string, string>;
};

export function Sources({ run }: { run: Run }) {
  const [data, set] = useState<SourcesData>();
  const [query, search] = useState("");
  const [failed, fail] = useState(false);
  const [retry, refresh] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    fail(false);
    api<SourcesData>("/sources", undefined, "GET", controller.signal)
      .then(set)
      .catch(() => {
        if (!controller.signal.aborted) fail(true);
      });
    return () => controller.abort();
  }, [retry]);
  if (failed)
    return (
      <button onClick={() => refresh(retry + 1)}>Retry loading sources</button>
    );
  if (!data) return <p role="status">Loading sources…</p>;
  const { catalog, hosts, preferences: p } = data;
  function save(update: Partial<Preferences>, form?: HTMLFormElement) {
    run("Saving sources", async () => {
      const result = await api<SourcesData>(
        "/sources",
        { ...p, ...update },
        "PUT",
      );
      set(result);
      form?.reset();
    });
  }
  function toggle(source: string) {
    save({
      disabled: p.disabled.includes(source)
        ? p.disabled.filter((s) => s !== source)
        : [...p.disabled, source],
    });
  }
  const filtered = catalog.filter(
    (b) =>
      !p.followed.some((f) => f.url === b.url) &&
      b.name.toLowerCase().includes(query.trim().toLowerCase()),
  );
  function board(b: Board, following: boolean) {
    const provider = hosts[new URL(b.url).hostname];
    return (
      <div key={b.url} className="spread source-board">
        <div>
          <strong>{b.name}</strong>
          <p>
            {provider}
            {p.disabled.includes(provider) ? " · Source disabled" : ""}
          </p>
        </div>
        <button
          className="secondary"
          aria-label={(following ? "Unfollow " : "Follow ") + b.name}
          onClick={() =>
            save({
              followed: following
                ? p.followed.filter((f) => f.url !== b.url)
                : [...p.followed, b],
            })
          }
        >
          {following ? "Unfollow" : "Follow"}
        </button>
      </div>
    );
  }
  return (
    <div className="stack">
      <Discovery
        schedule={p.schedule}
        save={(schedule) => save({ schedule })}
        run={run}
      />
      <DigestSettings run={run} />
      <section className="card stack">
        <div className="title">
          <Rss size={20} />
          <h2>Job sources</h2>
        </div>
        <p>
          Employer boards and remote feeds need no API key. Changes save
          automatically.
        </p>
        <div className="columns">
          {[...Object.values(hosts), "We Work Remotely", "Remotive"].map(
            (source) => (
              <label key={source} className="check">
                <input
                  type="checkbox"
                  checked={!p.disabled.includes(source)}
                  onChange={() => toggle(source)}
                />
                {source}
              </label>
            ),
          )}
        </div>
        <label className="check">
          <input
            type="checkbox"
            checked={p.followed_only}
            onChange={() => save({ followed_only: !p.followed_only })}
          />
          Search only companies I follow
        </label>
        {p.followed_only && (
          <p>
            Remote feeds and other companies will be excluded. Follow at least
            one company with its source enabled.
          </p>
        )}
      </section>
      <section className="card stack">
        <div className="title">
          <Building2 size={20} />
          <h2>Followed companies ({p.followed.length})</h2>
        </div>
        {p.followed.map((b) => board(b, true))}
        {!p.followed.length && (
          <p>
            Follow employers from the catalog or add their public job board.
          </p>
        )}
        <form
          className="inset stack"
          onSubmit={(e) => {
            e.preventDefault();
            const form = e.currentTarget,
              fields = new FormData(form);
            save(
              {
                followed: [
                  ...p.followed,
                  {
                    name: String(fields.get("company")),
                    url: String(fields.get("board")),
                  },
                ],
              },
              form,
            );
          }}
        >
          <div className="columns">
            <label>
              Company name
              <input name="company" required maxLength={120} />
            </label>
            <label>
              Public job board URL
              <input
                type="url"
                required
                name="board"
                maxLength={2048}
                placeholder="https://jobs.lever.co/company"
              />
            </label>
          </div>
          <p>
            Paste a Greenhouse, Lever or Ashby board or listing link. Shortlist
            uses the board address to query the provider’s public API during
            discovery.
          </p>
          <div className="end">
            <button>
              <Plus size={16} />
              Follow company
            </button>
          </div>
        </form>
        <h3>Employer catalog</h3>
        <label>
          Find a company
          <input
            type="search"
            value={query}
            onChange={(e) => search(e.target.value)}
          />
        </label>
        {filtered.map((b) => board(b, false))}
        {!filtered.length && <p>No other companies match.</p>}
      </section>
    </div>
  );
}
