import { DeliveryHistory, MorningDigest } from "./Digest";
import { Inbox } from "./Inbox";
import { Upgrade } from "./Upgrade";
import { Sources } from "./Sources";
import { ManageUsage } from "./ChatGPT";
import { useEffect, useState, useRef } from "react";
import {
  BookmarkCheck,
  UserRound,
  BriefcaseBusiness,
  Newspaper,
  Activity,
  Rss,
  LockKeyhole,
  RefreshCw,
  LogOut,
  LoaderCircle,
} from "lucide-react";
import {
  api,
  ApiError,
  cost,
  Data,
  date,
  readable,
  Run,
  unlock,
  Usage,
} from "./api";
import { useHealth } from "./hooks/useHealth";
import { ProfilePage } from "./Profile";
import { Connection, ConnectionInfo } from "./Connection";
import { Jobs, JobsView } from "./Jobs";
import { Tailor } from "./Tailor";

const pages = {
  Digest: Newspaper,
  Jobs: BriefcaseBusiness,
  "My Profile": UserRound,
  Sources: Rss,
  Ops: Activity,
};
type Page = keyof typeof pages | "Tailor";
function Brand() {
  return (
    <div className="brand">
      <span>
        <BookmarkCheck size={25} />
      </span>{" "}
      Shortlist
    </div>
  );
}
function LocalDiscovery({
  back,
  lock,
}: {
  back: () => void;
  lock?: () => void;
}) {
  const [minFit, setMinFit] = useState<number>();
  const [inbox, show] = useState<"all" | "watch" | null>("all");
  return (
    <main className="setup stack">
      <div className="spread">
        <Brand />
        <div className="row">
          <button className="secondary" onClick={back}>
            Back to model setup
          </button>
          {lock && (
            <button className="ghost" onClick={lock}>
              Lock
            </button>
          )}
        </div>
      </div>
      <h1>Discovery · Read only</h1>
      <p>
        Browse stored postings, skill gaps and daily reports. Connect your
        models to save decisions or score jobs.
      </p>
      <div className="row">
        <button
          aria-pressed={!!inbox}
          className={inbox ? "" : "secondary"}
          onClick={() => {
            setMinFit(undefined);
            show("all");
          }}
        >
          Postings
        </button>
        <button
          aria-pressed={!inbox}
          className={inbox ? "secondary" : ""}
          onClick={() => show(null)}
        >
          Reports
        </button>
      </div>
      {inbox ? (
        <Inbox
          initialMinFit={minFit}
          key={inbox}
          initialDecision={inbox === "watch" ? "watch" : ""}
        />
      ) : (
        <>
          <MorningDigest
            readOnly
            browse={(decision, minimum) => {
              setMinFit(minimum);
              show(decision ?? "all");
            }}
          />
          <DeliveryHistory />
        </>
      )}
    </main>
  );
}

