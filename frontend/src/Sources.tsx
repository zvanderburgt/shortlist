import { DigestSettings } from "./Digest";
import { Discovery, Schedule } from "./Discovery";
import { useEffect, useState } from "react";
import { Trail } from "./Trail";
import { Building2, Plus } from "lucide-react";
import { api, Run } from "./api";

type Board = { name: string; url: string };
type Preferences = {
  version: number;
  disabled: string[];
  followed: Board[];
  followed_only: boolean;
  schedule: Schedule;
  overrides?: Record<string, Schedule>;
};
type SourcesData = {
  preferences: Preferences;
  catalog: Board[];
  hosts: Record<string, string>;
};

function parseBulkBoards(text: string): Board[] {
  const boards: Board[] = [];
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) continue;
    const match = line.match(/https:\/\/\S+/i);
    if (!match) continue;
    const url = match[0].replace(/[),.;]+$/, "");
    let name = line
      .slice(0, match.index)
      .replace(/[\s,:\-|]+$/, "")
      .trim();
    if (!name) {
      try {
        const parsed = new URL(url);
        const parts = parsed.pathname.split("/").filter(Boolean);
        const slug =
          parts[parsed.hostname === "jobs.dayforcehcm.com" ? 1 : 0] ?? "";
        name = slug
          .replace(/[-_]+/g, " ")
          .replace(/\b\w/g, (c) => c.toUpperCase());
      } catch {
        name = "";
      }
    }
    if (name && url) boards.push({ name: name.slice(0, 120), url });
  }
  return boards;
}

