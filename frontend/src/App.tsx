import { ErrorNotice } from "./ErrorNotice";
import { isFullDraft, useResumeBuild } from "./ResumeBuild";
import { DeliveryHistory, MorningDigest } from "./Digest";
import { DiscoveryRuns } from "./Discovery";
import { Inbox } from "./Inbox";
import { Upgrade } from "./Upgrade";
import { Sources } from "./Sources";
import { ManageUsage } from "./ChatGPT";
import { useCallback, useEffect, useState, useRef } from "react";
import {
  BookmarkCheck,
  Wallet,
  CalendarDays,
  Layers,
  Send,
  UserRound,
  BriefcaseBusiness,
  Newspaper,
  Activity,
  Settings,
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
  waitForExtraction,
  Usage,
} from "./api";
import { useHealth } from "./hooks/useHealth";
import { ProfilePage } from "./Profile";
import { Connection, ConnectionInfo } from "./Connection";
import { Jobs } from "./Jobs";
import { useNavigation } from "./hooks/useNavigation";
import { Tailor } from "./Tailor";

const pages = {
  Digest: Newspaper,
  Shortlist: BriefcaseBusiness,
  Experience: UserRound,
  Settings,
  Usage: Activity,
};
type Page = keyof typeof pages;
const pageNames = Object.keys(pages) as Page[];
function pageFor(slug: string) {
  return pageNames.find((name) => name.toLowerCase() === slug);
}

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

function ExperienceReset({
  disabled,
  remove,
}: {
  disabled: boolean;
  remove: (confirmation: string) => void;
}) {
  const [confirmation, setConfirmation] = useState<string>();
  return (
    <section className="card stack" aria-label="Experience data">
      <h2>Experience data</h2>
      <p>
        Permanently delete saved uploads, contact details, experience, skills,
        drafts, review history and your master résumé. This also turns off
        automatic master updates.
      </p>
      <p>
        Saved jobs, job-specific résumés, job preferences, model connections and
        usage history stay in place.
      </p>
      {confirmation === undefined ? (
        <div>
          <button
            className="secondary danger-text"
            disabled={disabled}
            onClick={() => setConfirmation("")}
          >
            Delete all experience
          </button>
        </div>
      ) : (
        <>
          <p role="alert">
            This cannot be undone. Unsaved experience edits will be lost.
            Requests already sent to Deep may still count toward usage.
          </p>
          <label>
            Type DELETE to confirm
            <input
              autoComplete="off"
              value={confirmation}
              onChange={(event) => setConfirmation(event.target.value)}
            />
          </label>
          <div className="row reset-actions">
            <button
              className="secondary"
              onClick={() => setConfirmation(undefined)}
            >
              Cancel
            </button>
            <button
              className="secondary danger-text"
              disabled={disabled || confirmation !== "DELETE"}
              onClick={() => remove(confirmation)}
            >
              Permanently delete all experience
            </button>
          </div>
        </>
      )}
    </section>
  );
}