export function App() {
  const { health, refresh } = useHealth();
  const [local, readLocal] = useState(false);
  const [setup, setSetup] = useState<ConnectionInfo>();
  const [data, setData] = useState<Data & { connection: ConnectionInfo }>();
  const [locked, setLocked] = useState(false),
    [auth, setAuth] = useState("");
  const [busy, setBusy] = useState("Opening workspace"),
    [error, setError] = useState("");
  const [jobsView, setJobsView] = useState<{
    section: JobsView;
    minFit?: number;
    revision: number;
  }>({ section: "discovered", revision: 0 });
  function browse(section: JobsView = "discovered", minFit?: number) {
    setJobsView((prev) => ({ section, minFit, revision: prev.revision + 1 }));
    navigate("Jobs");
  }
  const [view, setView] = useState<Page>("My Profile"),
    [job, setJob] = useState("");
  const heading = useRef<HTMLHeadingElement>(null);
  function navigate(i: Page) {
    setView(i);
    setError("");
    window.scrollTo(0, 0);
    requestAnimationFrame(() => heading.current?.focus());
  }
  function lock() {
    readLocal(false);
    unlock("");
    setSetup(undefined);
    setLocked(true);
    setData(undefined);
    setView("My Profile");
    setJobsView({ section: "discovered", revision: 0 });
    setJob("");
    setError("");
  }
  async function updateUsage() {
    const usage = await api<Usage>("/ops/llm-usage");
    setData((d) => d && { ...d, usage });
  }
  const run: Run = async (label, fn) => {
    setBusy(label);
    setError("");
    try {
      await fn();
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        if (e.passwordRequired) setAuth("password");
        lock();
      }
      if (e instanceof ApiError && e.status === 428) {
        setData(undefined);
        try {
          setSetup({
            ...(await api<ConnectionInfo>("/connection")),
            problem: e.message,
          });
        } catch {
          setSetup(undefined);
        }
      }
      setError(
        e instanceof ApiError
          ? e.message
          : "Connection interrupted. Check the API and try again.",
      );
    } finally {
      setBusy("");
      if (data) void updateUsage().catch(() => {});
    }
  };
  function load(password?: string) {
    run("Opening workspace", async () => {
      if (password !== undefined) await api("/auth/login", { password });
      const me = await api<{ auth_mode: string }>("/me");
      setAuth(me.auth_mode);
      setLocked(false);
      const status = await api<ConnectionInfo>("/connection");
      if (!status.ready) {
        setSetup(status);
        return;
      }
      const [profile, claims, docs, jobs, usage, locations] = await Promise.all(
        [
          api<Data["profile"]>("/profile"),
          api<Data["claims"]>("/claims"),
          api<Data["docs"]>("/intake/documents"),
          api<Data["jobs"]>("/jobs"),
          api<Usage>("/ops/llm-usage"),
          api<string[]>("/profile/locations"),
        ],
      );
      if (!data)
        setView(
          profile.version > 1 && claims.some((c) => c.verified_by_user)
            ? "Digest"
            : "My Profile",
        );
      setData({
        connection: status,
        highClaimLimits: status.high_claim_limits,
        profile,
        claims,
        docs,
        jobs,
        usage,
        locations,
      });
      setLocked(false);
    });
  }
  const initialized = useRef(false);
  useEffect(() => {
    if (!initialized.current) {
      initialized.current = true;
      load();
    }
  }, []);
  const passwordMode = auth === "password";
  const signOut = passwordMode
    ? () =>
        run("Signing out", async () => {
          await api("/auth/logout", {});
          lock();
        })
    : auth === "passcode"
      ? lock
      : undefined;
  if (setup && local && !data)
    return <LocalDiscovery back={() => readLocal(false)} lock={signOut} />;
  if (setup)
    return (
      <Connection
        initial={setup}
        browse={data ? undefined : () => readLocal(true)}
        lock={lock}
        cancel={data ? () => setSetup(undefined) : undefined}
        done={() => {
          setSetup(undefined);
          load();
        }}
      />
    );
  if (!data)
    return (
      <main className="gate">
        <Brand />
        <div className="card">
          <h1>{locked ? "Unlock workspace" : "Shortlist"}</h1>
          {error && <p role="alert">{error}</p>}
          {busy ? (
            <p role="status">{busy}…</p>
          ) : locked && passwordMode && location.protocol !== "https:" ? (
            <p>Open Shortlist over HTTPS to use password sign-in.</p>
          ) : locked ? (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const value = String(new FormData(e.currentTarget).get("pass"));
                if (passwordMode) {
                  load(value);
                  return;
                }
                unlock(value);
                load();
              }}
            >
              <label>
                {passwordMode ? "Password" : "Passcode"}
                <input
                  name="pass"
                  required
                  type="password"
                  autoComplete="current-password"
                />
              </label>
              <div className="end">
                <button>Unlock</button>
              </div>
            </form>
          ) : (
            <button onClick={() => load()}>Try again</button>
          )}
        </div>
      </main>
    );
  const { usage, connection } = data;
  const capped =
    usage.daily_requests >= usage.max_daily_requests ||
    usage.daily_tokens >= usage.max_daily_tokens ||
    Number(usage.daily_cost_usd) >= Number(usage.daily_usd_cap) ||
    Number(usage.monthly_cost_usd) >= Number(usage.monthly_usd_cap);
  const patch = (part: Partial<Data>) => setData((d) => d && { ...d, ...part });
  const nav = (
    <nav aria-label="Workspace">
      {(Object.keys(pages) as (keyof typeof pages)[]).map((page) => {
        const Icon = pages[page];
        return (
          <button
            key={page}
            aria-current={
              (view === "Tailor" ? "Jobs" : view) === page ? "page" : undefined
            }
            disabled={!!busy}
            onClick={() => (page === "Jobs" ? browse() : navigate(page))}
          >
            <Icon size={19} />
            {page}
          </button>
        );
      })}
    </nav>
  );
  return (
    <div className="shell">
      <aside>
        <Brand />
        {nav}
      </aside>
      <main className="workspace">
        <header className="spread">
          <h1 ref={heading} tabIndex={-1}>
            {view}
          </h1>
          <div className="row">
            <span className="privacy">
              <LockKeyhole size={14} />
              Private workspace
            </span>
            {signOut && (
              <button className="ghost" onClick={signOut} disabled={!!busy}>
                <LogOut size={16} />
                Lock
              </button>
            )}
          </div>
        </header>
        {busy && (
          <div className="notice" role="status">
            <LoaderCircle className="animate-spin" size={19} />
            {busy}…
          </div>
        )}
        {error && (
          <div className="notice warning" role="alert">
            {error} {error.includes("ChatGPT") && <ManageUsage />}
            <button className="ghost" onClick={() => setError("")}>
              Dismiss
            </button>
          </div>
        )}
        {capped && !error && (
          <div className="warning mb-4" role="status">
            Model calls paused. Check the limits in Ops. You can still edit
            profile details and export reviewed drafts.
          </div>
        )}
        <fieldset disabled={!!busy} aria-label={view} aria-busy={!!busy}>
          <div hidden={view !== "My Profile"}>
            <ProfilePage
              data={data}
              patch={patch}
              run={run}
              next={() => navigate("Jobs")}
            />
          </div>
          <div hidden={view !== "Jobs"}>
            <Jobs
              key={jobsView.revision}
              initial={jobsView.section}
              minimum={jobsView.minFit}
              active={view === "Jobs"}
              data={data}
              patch={patch}
              run={run}
              tailor={(id) => {
                setJob(id);
                navigate("Tailor");
              }}
            />
          </div>
          <div hidden={view !== "Tailor"}>
            <Tailor
              markBuilt={(id) =>
                patch({
                  jobs: data.jobs.map((item) =>
                    item.id === id ? { ...item, package_built: true } : item,
                  ),
                })
              }
              data={data}
              job={job}
              key={job}
              run={run}
              active={view === "Tailor"}
              jobs={() => navigate("Jobs")}
            />
          </div>
          {view === "Digest" && (
            <div className="stack">
              <MorningDigest browse={browse} />
              {data.claims.some((c) => !c.verified_by_user) && (
                <div className="card spread">
                  <div>
                    <h3>Experience awaiting review</h3>
                    <p>
                      {data.claims.filter((c) => !c.verified_by_user).length}{" "}
                      details need confirmation before tailoring.
                    </p>
                  </div>
                  <button
                    className="secondary"
                    onClick={() => navigate("My Profile")}
                  >
                    Review experience
                  </button>
                </div>
              )}
              <DeliveryHistory />
            </div>
          )}
          {view === "Sources" && <Sources run={run} />}
          {view === "Ops" && (
            <section className="stack">
              <Upgrade />
              <DeliveryHistory />
              <div className="spread">
                <h2>Model usage</h2>
                <div className="row">
                  <button
                    onClick={() =>
                      run("Opening settings", async () =>
                        setSetup(await api<ConnectionInfo>("/connection")),
                      )
                    }
                  >
                    Model connection
                  </button>
                  <button
                    className="secondary"
                    onClick={() =>
                      run("Refreshing", async () => {
                        refresh();
                        const [connection] = await Promise.all([
                          api<ConnectionInfo>("/connection"),
                          updateUsage(),
                        ]);
                        setData((d) => d && { ...d, connection });
                      })
                    }
                  >
                    <RefreshCw size={16} /> Refresh
                  </button>
                </div>
              </div>
              <div className="columns">
                {(["fast", "deep"] as const).map((slot) => {
                  const thinking = connection[`llm_${slot}_thinking`];
                  return (
                    <div key={slot} className="card">
                      <p>{slot === "fast" ? "Fast model" : "Deep model"}</p>
                      <h3>{connection[`llm_${slot}_model`]}</h3>
                      <small>
                        Thinking ·{" "}
                        {thinking && thinking !== "default"
                          ? thinking
                          : "Provider default"}
                      </small>
                    </div>
                  );
                })}
                {[
                  [
                    "Daily spend",
                    cost(usage.daily_cost_usd),
                    cost(usage.daily_usd_cap),
                  ],
                  [
                    "Monthly spend",
                    cost(usage.monthly_cost_usd),
                    cost(usage.monthly_usd_cap),
                  ],
                  [
                    "Daily tokens",
                    usage.daily_tokens.toLocaleString(),
                    usage.max_daily_tokens.toLocaleString(),
                  ],
                  [
                    "Daily requests",
                    usage.daily_requests,
                    usage.max_daily_requests,
                  ],
                ].map(([name, v, max]) => (
                  <div key={name} className="card">
                    <p>{name}</p>
                    <h2>
                      {v} <small> / {max}</small>
                    </h2>
                  </div>
                ))}
              </div>
              <p>
                Access via {readable(auth)} ·{" "}
                {health.kind === "ok"
                  ? "Database connected · v" + health.data.version
                  : "Check API connection"}{" "}
                · API costs in USD · ChatGPT <ManageUsage />
              </p>
              <h2>Recent runs</h2>
              {!usage.recent_runs.length && <p>No provider requests yet.</p>}
              {usage.recent_runs.map((r) => (
                <article className="card spread" key={r.id}>
                  <div>
                    <strong>
                      {readable(
                        r.task_type.replace(
                          "extract_claims",
                          "extract_experience",
                        ),
                      )}
                    </strong>{" "}
                    · {r.slot && (r.slot === "deep" ? "Deep · " : "Fast · ")}
                    {r.model_id}
                    <p>
                      {date(r.created_at)} · {r.status} {r.error_code}
                    </p>
                  </div>
                  <div>
                    {r.opencode_go
                      ? "OpenCode Go · Plan"
                      : r.codex_device
                        ? "Codex · ChatGPT plan"
                        : r.chatgpt
                          ? "ChatGPT plan"
                          : cost(r.cost_usd)}
                    <p>
                      {r.input_tokens} in / {r.output_tokens} out ·{" "}
                      {r.latency_ms ?? "—"} ms
                    </p>
                  </div>
                  <RunDetails run={r} />
                </article>
              ))}
            </section>
          )}
        </fieldset>
      </main>
    </div>
  );
}

