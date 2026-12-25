import { ErrorNotice } from "./ErrorNotice";
import { SettingToggle } from "./SettingToggle";
import { ScopeSummary, type RunScope } from "./ScopeSummary";
import { DigestSettings } from "./Digest";
import { Discovery, Schedule } from "./Discovery";
import { useEffect, useRef, useState } from "react";
import { Trail } from "./Trail";
import { ArrowRight, Building2, Plus, Search } from "lucide-react";
import { api, Run } from "./api";

type Board = { name: string; url: string };
type SavedSearch = { query: string; country: string };
type Preferences = {
  version: number;
  disabled: string[];
  followed: Board[];
  searches?: SavedSearch[];
  followed_only: boolean;
  schedule: Schedule;
  overrides?: Record<string, Schedule>;
};
type SourcesData = {
  preferences: Preferences;
  catalog: Board[];
  hosts: Record<string, string>;
  search_key?: boolean;
  scope?: RunScope;
  target_profile?: {
    target_roles: string[];
    target_locations: string[];
    hometown: string | null;
    work_modes: string[];
    canada_remote_ok: boolean;
    commute_radius: number | null;
    commute_unit: "km" | "minutes";
  };
};
type BoardCandidate = {
  name: string;
  url: string;
  provider: string;
  evidence: "catalog" | "direct" | "website" | "search" | "slug";
  count: number | null;
  sample_titles: string[];
  already_followed: boolean;
  source_disabled: boolean;
  note: string;
};
type FindResult = {
  candidates: BoardCandidate[];
  reason: string;
};

export function sourceOf(url: string, hosts: Record<string, string>): string {
  try {
    const host = new URL(url).hostname.toLowerCase();
    if (hosts[host]) return hosts[host];
    if (host === "jsearch.p.rapidapi.com") return "Google Jobs";
    for (const [key, provider] of Object.entries(hosts)) {
      if (key.startsWith(".") && host.endsWith(key)) return provider;
    }
  } catch {
    return "";
  }
  return "";
}

function searchTargetUrl(item: SavedSearch): string {
  const params = new URLSearchParams({
    query: item.query,
    country: item.country.toLowerCase(),
    date_posted: "week",
    num_pages: "1",
  });
  // Match Python urlencode for scope and per-search schedule keys.
  const encoded = params
    .toString()
    .replaceAll("*", "%2A")
    .replaceAll("%7E", "~");
  return `https://jsearch.p.rapidapi.com/search?${encoded}`;
}

function searchSchedule(schedule: Schedule) {
  if (!schedule.enabled) return "Manual only · 0 scheduled requests/month";
  const weekdays = schedule.recurrence === "weekdays";
  return `${weekdays ? "Weekdays" : "Daily"} at ${schedule.at} ${schedule.timezone} · ≈ ${weekdays ? 22 : 30} requests/month`;
}