const sections = {
  boards: "Boards & feeds",
  schedules: "Search & schedules",
  digest: "Digest & email",
};
export function Sources({
  run,
  active = true,
  panelId,
  navigate,
}: {
  run: Run;
  active?: boolean;
  panelId?: string;
  navigate?: (path: string) => void;
}) {
  const [localPanel, setPanel] = useState("boards");
  const panel = navigate
    ? panelId && Object.hasOwn(sections, panelId)
      ? panelId
      : "boards"
    : localPanel;
  const [openedDigest, keepDigest] = useState(panel === "digest");
  useEffect(() => {
    if (panel === "digest") keepDigest(true);
  }, [panel]);
  const [data, set] = useState<SourcesData>();
  const [query, search] = useState("");
  const [providerFilter, setProviderFilter] = useState("");
  const [bulk, setBulk] = useState("");
  const [bulkNote, setBulkNote] = useState("");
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
      <div className="warning spread">
        <p role="status">Couldn’t load sources.</p>
        <button className="secondary" onClick={() => refresh(retry + 1)}>
          Retry loading sources
        </button>
      </div>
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
  const providers = Array.from(new Set(Object.values(hosts)));
  const available = catalog.filter(
    (b) => !p.followed.some((f) => f.url === b.url),
  );
  const feeds = ["We Work Remotely", "Remotive", "Himalayas"];
  const targets = [
    ...[...providers, ...feeds].map((source) => ({
      key: source,
      label: source,
      source,
      excluded:
        p.disabled.includes(source) ||
        (p.followed_only && feeds.includes(source)),
    })),
    ...[...p.followed, ...available].map((b) => {
      const source = hosts[new URL(b.url).hostname];
      return {
        key: b.url,
        label: b.name + " · " + source,
        source,
        excluded:
          p.disabled.includes(source) ||
          (p.followed_only && !p.followed.some((f) => f.url === b.url)),
      };
    }),
  ];
  const filtered = available.filter((b) => {
    const provider = hosts[new URL(b.url).hostname];
    if (providerFilter && provider !== providerFilter) return false;
    return b.name.toLowerCase().includes(query.trim().toLowerCase());
  });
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
      <div className="section-switch" role="group" aria-label="Source settings">
        {Object.entries(sections).map(([id, name]) => (
          <button
            key={name}
            aria-pressed={panel === id}
            onClick={() =>
              navigate ? navigate("/sources/" + id) : setPanel(id)
            }
          >
            {name}
          </button>
        ))}
        {navigate && (
          <button onClick={() => navigate("/profile/preferences")}>
            Job preferences
          </button>
        )}
      </div>
      <div hidden={panel !== "schedules"}>
        <Discovery
          activePanel={active && panel === "schedules"}
          schedule={p.schedule}
          version={p.version}
          targets={targets}
          overrides={p.overrides ?? {}}
          saveOverrides={(overrides) => save({ overrides })}
          save={(schedule) => save({ schedule })}
          run={run}
        />
      </div>
      <div hidden={panel !== "digest"}>
        {openedDigest && <DigestSettings run={run} expanded />}
      </div>
      <div className="stack" hidden={panel !== "boards"}>
        <div className="info">
          {p.followed_only
            ? "Following only"
            : "Catalog and followed companies"}{" "}
          ·{" "}
          {
            targets
              .slice(providers.length + feeds.length)
              .filter((t) => !t.excluded).length
          }{" "}
          active boards ·{" "}
          {
            targets
              .slice(providers.length, providers.length + feeds.length)
              .filter((t) => !t.excluded).length
          }{" "}
          remote feeds
        </div>
        <section className="card stack">
          <div className="scenic-header">
            <Trail scene="lookout" />
            <h2>Job sources</h2>
            <p>
              Employer boards and remote feeds need no API key. Changes save
              automatically.
            </p>
          </div>
          <div className="columns">
            {[providers, feeds].map((options, i) => (
              <div key={i} className="stack">
                <h3>{i === 0 ? "Employer platforms" : "Remote feeds"}</h3>
                {options.map((source) => (
                  <label key={source} className="check">
                    <input
                      type="checkbox"
                      checked={!p.disabled.includes(source)}
                      onChange={() => toggle(source)}
                    />
                    {source}
                  </label>
                ))}
              </div>
            ))}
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
              Paste a Greenhouse, Lever, Ashby, Workable or Dayforce board or
              listing link. Shortlist uses the board address to query the
              provider’s public API during discovery.
            </p>
            <div className="end">
              <button>
                <Plus size={16} />
                Follow company
              </button>
            </div>
          </form>
          <details className="inset stack">
            <summary>Bulk import boards</summary>
            <form
              className="stack"
              onSubmit={(e) => {
                e.preventDefault();
                const parsed = parseBulkBoards(bulk);
                const existing = new Set(p.followed.map((b) => b.url));
                const added: Board[] = [];
                for (const item of parsed) {
                  if (!existing.has(item.url)) {
                    existing.add(item.url);
                    added.push(item);
                  }
                }
                if (!added.length) {
                  setBulkNote(
                    "No new HTTPS board URLs found. Paste one URL per line.",
                  );
                  return;
                }
                setBulkNote("");
                run("Importing companies", async () => {
                  const result = await api<SourcesData>(
                    "/sources",
                    { ...p, followed: [...p.followed, ...added] },
                    "PUT",
                  );
                  set(result);
                  setBulk("");
                });
              }}
            >
              <label>
                Board links (one per line)
                <textarea
                  rows={4}
                  value={bulk}
                  onChange={(e) => setBulk(e.target.value)}
                  placeholder={
                    "Acme, https://job-boards.greenhouse.io/acme\nhttps://jobs.ashbyhq.com/example"
                  }
                />
              </label>
              <p>
                Enter <code>Company, https://...</code> or just a board URL (the
                company name is inferred from the board slug).
              </p>
              {bulkNote && <p role="alert">{bulkNote}</p>}
              <div className="end">
                <button type="submit">Import boards</button>
              </div>
            </form>
          </details>
          <h3>
            Employer catalog ({filtered.length} of {available.length})
          </h3>
          {!p.followed_only && (
            <p>
              All catalog companies with an enabled source are already searched
              automatically. Follow companies to keep them if you switch to
              “Search only companies I follow”.
            </p>
          )}
          <div className="columns">
            <label>
              Find a company
              <input
                type="search"
                value={query}
                onChange={(e) => search(e.target.value)}
              />
            </label>
            <label>
              Provider
              <select
                value={providerFilter}
                onChange={(e) => setProviderFilter(e.target.value)}
              >
                <option value="">All providers</option>
                {providers.map((prov) => (
                  <option key={prov} value={prov}>
                    {prov}
                  </option>
                ))}
              </select>
            </label>
          </div>
          {filtered.map((b) => board(b, false))}
          {!filtered.length && <p>No other companies match.</p>}
        </section>
      </div>
    </div>
  );
}
