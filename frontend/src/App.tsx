import { ActionAgenda } from "./ActionAgenda";
import { BuildEstimate } from "./JobReadiness";
import { ErrorNotice } from "./ErrorNotice";
import { isFullDraft, useResumeBuild } from "./ResumeBuild";
import { DeliveryHistory, MorningDigest } from "./Digest";
import { DiscoveryRuns } from "./Discovery";
import { Upgrade } from "./Upgrade";
import { ManageUsage } from "./ChatGPT";
import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useState,
  useRef,
} from "react";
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
import type { ConnectionInfo } from "./Connection";
import { useUsage } from "./hooks/useUsage";
import { useNavigation } from "./hooks/useNavigation";

const Inbox = lazy(() => import("./Inbox").then((m) => ({ default: m.Inbox })));
const Sources = lazy(() =>
  import("./Sources").then((m) => ({ default: m.Sources })),
);
const ProfilePage = lazy(() =>
  import("./Profile").then((m) => ({ default: m.ProfilePage })),
);
const Jobs = lazy(() => import("./Jobs").then((m) => ({ default: m.Jobs })));
const loadTailor = () =>
  import("./Tailor").then((m) => ({ default: m.Tailor }));
const Tailor = lazy(loadTailor);
const Connection = lazy(() =>
  import("./Connection").then((m) => ({ default: m.Connection })),
);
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
  const [listing, setListing] = useState<string>();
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
            setListing(undefined);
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
          initialListing={listing}
          initialMinFit={minFit}
          key={listing ?? inbox}
          initialDecision={inbox === "watch" ? "watch" : ""}
        />
      ) : (
        <>
          <MorningDigest
            openListing={(id) => {
              setListing(id);
              show("all");
            }}
            browse={(decision, minimum) => {
              setListing(undefined);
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

type Summary = { claims: number; unconfirmed: number; has_criteria: boolean };
type WorkspaceData = Partial<Data> & {
  jobs: Data["jobs"];
  connection: ConnectionInfo;
  summary?: Summary;
};

async function experienceData(signal?: AbortSignal) {
  const [profile, claims, docs, locations] = await Promise.all([
    api<Data["profile"]>("/profile", undefined, "GET", signal),
    api<Data["claims"]>("/claims", undefined, "GET", signal),
    api<Data["docs"]>("/intake/documents", undefined, "GET", signal),
    api<string[]>("/profile/locations", undefined, "GET", signal),
  ]);
  return { profile, claims, docs, locations };
}

const loading = <p role="status">Loading…</p>;

export function App() {
  return (
    <Suspense fallback={loading}>
      <Workspace />
    </Suspense>
  );
}

function Workspace() {
  const { health, refresh } = useHealth();
  const [local, readLocal] = useState(false);
  const [localProfile, setLocalProfile] =
    useState<Pick<Data, "profile" | "docs" | "claims" | "locations">>();
  const [setup, setSetup] = useState<ConnectionInfo>();
  const [data, setData] = useState<WorkspaceData>();
  const [locked, setLocked] = useState(false),
    [auth, setAuth] = useState("");
  const [busy, setBusy] = useState("Opening workspace"),
    [error, setError] = useState("");
  const { path, base, last, heading, navigate, reset } = useNavigation();
  const [, root, panel, sub] = base.split("/");
  const localMode = data?.connection.ready === false;
  const hash = new URLSearchParams(path.split("#")[1]);
  const page =
    localMode && ["settings", "usage"].includes(root)
      ? "Digest"
      : (pageFor(root) ?? "Digest");
  const {
    usage,
    hasHistory,
    failed: usageFailed,
    refresh: updateUsage,
  } = useUsage(localMode ? undefined : data?.connection, page === "Usage");
  const selectedJob =
    root === "shortlist"
      ? data?.jobs.find((j) => j.id === panel)?.id
      : undefined;
  const view = selectedJob && sub === "tailor" ? "Tailor" : page;
  // On a direct link, load the editor in parallel with the application lookup.
  // The lazy component still owns rendering once the job is available.
  const openingTailor =
    page === "Shortlist" && sub === "tailor" && !selectedJob;
  useEffect(() => {
    if (openingTailor) void loadTailor().catch(() => {});
  }, [openingTailor]);
  const [job, setJob] = useState("");
  const [draftJobs, setDraftJobs] = useState<string[]>([]);
  const { buildResume, building, built, setBuilt, submitting, controls } =
    useResumeBuild(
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
    page === "Shortlist" && submitting ? "Building resume" : pending[page];
  const [experienceReset, setExperienceReset] = useState(0);
  const [experienceReady, setExperienceReady] = useState(false);
  useEffect(() => {
    if (base === "/experience/skills") setExperienceReady(false);
  }, [base, experienceReady]);
  function browse(decision?: "watch", minimum?: number) {
    const filters = new URLSearchParams();
    if (decision) filters.set("decision", decision);
    if (minimum !== undefined) {
      if (
        data?.profile
          ? !!data.profile.preferences.criteria
          : data?.summary?.has_criteria
      )
        filters.set("decision", "match");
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
      if (!pageFor(window.location.pathname.split("/")[1]))
        navigate("/digest", true);
      // Updating connection settings must not unmount editors with unsaved drafts.
      setData((current) => ({
        ...current,
        connection: status,
        highClaimLimits: status.high_claim_limits,
        jobs: current?.jobs ?? [],
      }));
      setLocked(false);
      const id = me.active_extraction_id;
      if (id) {
        void execute(
          "Extracting experience and skills",
          async () => {
            const claims = await waitForExtraction(id);
            setData((d) => d && { ...d, claims });
            setExperienceReady(true);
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
  const [retry, retryLoad] = useState(0);
  const [loadFailed, setLoadFailed] = useState(false);
  const ready =
    data?.profile && data.claims && data.docs && data.locations
      ? {
          ...data,
          profile: data.profile,
          claims: data.claims,
          docs: data.docs,
          locations: data.locations,
        }
      : undefined;
  const applicationList =
    page === "Shortlist" && ["in_progress", "archive"].includes(panel);
  const needExperience =
    page === "Experience" || (page === "Shortlist" && !applicationList);
  const needsSummary = page === "Digest" && !data?.summary && !ready;
  const connection = data?.connection;
  const deferred = !connection
    ? undefined
    : needsSummary
      ? "summary"
      : needExperience && !ready
        ? "experience"
        : undefined;
  useEffect(() => {
    setLoadFailed(false);
    if (!deferred) return;
    const controller = new AbortController();
    const { signal } = controller;
    const request =
      deferred === "summary"
        ? api<Summary>("/me/summary", undefined, "GET", signal).then(
            (summary) => ({ summary }),
          )
        : experienceData(signal);
    void request
      .then((values) => {
        if (signal.aborted) return;
        setData((current) =>
          current && current.connection === connection
            ? { ...values, ...current }
            : current,
        );
      })
      .catch((e) => {
        if (signal.aborted) return;
        if (e instanceof ApiError && e.status === 401) lock();
        else setLoadFailed(true);
      });
    return () => controller.abort();
  }, [connection, deferred, retry]);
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
      setLocalProfile(await experienceData());
    });
  }
  const connectionPanel = setup && (
    <Connection
      initial={setup}
      applications={
        data
          ? undefined
          : () => {
              setData({ connection: setup, jobs: [] });
              setSetup(undefined);
              setError("");
              if (root !== "shortlist" || panel === "add")
                navigate("/shortlist/in_progress");
            }
      }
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
  if (!connection) return null;
  const unconfirmed =
    data.claims?.filter((claim) => !claim.verified_by_user).length ??
    data.summary?.unconfirmed ??
    0;
  const metrics = !usage
    ? []
    : [
        {
          name: "Daily spend",
          icon: Wallet,
          value: Number(usage.daily_cost_usd),
          limit:
            usage.daily_usd_cap === null ? null : Number(usage.daily_usd_cap),
          currency: true,
        },
        {
          name: "Monthly spend",
          icon: CalendarDays,
          value: Number(usage.monthly_cost_usd),
          limit:
            usage.monthly_usd_cap === null
              ? null
              : Number(usage.monthly_usd_cap),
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
      {pageNames
        .filter(
          (name) => !localMode || (name !== "Settings" && name !== "Usage"),
        )
        .map((name) => {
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
          {localMode && (
            <div className="info spread mb-4">
              <span>
                Local workspace · You can track applications and review saved
                résumés.
              </span>
              <button
                className="secondary"
                onClick={() => setSetup(data.connection)}
              >
                Model setup
              </button>
            </div>
          )}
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
            {deferred && loadFailed && (
              <ErrorNotice message="Couldn’t load experience details.">
                <button
                  className="secondary"
                  onClick={() => retryLoad((n) => n + 1)}
                >
                  Try again
                </button>
              </ErrorNotice>
            )}
            {deferred === "experience" && !loadFailed && loading}
            <div hidden={view !== "Experience"}>
              {ready && (page === "Experience" || last.experience) && (
                <Suspense fallback={loading}>
                  <ProfilePage
                    key={experienceReset}
                    strengthenId={hash.get("strengthen") ?? undefined}
                    localOnly={localMode}
                    active={page === "Experience" && !setup}
                    panel={
                      page === "Experience"
                        ? panel
                        : last.experience?.split("/")[2]
                    }
                    navigate={navigate}
                    data={ready}
                    patch={patch}
                    run={run}
                    next={() => navigate(last.discovery ?? "/shortlist")}
                  />
                </Suspense>
              )}
            </div>
            <div hidden={view !== "Shortlist"}>
              {(ready || applicationList || last.shortlist) &&
                (page === "Shortlist" || last.shortlist) && (
                  <Suspense fallback={loading}>
                    <Jobs
                      local={localMode}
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
                  </Suspense>
                )}
            </div>
            <div hidden={view !== "Tailor"}>
              {ready &&
                Array.from(
                  new Set(currentJob ? [...draftJobs, currentJob] : draftJobs),
                ).map((id) => (
                  <div key={id} hidden={id !== selectedJob}>
                    <Suspense fallback={loading}>
                      <Tailor
                        local={localMode}
                        navigate={navigate}
                        variantId={
                          selectedJob === id
                            ? (hash.get("variant") ?? undefined)
                            : undefined
                        }
                        buildControls={
                          view === "Tailor" &&
                          selectedJob === id && (
                            <>
                              {controls}
                              {!localMode && (
                                <BuildEstimate
                                  job={id}
                                  active={!building && !setup}
                                />
                              )}
                            </>
                          )
                        }
                        updateClaims={(changed) =>
                          setData(
                            (d) =>
                              d && {
                                ...d,
                                claims: [
                                  ...changed,
                                  ...(d.claims ?? []).filter(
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
                        data={ready}
                        job={id}
                        run={run}
                        active={
                          view === "Tailor" && id === selectedJob && !setup
                        }
                        jobs={() => navigate("/shortlist/" + id)}
                      />
                    </Suspense>
                  </div>
                ))}
            </div>
            {view === "Digest" && (
              <div className="stack">
                <ActionAgenda navigate={navigate} />
                <MorningDigest
                  openListing={(id) =>
                    navigate("/shortlist#listing=" + encodeURIComponent(id))
                  }
                  browse={browse}
                  configure={
                    localMode ? undefined : () => navigate("/settings/digest")
                  }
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
                {(data.claims?.length ?? data.summary?.claims) === 0 && (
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
                <Suspense fallback={loading}>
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
                                  {slot === "fast"
                                    ? "Fast model"
                                    : "Deep model"}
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
                </Suspense>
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
                  {usageFailed && (
                    <ErrorNotice message="Couldn’t load usage. Select Refresh to try again." />
                  )}
                  {!hasHistory && !usageFailed && loading}
                  {hasHistory && !usage?.recent_runs.length && (
                    <p>No provider requests yet.</p>
                  )}
                  {hasHistory &&
                    usage?.recent_runs.map((r) => (
                      <article className="card spread" key={r.id}>
                        <div>
                          <strong>{runLabel(r)}</strong> ·{" "}
                          {r.slot &&
                            (r.slot === "deep" ? "Deep · " : "Fast · ")}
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
  const [template, setTemplate] = useState<string>();
  const [failed, setFailed] = useState(false);
  const [pending, setPending] = useState(false);
  async function loadTemplate() {
    if (run.prompt_template || template || pending) return;
    setPending(true);
    setFailed(false);
    try {
      const result = await api<{ template: string }>(
        "/ops/llm-usage/" + encodeURIComponent(run.id) + "/prompt",
      );
      setTemplate(result.template);
    } catch {
      setFailed(true);
    } finally {
      setPending(false);
    }
  }
  if (!d && !run.prompt_version) return null;
  return (
    <div className="run-details">
      {d && (
        <>
          {d.usage_estimated && <p>Estimated usage</p>}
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
      {run.prompt_template || run.prompt_available ? (
        <details
          onToggle={(e) => {
            if (e.currentTarget.open) void loadTemplate();
          }}
        >
          <summary>View prompt · {run.prompt_version}</summary>
          <p>
            Base template only. Personal data, provider responses and repair
            messages are omitted.
          </p>
          {pending && loading}
          {failed && (
            <ErrorNotice message="Couldn’t load prompt.">
              <button className="secondary" onClick={loadTemplate}>
                Try again
              </button>
            </ErrorNotice>
          )}
          {(run.prompt_template || template) && (
            <pre>{run.prompt_template ?? template}</pre>
          )}
        </details>
      ) : (
        run.prompt_version && (
          <p>Prompt {run.prompt_version} · Template unavailable</p>
        )
      )}
    </div>
  );
}