const evidenceLabels: Record<BoardCandidate["evidence"], string> = {
  catalog: "In catalog",
  direct: "Direct board URL",
  website: "Found on company site",
  search: "Found via Google Jobs",
  slug: "Name guess — verify titles",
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
        const host = parsed.hostname.toLowerCase();
        const parts = parsed.pathname.split("/").filter(Boolean);
        const slug =
          host.endsWith(".myworkdayjobs.com") ||
          host.endsWith(".recruitee.com") ||
          host.endsWith(".pinpointhq.com")
            ? host.split(".")[0]
            : (parts[host === "jobs.dayforcehcm.com" ? 1 : 0] ?? "");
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
  models,
  panelId,
  navigate,
}: {
  run: Run;
  active?: boolean;
  models?: React.ReactNode;
  panelId?: string;
  navigate?: (path: string) => void;
}) {
  const [localPanel, setPanel] = useState("boards");
  const panel = navigate
    ? panelId &&
      (Object.hasOwn(sections, panelId) || (models && panelId === "models"))
      ? panelId
      : "boards"
    : localPanel;
  const [openedDigest, keepDigest] = useState(panel === "digest");
  useEffect(() => {
    if (panel === "digest") keepDigest(true);
  }, [panel]);
  const showSources = panel === "boards" || panel === "schedules";
  const [openedSources, keepSources] = useState(showSources);
  useEffect(() => {
    if (showSources) keepSources(true);
  }, [showSources]);
  return (
    <div className="stack settings-page">
      <div
        className="section-switch settings-navigation"
        role="group"
        aria-label="Settings"
      >
        {Object.entries(sections).map(([id, name]) => (
          <button
            key={name}
            aria-pressed={panel === id}
            onClick={() =>
              navigate ? navigate("/settings/" + id) : setPanel(id)
            }
          >
            {name}
          </button>
        ))}
        {models && navigate && (
          <button
            aria-pressed={panel === "models"}
            onClick={() => navigate("/settings/models")}
          >
            Models &amp; system
          </button>
        )}
        {navigate && panel !== "boards" && (
          <a
            href="/experience/preferences"
            onClick={(event) => {
              if (
                event.button ||
                event.metaKey ||
                event.ctrlKey ||
                event.shiftKey ||
                event.altKey
              )
                return;
              event.preventDefault();
              navigate("/experience/preferences");
            }}
          >
            Job preferences <ArrowRight size={15} aria-hidden />
          </a>
        )}
      </div>

      {panel === "models" && models}
      {openedDigest && (
        <div hidden={panel !== "digest"}>
          <DigestSettings run={run} expanded />
        </div>
      )}
      {(openedSources || showSources) && (
        <div hidden={!showSources}>
          <SourceSettings
            run={run}
            active={active}
            panel={panel}
            navigate={navigate}
          />
        </div>
      )}
    </div>
  );
}

function prepareSuggestion(
  form: HTMLFormElement | null,
  draft: Record<string, string>,
) {
  if (!form) return false;
  const fields = Object.entries(draft).map(([key, value]) => ({
    input: form.elements.namedItem(key) as HTMLInputElement,
    value,
  }));
  if (
    fields.some(
      ({ input, value }) =>
        input.value !== input.defaultValue && input.value !== value,
    ) &&
    !window.confirm("Replace the current form entries with this suggestion?")
  )
    return false;
  form.reset();
  for (const { input, value } of fields) input.value = value;
  fields[0].input.focus();
  return true;
}

type Employer = {
  name: string;
  title: string;
  source: string;
  count: number;
  url: string | null;
};
type SuggestedSources = {
  employers: Employer[];
  boards: Board[];
  searches: { query: string; reason: string }[];
};

function Suggestions({
  version,
  find,
  prepare,
  follow,
  finding,
}: {
  version: number;
  find: (company: Employer) => void;
  prepare: (query: string) => void;
  follow: (board: Board) => void;
  finding: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<SuggestedSources>();
  const [failed, setFailed] = useState("");
  const [attempt, retry] = useState(0);
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setData(undefined);
    setFailed("");
    api<SuggestedSources>(
      "/sources/suggestions",
      undefined,
      "GET",
      controller.signal,
    )
      .then((result) => {
        if (!controller.signal.aborted) setData(result);
      })
      .catch((error) => {
        if (!controller.signal.aborted)
          setFailed(
            error instanceof Error
              ? error.message
              : "Check your connection and retry.",
          );
      });
    return () => controller.abort();
  }, [open, version, attempt]);
  return (
    <details className="card" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>Suggested employers and searches</summary>
      <div className="stack">
        <p>
          Suggestions use your preferences and up to 500 stored listings.
          Reviewing a suggestion only fills in a form. It doesn’t contact an
          employer or use your JSearch quota.
        </p>
        {failed ? (
          <ErrorNotice summary="Couldn’t load suggestions." message={failed}>
            <button className="secondary" onClick={() => retry(attempt + 1)}>
              Retry
            </button>
          </ErrorNotice>
        ) : !data ? (
          <p role="status">Checking stored jobs…</p>
        ) : (
          <>
            <div className="setting-group">
              <h3>From your discoveries</h3>
              {!data.employers.length && (
                <p>No new employers from your active sources yet.</p>
              )}
              {data.employers.map((item) => (
                <div key={item.name} className="spread source-board">
                  <div>
                    <strong>{item.name}</strong>
                    <p>
                      {item.title} · {item.source}
                      {item.count > 1 && ` · ${item.count} jobs`}
                    </p>
                    {item.url && <small>{item.url}</small>}
                  </div>
                  <button
                    className="secondary"
                    disabled={finding}
                    aria-label={`Review board for ${item.name}`}
                    onClick={() => find(item)}
                  >
                    Review in finder
                  </button>
                </div>
              ))}
            </div>
            {!!data.searches.length && (
              <div className="setting-group">
                <h3>Google Jobs drafts</h3>
                <p>
                  Edit the role, location and work mode in the query before
                  saving.
                </p>
                {data.searches.map(({ query, reason }) => (
                  <div key={query} className="spread source-board">
                    <div>
                      <strong>{query}</strong>
                      <p>{reason} · Canada</p>
                    </div>
                    <button
                      className="secondary"
                      aria-label={`Review search for ${query}`}
                      onClick={() => prepare(query)}
                    >
                      Review search
                    </button>
                  </div>
                ))}
              </div>
            )}
            {!!data.boards.length && (
              <details className="inset">
                <summary>
                  Additional employer boards ({data.boards.length})
                </summary>
                <p>
                  These public Greenhouse boards are available outside the
                  automatic catalog.
                </p>
                {data.boards.map((b) => (
                  <div key={b.url} className="spread source-board">
                    <a href={b.url} target="_blank" rel="noreferrer">
                      {b.name}
                    </a>
                    <button
                      className="secondary"
                      aria-label={`Follow ${b.name}`}
                      onClick={() => follow(b)}
                    >
                      Follow
                    </button>
                  </div>
                ))}
              </details>
            )}
          </>
        )}
      </div>
    </details>
  );
}