export function RunDetails({ run }: { run: Usage["recent_runs"][number] }) {
  const d = run.diagnostics;
  if (!d && !run.prompt_version) return null;
  return (
    <div className="run-details">
      {d && (
        <>
          <p>
            Thinking requested ·{" "}
            {d.thinking === "default" ? "Provider default" : d.thinking} ·{" "}
            {d.reservation_only ? "Budget reservation" : "Output limit"}{" "}
            {d.output_limit.toLocaleString()} tokens
          </p>
          {run.status !== "pending" && (
            <p>
              {d.reasoning_tokens != null && d.visible_tokens != null ? (
                <>
                  {d.reasoning_tokens.toLocaleString()} reasoning ·{" "}
                  {d.visible_tokens.toLocaleString()} visible (estimated)
                </>
              ) : (
                "Token breakdown unavailable"
              )}
              {d.first_text_ms != null && (
                <> · First text {d.first_text_ms} ms</>
              )}
              {d.finish_reason && <> · Finish {d.finish_reason}</>}
              {d.claims_extracted != null && (
                <>
                  {" "}
                  · {d.claims_extracted}{" "}
                  {d.claims_extracted === 1 ? "detail" : "details"} extracted
                </>
              )}
            </p>
          )}
        </>
      )}
      {run.prompt_template ? (
        <details>
          <summary>View prompt · {run.prompt_version}</summary>
          <p>
            Base template only. Personal data, provider responses and repair
            messages are omitted.
          </p>
          <pre>{run.prompt_template}</pre>
        </details>
      ) : (
        run.prompt_version && (
          <p>Prompt {run.prompt_version} · Template unavailable</p>
        )
      )}
    </div>
  );
}