export function App() {
  const { health, refresh } = useHealth();
  const [local, readLocal] = useState(false);
  const [localProfile, setLocalProfile] =
    useState<Pick<Data, "profile" | "docs" | "claims" | "locations">>();
  const [setup, setSetup] = useState<ConnectionInfo>();
  const [data, setData] = useState<Data & { connection: ConnectionInfo }>();
  const [locked, setLocked] = useState(false),
    [auth, setAuth] = useState("");
  const [busy, setBusy] = useState("Opening workspace"),
    [error, setError] = useState("");
  const { path, base, last, heading, navigate, reset } = useNavigation();
  const [, root, panel, sub] = base.split("/");
  const page = pageFor(root) ?? "Digest";
  const selectedJob =
    root === "shortlist"
      ? data?.jobs.find((j) => j.id === panel)?.id
      : undefined;
  const view = selectedJob && sub === "tailor" ? "Tailor" : page;
  const [job, setJob] = useState("");
  const [draftJobs, setDraftJobs] = useState<string[]>([]);
  const { buildResume, building, built, setBuilt } = useResumeBuild(
    view === "Tailor" && !setup ? selectedJob : undefined,
    navigate,
    draftJobs,
  );
  const retainDraft = useCallback((id: string, dirty: boolean) => {
    setDraftJobs((old) =>
      old.includes(id) === dirty
        ? old
        : dirty
          ? [...old, id]
          : old.filter((key) => key !== id),
    );
  }, []);
  const currentJob = view === "Tailor" ? selectedJob : job;
  useEffect(() => {
    if (view === "Tailor" && selectedJob) setJob(selectedJob);
  }, [view, selectedJob]);
  const [pending, setPending] = useState<Record<string, string>>({});
  const [failures, setFailures] = useState<Record<string, string>>({});
  const working =
    page === "Shortlist" && building ? "Building resume" : pending[page];
  const [experienceReset, setExperienceReset] = useState(0);
  const [experienceReady, setExperienceReady] = useState(false);
  useEffect(() => {
    if (base === "/experience/skills") setExperienceReady(false);
  }, [base, experienceReady]);
  function browse(decision?: "watch", minimum?: number) {
    const filters = new URLSearchParams();
    if (decision) filters.set("decision", decision);
    if (minimum !== undefined) {
      if (data?.profile.preferences.criteria) filters.set("decision", "match");
      filters.set("min_fit", String(minimum));
    }
    const query = filters.toString();
    navigate("/shortlist" + (query ? "#" + query : ""));
  }
  function lock() {
    readLocal(false);
    setLocalProfile(undefined);
    unlock("");
    setSetup(undefined);
    setLocked(true);
    setData(undefined);
    reset();
    setFailures({});
    setPending({});
    setExperienceReady(false);
    setBuilt(undefined);
    setJob("");
    setDraftJobs([]);
    setError("");
  }
  async function updateUsage() {
    const usage = await api<Usage>("/ops/llm-usage");
    setData((d) => d && { ...d, usage });
  }
  const run: Run = (label, fn) => execute(label, fn, false);
  async function execute(
    label: string,
    fn: () => Promise<void>,
    global = true,
    scope = page,
  ) {
    if (global) setBusy(label);
    else setPending((old) => ({ ...old, [scope]: label }));
    setFailures((old) => ({ ...old, [scope]: "" }));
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
      const message =
        e instanceof ApiError
          ? e.message
          : "Connection interrupted. Check the API and try again.";
      if (global || (e instanceof ApiError && [401, 428].includes(e.status)))
        setError(message);
      else setFailures((old) => ({ ...old, [scope]: message }));
    } finally {
      if (global) setBusy("");
      else setPending((old) => ({ ...old, [scope]: "" }));
      if (data) void updateUsage().catch(() => {});
    }
  }
  function load(password?: string) {
    execute("Opening workspace", async () => {
      if (password !== undefined) await api("/auth/login", { password });
      const me = await api<{
        auth_mode: string;
        active_extraction_id?: string;
      }>("/me");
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
      if (!pageFor(window.location.pathname.split("/")[1]))
        navigate("/digest", true);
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
      const id = me.active_extraction_id;
      if (id) {
        void execute(
          "Extracting experience and skills",
          async () => {
            const claims = await waitForExtraction(id);
            setData((d) => d && { ...d, claims });
            setExperienceReady(true);
            void updateUsage().catch(() => {});
          },
          false,
          "Experience",
        );
      }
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
        execute("Signing out", async () => {
          await api("/auth/logout", {});
          lock();
        })
    : auth === "passcode"
      ? lock
      : undefined;
  if (setup && local && !data)
    return <LocalDiscovery back={() => readLocal(false)} lock={signOut} />;
  if (setup && localProfile && !data) {
    return (
      <main className="workspace stack">
        <div className="spread">
          <Brand />
          <div className="row">
            <button
              className="secondary"
              disabled={!!busy}
              onClick={() => {
                if (
                  window.confirm(
                    "Return to model setup? Unsaved edits and unsubmitted supporting files will be discarded.",
                  )
                ) {
                  setLocalProfile(undefined);
                  setError("");
                }
              }}
            >
              Back to model setup
            </button>
            {signOut && (
              <button className="ghost" onClick={signOut}>
                Lock
              </button>
            )}
          </div>
        </div>
        <h1>Experience</h1>
        <p className="info">
          Working locally in Shortlist. Connect a provider to draft with Deep.
        </p>
        {error && <ErrorNotice message={error} />}
        {busy && <p role="status">{busy}…</p>}
        <fieldset disabled={!!busy}>
          <ProfilePage
            data={localProfile}
            localOnly
            patch={(changes) =>
              setLocalProfile(
                (current) => current && { ...current, ...changes },
              )
            }
            run={(label, fn) => execute(label, fn)}
            next={() => setLocalProfile(undefined)}
          />
        </fieldset>
      </main>
    );
  }
  function openLocalProfile() {
    if (busy) return;
    void execute("Opening Experience", async () => {
      const [profile, claims, docs, locations] = await Promise.all([
        api<Data["profile"]>("/profile"),
        api<Data["claims"]>("/claims"),
        api<Data["docs"]>("/intake/documents"),
        api<string[]>("/profile/locations"),
      ]);
      setLocalProfile({ profile, claims, docs, locations });
    });
  }
  const connectionPanel = setup && (
    <Connection
      initial={setup}
      browse={data ? undefined : () => readLocal(true)}
      experience={data ? undefined : openLocalProfile}
      lock={lock}
      cancel={data ? () => setSetup(undefined) : undefined}
      done={() => {
        setSetup(undefined);
        load();
      }}
    />
  );
  if (connectionPanel && !data)
    return (
      <>
        {error && error !== setup?.problem && <ErrorNotice message={error} />}
        {busy && <p role="status">{busy}…</p>}
        {connectionPanel}
      </>
    );
  if (!data)
    return (
      <main className="gate">
        <Brand />
        <div className="card">
          <h1>{locked ? "Unlock workspace" : "Shortlist"}</h1>
          {error && <ErrorNotice message={error} />}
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
  const unconfirmed = data.claims.filter(
    (claim) => !claim.verified_by_user,
  ).length;
  const metrics = [
    {
      name: "Daily spend",
      icon: Wallet,
      value: Number(usage.daily_cost_usd),
      limit: usage.daily_usd_cap === null ? null : Number(usage.daily_usd_cap),
      currency: true,
    },
    {
      name: "Monthly spend",
      icon: CalendarDays,
      value: Number(usage.monthly_cost_usd),
      limit:
        usage.monthly_usd_cap === null ? null : Number(usage.monthly_usd_cap),
      currency: true,
    },
    {
      name: "Daily tokens",
      icon: Layers,
      value: usage.daily_tokens,
      limit: usage.max_daily_tokens,
    },
    {
      name: "Daily requests",
      icon: Send,
      value: usage.daily_requests,
      limit: usage.max_daily_requests,
    },
  ];
  const reached = metrics.filter(
    ({ value, limit }) => limit != null && value >= limit,
  );
  const patch = (part: Partial<Data>) => setData((d) => d && { ...d, ...part });
  const message = error || failures[page];
  const anyPending = !!busy || Object.values(pending).some(Boolean);
  const nav = (
    <nav aria-label="Workspace">
      {pageNames.map((name) => {
        const Icon = pages[name];
        const slug = name.toLowerCase();
        const href =
          name === "Shortlist"
            ? (last.discovery ?? "/shortlist")
            : name === page
              ? path
              : (last[slug] ?? "/" + slug);
        return (
          <a
            key={name}
            className={name === "Settings" ? "settings-link" : undefined}
            href={href}
            aria-current={page === name ? "page" : undefined}
            onClick={(event) => {
              if (
                event.metaKey ||
                event.ctrlKey ||
                event.shiftKey ||
                event.altKey ||
                event.button
              )
                return;
              event.preventDefault();
              if (!busy) navigate(href);
            }}
          >
            <Icon size={19} aria-hidden="true" />
            {name}
          </a>
        );
      })}
    </nav>
  );
  return (
    <>
      {connectionPanel}
      <div className="shell" hidden={!!setup}>
        <a
          className="skip"
          href="#workspace"
          onClick={(e) => {
            e.preventDefault();
            heading.current?.focus();
          }}
        >
          Skip to main content
        </a>
        <aside>
          <Brand />
          {nav}
        </aside>
        <main id="workspace" className="workspace">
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
                <button
                  className="ghost"
                  onClick={signOut}
                  disabled={anyPending}
                >
                  <LogOut size={16} />
                  Lock
                </button>
              )}
            </div>
          </header>
          {experienceReady && base !== "/experience/skills" && (
            <div className="notice" role="status">
              Experience extraction finished.
              <button
                className="secondary"
                onClick={() => navigate("/experience/skills")}
              >
                Review experience
              </button>
            </div>
          )}
          {!busy && !working && anyPending && (
            <p className="info mb-4" role="status">
              {Object.values(pending).filter(Boolean).join(" · ")}… Lock and
              model settings are available when this finishes.
            </p>
          )}
          {(busy || working) && (
            <div className="notice" role="status">
              <LoaderCircle
                className="motion-safe:animate-spin"
                aria-hidden="true"
                size={19}
              />
              {busy || working}…
            </div>
          )}
          {message && (
            <div className="workspace-error">
              <ErrorNotice message={message}>
                {message.includes("ChatGPT") && <ManageUsage />}
                <button
                  className="ghost"
                  onClick={() => {
                    setError("");
                    setFailures((old) => ({ ...old, [page]: "" }));
                  }}
                >
                  Dismiss
                </button>
              </ErrorNotice>
            </div>
          )}
          {reached.length > 0 && !message && (
            <div className="warning spread mb-4" role="status">
              <div>
                <strong>
                  Workspace limit reached ·{" "}
                  {reached.map(({ name }) => name).join(", ")}
                </strong>
                <p>
                  You can still edit profile details and revise saved resumes.
                </p>
              </div>
              {view !== "Usage" && (
                <button
                  className="secondary"
                  onClick={() => navigate("/usage")}
                >
                  View usage
                </button>
              )}
            </div>
          )}
          <fieldset
            disabled={!!busy || !!working}
            aria-label={view}
            aria-busy={!!busy || !!working}
          >
            <div hidden={view !== "Experience"}>
              {(page === "Experience" || last.experience) && (
                <ProfilePage
                  key={experienceReset}
                  active={page === "Experience" && !setup}
                  panel={
                    page === "Experience"
                      ? panel
                      : last.experience?.split("/")[2]
                  }
                  navigate={navigate}
                  data={data}
                  patch={patch}
                  run={run}
                  next={() => navigate(last.discovery ?? "/shortlist")}
                />
              )}
            </div>
            <div hidden={view !== "Shortlist"}>
              {(page === "Shortlist" || last.shortlist) && (
                <Jobs
                  path={page === "Shortlist" ? path : last.shortlist}
                  discovery={
                    base === "/shortlist"
                      ? path
                      : (last.discovery ?? "/shortlist")
                  }
                  navigate={navigate}
                  active={view === "Shortlist" && !setup}
                  data={data}
                  patch={patch}
                  run={run}
                  buildResume={buildResume}
                />
              )}
            </div>
            <div hidden={view !== "Tailor"}>
              {Array.from(
                new Set(currentJob ? [...draftJobs, currentJob] : draftJobs),
              ).map((id) => (
                <div key={id} hidden={id !== selectedJob}>
                  <Tailor
                    updateClaims={(changed) =>
                      setData(
                        (d) =>
                          d && {
                            ...d,
                            claims: [
                              ...changed,
                              ...d.claims.filter(
                                (c) => !changed.some((x) => x.id === c.id),
                              ),
                            ],
                          },
                      )
                    }
                    buildResume={buildResume}
                    building={building === id}
                    built={built?.job_id === id ? built : undefined}
                    consume={() => setBuilt(undefined)}
                    retainDraft={retainDraft}
                    markBuilt={(id) =>
                      patch({
                        jobs: data.jobs.map((item) =>
                          item.id === id
                            ? { ...item, package_built: true }
                            : item,
                        ),
                      })
                    }
                    data={data}
                    job={id}
                    run={run}
                    active={view === "Tailor" && id === selectedJob && !setup}
                    jobs={() => navigate("/shortlist/" + id)}
                  />
                </div>
              ))}
            </div>
            {view === "Digest" && (
              <div className="stack">
                <MorningDigest
                  browse={browse}
                  configure={() => navigate("/settings/digest")}
                />
                {unconfirmed > 0 && (
                  <div className="card spread">
                    <div>
                      <h3>Experience awaiting review</h3>
                      <p>
                        {unconfirmed}{" "}
                        {unconfirmed === 1 ? "detail needs" : "details need"}{" "}
                        confirmation before tailoring.
                      </p>
                    </div>
                    <button
                      className="secondary"
                      onClick={() => navigate("/experience/skills")}
                    >
                      Review experience
                    </button>
                  </div>
                )}
                {!data.claims.length && (
                  <div className="card spread">
                    <div>
                      <h3>Set up your experience</h3>
                      <p>
                        Add your background and target roles to personalize job
                        matches.
                      </p>
                    </div>
                    <button onClick={() => navigate("/experience")}>
                      Open Experience
                    </button>
                  </div>
                )}
              </div>
            )}
            {(page === "Settings" || last.settings) && (
              <div hidden={page !== "Settings"}>
                <Sources
                  models={
                    <section className="stack">
                      <div className="spread">
                        <h2>Models &amp; limits</h2>
                        <button
                          disabled={anyPending}
                          onClick={() =>
                            execute("Opening settings", async () =>
                              setSetup(
                                await api<ConnectionInfo>("/connection"),
                              ),
                            )
                          }
                        >
                          Model connection
                        </button>
                      </div>
                      <div className="columns">
                        {(["fast", "deep"] as const).map((slot) => {
                          const thinking = connection[`llm_${slot}_thinking`];
                          return (
                            <div key={slot} className="card">
                              <p>
                                {slot === "fast" ? "Fast model" : "Deep model"}
                              </p>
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
                      </div>
                      <Upgrade />
                      {page === "Settings" && (
                        <ExperienceReset
                          disabled={anyPending || !!building}
                          remove={(confirmation) =>
                            execute("Deleting experience", async () => {
                              const profile = await api<Data["profile"]>(
                                "/experience/reset",
                                { confirmation },
                              );
                              patch({ profile, docs: [], claims: [] });
                              setExperienceReady(false);
                              setExperienceReset((n) => n + 1);
                              setFailures((old) => ({
                                ...old,
                                Experience: "",
                              }));
                              navigate("/experience/import");
                            })
                          }
                        />
                      )}
                    </section>
                  }
                  run={run}
                  active={page === "Settings" && !setup}
                  panelId={
                    page === "Settings" ? panel : last.settings?.split("/")[2]
                  }
                  navigate={navigate}
                />
              </div>
            )}
            {view === "Usage" && (
              <section className="stack">
                <section className="stack">
                  <div className="spread">
                    <h2>Model usage</h2>
                    <div className="row">
                      <button
                        className="secondary"
                        onClick={() =>
                          run("Refreshing", async () => {
                            refresh();
                            await updateUsage();
                          })
                        }
                      >
                        <RefreshCw size={16} /> Refresh
                      </button>
                    </div>
                  </div>
                  <div className="usage-metrics">
                    {metrics.map(
                      ({ name, value, limit, currency, icon: Icon }) => {
                        const format = (amount: number) =>
                          currency
                            ? cost(String(amount))
                            : amount.toLocaleString();
                        return (
                          <div key={name} className="card">
                            <h3>
                              <Icon size={16} aria-hidden="true" />
                              {name}
                            </h3>
                            <div>
                              <strong>{format(value)}</strong>{" "}
                              <small>
                                / {limit == null ? "Unlimited" : format(limit)}
                              </small>
                            </div>
                            {limit != null && limit > 0 && (
                              <progress
                                aria-label={name}
                                max={limit}
                                value={Math.min(value, limit)}
                              />
                            )}
                            {limit != null && value >= limit && (
                              <span className="status-pill status-pending">
                                Limit reached
                              </span>
                            )}
                          </div>
                        );
                      },
                    )}
                  </div>
                  <p>
                    API costs in USD · ChatGPT <ManageUsage />
                  </p>
                </section>
                <section className="stack">
                  <div className="setting-heading">
                    <h2>System</h2>
                    <p>
                      Access via {readable(auth)} ·{" "}
                      {health.kind === "ok"
                        ? "Database connected" +
                          (health.data.version
                            ? " · v" + health.data.version
                            : "")
                        : "Check API connection"}
                    </p>
                  </div>
                </section>
                <section className="stack">
                  <h2>Activity</h2>
                  <DiscoveryRuns run={run} />
                  <DeliveryHistory />
                  <h3>Recent model runs</h3>
                  {!usage.recent_runs.length && (
                    <p>No provider requests yet.</p>
                  )}
                  {usage.recent_runs.map((r) => (
                    <article className="card spread" key={r.id}>
                      <div>
                        <strong>{runLabel(r)}</strong> ·{" "}
                        {r.slot && (r.slot === "deep" ? "Deep · " : "Fast · ")}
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
              </section>
            )}
          </fieldset>
        </main>
      </div>
    </>
  );
}

function runLabel(run: Usage["recent_runs"][number]) {
  const task = run.task_type.replace(/:repair$/, "");
  const label =
    task === "tailor_resume" && isFullDraft(run.prompt_version)
      ? "Full draft writer"
      : task === "build_master"
        ? "Master resume"
        : readable(task.replace("extract_claims", "extract_experience"));
  return label + (task === run.task_type ? "" : " · repair");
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