function SourceSettings({
  run,
  active,
  panel,
  navigate,
}: {
  run: Run;
  active: boolean;
  panel: string;
  navigate?: (path: string) => void;
}) {
  const [data, set] = useState<SourcesData>();
  const [query, search] = useState("");
  const [providerFilter, setProviderFilter] = useState("");
  const [bulk, setBulk] = useState("");
  const [bulkNote, setBulkNote] = useState("");
  const finder = useRef<HTMLFormElement>(null);
  const searchesForm = useRef<HTMLFormElement>(null);
  const [finding, setFinding] = useState(false);
  const [findError, setFindError] = useState("");
  const [findCompany, setFindCompany] = useState("");
  const [findResult, setFindResult] = useState<FindResult>();
  const [lookups, setLookups] = useState({ total: 0, misses: 0 });
  const [workdayQueries, setWorkdayQueries] = useState<Record<string, string>>(
    {},
  );
  const [failed, fail] = useState("");
  const [retry, refresh] = useState(0);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    fail("");
    api<SourcesData>("/sources", undefined, "GET", controller.signal)
      .then(set)
      .catch((error) => {
        if (!controller.signal.aborted)
          fail(
            error instanceof Error
              ? error.message
              : "Check your connection and retry.",
          );
      });
    return () => controller.abort();
  }, [active, retry]);
  if (failed)
    return (
      <ErrorNotice summary="Couldn’t load sources." message={failed}>
        <button className="secondary" onClick={() => refresh(retry + 1)}>
          Retry loading sources
        </button>
      </ErrorNotice>
    );
  if (!data) return <p role="status">Loading sources…</p>;
  const {
    catalog,
    hosts,
    preferences: p,
    scope,
    target_profile: profile,
  } = data;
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
  const feeds = [
    {
      source: "We Work Remotely",
      url: "https://weworkremotely.com/remote-jobs.rss",
    },
    { source: "Remotive", url: "https://remotive.com/remote-jobs/feed" },
    { source: "Himalayas", url: "https://himalayas.app/jobs/rss" },
  ];
  const scoped = new Map(
    scope?.targets.map((target) => [target.url, target.reason]),
  );
  const searches = p.searches ?? [];
  const hasSearchKey = data.search_key ?? false;
  const googleEnabled = !p.disabled.includes("Google Jobs");
  const searchActive = googleEnabled && hasSearchKey;
  const googleSchedule = p.overrides?.["Google Jobs"] ?? p.schedule;
  const needsConsent = googleEnabled && !hasSearchKey && searches.length > 0;
  function reviewSearch(query: string) {
    prepareSuggestion(searchesForm.current, {
      search_query: query,
      search_country: "ca",
    });
  }
  const boardTargets = [...p.followed, ...available].map((b) => {
    const source = sourceOf(b.url, hosts);
    return {
      key: b.url,
      label: b.name + " · " + source,
      source,
      excluded: scope
        ? scoped.get(b.url) !== null
        : p.disabled.includes(source) ||
          (p.followed_only && !p.followed.some((f) => f.url === b.url)),
    };
  });
  const searchTargets = searches.map((item) => ({
    key: searchTargetUrl(item),
    label: `${item.query} (${item.country.toUpperCase()}) · Google Jobs`,
    source: "Google Jobs",
    excluded: scope
      ? scoped.get(searchTargetUrl(item)) !== null
      : !searchActive,
  }));
  const feedTargets = feeds.map(({ source, url }) => ({
    key: source,
    label: source,
    source,
    excluded: scope
      ? scoped.get(url) !== null
      : p.disabled.includes(source) || p.followed_only,
  }));
  const targets = [
    ...[...providers, "Google Jobs"].map((source) => ({
      key: source,
      label: source,
      source,
      excluded: ![...boardTargets, ...searchTargets].some(
        (t) => t.source === source && !t.excluded && !p.overrides?.[t.key],
      ),
    })),
    ...feedTargets,
    ...boardTargets,
    ...searchTargets,
  ];
  const filtered = available.filter((b) => {
    const provider = sourceOf(b.url, hosts);
    if (providerFilter && provider !== providerFilter) return false;
    return b.name.toLowerCase().includes(query.trim().toLowerCase());
  });
  function board(b: Board, following: boolean) {
    const provider = sourceOf(b.url, hosts);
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
  const googleJobs = (
    <section className="card stack">
      <div className="setting-group">
        <h2>Google Jobs · optional</h2>
        <p>
          Use your own RapidAPI JSearch key for up to 5 saved searches. Each
          search uses 1 request per run for 1 page from the past week. Run now
          uses extra requests. Your plan limits and charges apply.
        </p>
        <details>
          <summary>Search terms and listing rules</summary>
          <p>
            Using your key means you accept the terms of{" "}
            <a
              href="https://rapidapi.com/letscrape-6bRBa3QguO5/api/jsearch"
              target="_blank"
              rel="noreferrer"
            >
              RapidAPI JSearch
            </a>
            . Listings remain active for 14 days after their last sighting.
            Snippets under 400 characters count as incomplete and aren’t scored.
          </p>
        </details>
      </div>
      <h3>Saved searches ({searches.length} of 5)</h3>
      {!searchActive && (
        <p className="info">
          Paused ·{" "}
          {googleEnabled
            ? "Add a JSearch key to run saved searches."
            : "Google Jobs is disabled."}{" "}
          No requests while paused.
        </p>
      )}
      {searches.map((item) => {
        const key = searchTargetUrl(item);
        return (
          <div key={key} className="spread source-board">
            <div>
              <strong>
                {item.query} · {item.country.toUpperCase()}
              </strong>
              <p>
                {!searchActive && "If activated: "}
                {searchSchedule(p.overrides?.[key] ?? googleSchedule)}
              </p>
            </div>
            <button
              className="secondary"
              aria-label={`Remove search ${item.query}`}
              onClick={() =>
                save({
                  searches: searches.filter((s) => searchTargetUrl(s) !== key),
                })
              }
            >
              Remove
            </button>
          </div>
        );
      })}
      <SettingToggle
        title="Search Google Jobs"
        description="Include saved searches in Run now and on the schedules above when a key is saved. Change schedules in Search & schedules."
        checked={googleEnabled}
        onChange={() => toggle("Google Jobs")}
      />
      <div className="inset stack">
        <div className="spread">
          <strong>
            {hasSearchKey ? "JSearch key saved" : "No JSearch key saved"}
          </strong>
          {hasSearchKey && (
            <button
              className="secondary"
              onClick={() =>
                run("Removing search key", async () => {
                  await api("/sources/search-key", undefined, "DELETE");
                  set({ ...data, search_key: false, scope: undefined });
                  refresh((n) => n + 1);
                })
              }
            >
              Remove key
            </button>
          )}
        </div>
        <form
          className="columns"
          onSubmit={(e) => {
            e.preventDefault();
            const form = e.currentTarget;
            const key = String(new FormData(form).get("api_key") ?? "");
            for (const input of form.querySelectorAll<HTMLInputElement>(
              'input[type="password"]',
            ))
              input.value = "";
            if (!key.trim()) return;
            run("Saving search key", async () => {
              await api(
                "/sources/search-key",
                { api_key: key, version: p.version },
                "PUT",
              );
              set({ ...data, search_key: true, scope: undefined });
              refresh((n) => n + 1);
            });
          }}
        >
          <label>
            RapidAPI JSearch key
            <input
              type="password"
              name="api_key"
              required
              autoComplete="off"
              maxLength={512}
            />
          </label>
          {needsConsent && (
            <label className="check" key={p.version}>
              <input type="checkbox" required />
              Activate{" "}
              {searches.length === 1
                ? "1 saved search"
                : `all ${searches.length} saved searches`}{" "}
              with this key for Run now and the schedules above.
            </label>
          )}
          <div className="end">
            <button type="submit">
              {hasSearchKey
                ? "Replace key"
                : needsConsent
                  ? "Save key and activate searches"
                  : "Save key"}
            </button>
          </div>
        </form>
      </div>
      {searches.length < 5 && (
        <form
          ref={searchesForm}
          className="inset stack"
          onSubmit={(e) => {
            e.preventDefault();
            const form = e.currentTarget;
            const fields = new FormData(form);
            const queryVal = String(fields.get("search_query") ?? "").trim();
            const country = String(fields.get("search_country") ?? "ca")
              .trim()
              .toLowerCase();
            if (!queryVal) return;
            save(
              {
                searches: [...searches, { query: queryVal, country }],
              },
              form,
            );
          }}
        >
          <h3>New search</h3>
          <p>
            Include the role, work mode and location you want to send. Saving a
            search doesn’t change your job preferences.
          </p>
          <div className="columns">
            <label>
              Search query
              <input
                name="search_query"
                required
                maxLength={100}
                placeholder="e.g. full stack developer Ontario"
              />
            </label>
            <label>
              Country code
              <input
                name="search_country"
                defaultValue="ca"
                required
                pattern="[A-Za-z]{2}"
                maxLength={2}
              />
            </label>
          </div>
          <div>
            <strong>
              {searchActive ? "On activation" : "If activated"} ·{" "}
              {searchSchedule(googleSchedule)}
            </strong>
            <p>
              {searchActive
                ? "The query and country will be sent to JSearch on the next eligible run."
                : "Save paused without sending the query to JSearch."}
            </p>
          </div>
          <div className="end">
            <button type="submit">
              <Plus size={16} />
              {searchActive
                ? "Activate Google Jobs search"
                : "Save paused search"}
            </button>
          </div>
        </form>
      )}
    </section>
  );
  return (
    <div className="stack">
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
      <div className="stack" hidden={panel !== "boards"}>
        <section className="card stack">
          <div className="scenic-header">
            <Trail scene="lookout" />
            <h2>Job sources</h2>
            <p>
              Choose the boards and feeds to check. Add a search below to find
              jobs by role or city.
            </p>
          </div>
          <div className="source-preferences spread">
            <div className="setting-group">
              <p>
                <strong>Target roles</strong> ·{" "}
                {profile?.target_roles.join(", ") || "Not set"}
              </p>
              <p>
                <strong>Locations</strong> ·{" "}
                {profile?.target_locations.join(" · ") || "Not set"}
              </p>
              {profile?.hometown && (
                <p>
                  <strong>Home</strong> · {profile.hometown}
                  {profile.commute_radius != null &&
                    ` · Commute: ${profile.commute_radius} ${profile.commute_unit}`}
                </p>
              )}
              <p>
                <strong>Work modes</strong> ·{" "}
                {profile?.work_modes.join(" · ") || "No mode restriction"}
                {profile?.canada_remote_ok === false && " · Canada remote off"}
              </p>
            </div>
            {navigate && (
              <button
                className="secondary"
                onClick={() => navigate("/experience/preferences")}
              >
                Edit job preferences
              </button>
            )}
          </div>
          <ScopeSummary scope={data.scope} />
          <SettingToggle
            title="Exclude built-in catalog and remote feeds"
            checked={p.followed_only}
            onChange={() => save({ followed_only: !p.followed_only })}
            description="Keep followed boards on enabled platforms. Google Jobs searches are independent. Changes save automatically."
          />
        </section>
        {active && panel === "boards" && (
          <Suggestions
            version={p.version}
            finding={finding}
            follow={(b) => save({ followed: [...p.followed, b] })}
            find={(item) => {
              if (
                prepareSuggestion(finder.current, {
                  find_company: item.name,
                  find_website: item.url ?? "",
                })
              ) {
                setFindResult(undefined);
                setFindError("");
              }
            }}
            prepare={reviewSearch}
          />
        )}
        <section className="card stack">
          <div className="title">
            <Building2 size={20} />
            <h2>Employer watchlist · no key needed</h2>
          </div>
          <div className="setting-group">
            <div className="setting-heading">
              <h3>Find a company board</h3>
              <p>
                Start with employers near your preferred locations. Enter a
                company and, if you have it, its careers URL. Find board checks
                public sources. Verify the results, then follow the board to
                check it during discovery.
              </p>
            </div>
            <form
              ref={finder}
              className="inset stack"
              onSubmit={async (e) => {
                e.preventDefault();
                const fields = new FormData(e.currentTarget);
                const company = String(fields.get("find_company") ?? "").trim();
                const website = String(fields.get("find_website") ?? "").trim();
                const use_search = fields.get("find_use_search") === "on";
                if (!company) return;
                setFinding(true);
                setFindError("");
                setFindCompany(company);
                setFindResult(undefined);
                try {
                  const res = await api<FindResult>("/sources/find", {
                    company,
                    website,
                    use_search,
                  });
                  setFindResult(res);
                  setLookups(({ total, misses }) => ({
                    total: total + 1,
                    misses: misses + (res.candidates.length ? 0 : 1),
                  }));
                } catch (err) {
                  setFindError(
                    err instanceof Error
                      ? err.message
                      : "Could not search for boards.",
                  );
                } finally {
                  setFinding(false);
                }
              }}
            >
              <div className="columns">
                <label>
                  Company to find
                  <input name="find_company" required maxLength={120} />
                </label>
                <label>
                  Company website or careers URL (optional)
                  <input
                    name="find_website"
                    maxLength={2048}
                    placeholder="https://company.com/careers"
                  />
                </label>
              </div>
              {hasSearchKey && (
                <label className="check">
                  <input type="checkbox" name="find_use_search" />
                  Also check Google Jobs apply links (uses 1 JSearch request)
                </label>
              )}
              <div className="end">
                <button type="submit" disabled={finding}>
                  <Search size={16} />
                  {finding ? "Finding board…" : "Find board"}
                </button>
              </div>
            </form>
            {lookups.total > 0 && (
              <small>
                This session: {lookups.misses} of {lookups.total} lookups
                returned no boards. A missing board doesn’t mean there are no
                vacancies.
              </small>
            )}
            {findError && <ErrorNotice message={findError} />}
            {findResult && (
              <div className="stack">
                {findResult.candidates.map((c) => {
                  const alreadyFollowed =
                    c.already_followed ||
                    p.followed.some((f) => f.url === c.url);
                  const needsFilter =
                    c.provider === "Workday" && (c.count ?? 0) > 100;
                  const q = (workdayQueries[c.url] ?? "").trim();
                  const followUrl =
                    needsFilter && q
                      ? `${c.url.split("?")[0]}?${new URLSearchParams({ q }).toString()}`
                      : c.url;
                  return (
                    <div key={c.url} className="inset stack">
                      <div className="spread">
                        <div>
                          <strong>{c.name}</strong>
                          <p>
                            {c.provider} · {evidenceLabels[c.evidence]}
                            {c.count !== null ? ` · ${c.count} jobs` : ""}
                            {c.source_disabled ? " · Source disabled" : ""}
                          </p>
                          <p>
                            <code>{c.url}</code>
                          </p>
                        </div>
                        <button
                          className="secondary"
                          disabled={alreadyFollowed}
                          onClick={() =>
                            save({
                              followed: [
                                ...p.followed,
                                { name: c.name, url: followUrl },
                              ],
                            })
                          }
                        >
                          {alreadyFollowed ? "Following" : "Follow"}
                        </button>
                      </div>
                      {c.note && <p>{c.note}</p>}
                      {needsFilter && !alreadyFollowed && (
                        <label>
                          Workday keyword filter (?q=...)
                          <input
                            value={workdayQueries[c.url] ?? ""}
                            maxLength={100}
                            placeholder="e.g. software Toronto"
                            onChange={(e) =>
                              setWorkdayQueries({
                                ...workdayQueries,
                                [c.url]: e.target.value,
                              })
                            }
                          />
                        </label>
                      )}
                      {c.sample_titles.length > 0 && (
                        <ul>
                          {c.sample_titles.map((title, idx) => (
                            <li key={idx}>{title}</li>
                          ))}
                        </ul>
                      )}
                    </div>
                  );
                })}
                {findResult.candidates.length === 0 && (
                  <div className="inset stack">
                    <p>{findResult.reason}</p>
                    {searches.length < 5 && findCompany && (
                      <div className="end">
                        <button
                          className="secondary"
                          onClick={() => reviewSearch(findCompany)}
                        >
                          Review Google Jobs search for {findCompany}
                        </button>
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>

          <details className="inset">
            <summary>Add a board manually</summary>
            <form
              className="stack"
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
                Paste a Greenhouse, Lever, Ashby, Workable, Dayforce, Workday,
                Recruitee or Pinpoint board or listing link. Shortlist uses the
                board address to query the provider’s public API during
                discovery.
              </p>
              <div className="end">
                <button>
                  <Plus size={16} />
                  Follow company
                </button>
              </div>
            </form>
          </details>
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
              {bulkNote && <ErrorNotice message={bulkNote} />}
              <div className="end">
                <button type="submit">Import boards</button>
              </div>
            </form>
          </details>

          <div className="setting-group">
            <h3>Followed companies ({p.followed.length})</h3>
            {p.followed.map((b) => board(b, true))}
            {!p.followed.length && (
              <p>
                Follow employers from the catalog or add their public job board.
              </p>
            )}
          </div>
          <div className="inset spread">
            <div>
              <h3>Found a single job?</h3>
              <p>
                In Shortlist → Add job, paste the complete posting, enter the
                title and company, then choose Score job. No job board key
                needed.
              </p>
            </div>
            {navigate && (
              <button
                className="secondary"
                onClick={() => navigate("/shortlist/add")}
              >
                Paste a posting
              </button>
            )}
          </div>
        </section>
        <details className="card">
          <summary>
            Employer catalog ({filtered.length} of {available.length})
          </summary>
          <div className="setting-group">
            <p>
              {p.followed_only
                ? "Catalog excluded. Follow a company to include its board."
                : "Boards on enabled platforms are already included. Follow a company to keep it if you exclude the catalog."}
            </p>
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
          </div>
        </details>
        <section className="card setting-group">
          <h2>Remote feeds · no key needed</h2>
          <p>
            These feeds cover remote roles only. Job preferences can exclude
            them even when switched on.
          </p>
          {feeds.map(({ source, url }) => (
            <SettingToggle
              key={source}
              title={source}
              checked={!p.disabled.includes(source)}
              description={
                scoped.get(url) === "remote_off"
                  ? "Excluded by job preferences"
                  : p.followed_only
                    ? "Excluded with the catalog"
                    : undefined
              }
              onChange={() => toggle(source)}
            />
          ))}
        </section>
        {googleJobs}
        <section className="card spread">
          <div>
            <h2>Adzuna Canada · manual only</h2>
            <p>
              In Shortlist → Discovery, open Search Adzuna Canada. Enter your
              app ID and key for one search. Results aren’t scheduled. Paste the
              full description to score a job.
            </p>
          </div>
          {navigate && (
            <button
              className="secondary"
              onClick={() => navigate("/shortlist")}
            >
              Open Discovery
            </button>
          )}
        </section>
        <details className="card">
          <summary>Advanced · employer platforms</summary>
          <div className="setting-group">
            <p>
              Turning off a platform excludes all its boards, including
              companies you follow.
            </p>
            {providers.map((source) => (
              <SettingToggle
                key={source}
                title={source}
                checked={!p.disabled.includes(source)}
                onChange={() => toggle(source)}
              />
            ))}
          </div>
        </details>
      </div>
    </div>
  );
}
