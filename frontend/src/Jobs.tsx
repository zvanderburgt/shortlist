import { BuildDisclosure } from "./ResumeBuild";
import { useUnsaved } from "./hooks/useUnsaved";
import { DismissJob, FeedbackNote } from "./DismissJob";
import type { Navigate } from "./hooks/useNavigation";
import { JobReadiness } from "./JobReadiness";
import {
  FeedbackReport,
  HistoryEditor,
  latestMilestone,
  type ApplicationDraft,
} from "./Outcomes";
import { JobDescription } from "./JobDescription";
import { Evidence, Rating } from "./Assessment";
import { Inbox } from "./Inbox";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  Plus,
  ChevronDown,
  BriefcaseBusiness,
} from "lucide-react";
import { api, Data, Feedback, Job, JobDetail, readable, Run } from "./api";

const pageSize = 20;
type JobPage = { items: Job[]; total: number; in_progress: number };

type Warning = {
  warnings: string[];
  confirmation: string;
  stage: "preflight" | "extracted";
};

export function Jobs({
  active,
  local = false,
  path,
  discovery,
  navigate,
  data,
  patch,
  run,
  buildResume,
}: {
  data: Partial<Data> & Pick<Data, "jobs">;
  active?: boolean;
  local?: boolean;
  path: string;
  discovery: string;
  navigate: Navigate;
  patch: (p: Partial<Data>) => void;
  run: Run;
  buildResume: (id: string) => Promise<void>;
}) {
  const route = path.split("#")[0].split("/")[2] || "discovered";
  const section = local && route === "add" ? "in_progress" : route;
  const adding = section === "add";
  const [dirty, markDirty] = useState(false);
  const [drafts, keepDrafts] = useState<Record<string, ApplicationDraft>>({});
  useUnsaved(dirty || Object.keys(drafts).length > 0);
  const inbox = section === "discovered";
  const [detail, show] = useState<JobDetail>();
  const job = detail?.id === section ? detail : undefined;
  const isDetail = !["discovered", "in_progress", "archive", "add"].includes(
    section,
  );
  const known = data.jobs.some((j) => j.id === section);
  const archive = (job?.application_state ?? "in_progress") !== "in_progress";
  const [failed, fail] = useState(false);
  useEffect(() => {
    if (!active || !isDetail || job) return;
    const controller = new AbortController();
    fail(false);
    api<JobDetail>(
      "/jobs/" + encodeURIComponent(section),
      undefined,
      "GET",
      controller.signal,
    )
      .then((value) => {
        if (controller.signal.aborted) return;
        show(value);
        if (!known) patch({ jobs: [value, ...data.jobs] });
      })
      .catch(() => {
        if (!controller.signal.aborted) fail(true);
      });
    return () => controller.abort();
  }, [section, active, job, isDetail, known]);
  const [query, search] = useState("");
  const [status, filter] = useState("all");
  const [sort, order] = useState("original");
  const filtering = !!query || status !== "all" || sort !== "original";
  const list = section === "in_progress" || section === "archive";
  const [position, setPosition] = useState({ section, offset: 0 });
  const offset = section === position.section ? position.offset : 0;
  function page(offset: number) {
    setPosition({ section, offset });
  }
  const [result, setResult] = useState<JobPage>();
  const [loadFailed, setLoadFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  const [count, setCount] = useState<number>();
  useEffect(() => {
    if (!active || isDetail) return;
    const controller = new AbortController();
    const { signal } = controller;
    setLoadFailed(false);
    setResult(undefined);
    const params = new URLSearchParams({
      view: section === "archive" ? "archive" : "in_progress",
      offset: String(offset),
      limit: String(list ? pageSize : 0),
    });
    if (list) {
      if (query.trim()) params.set("search", query.trim());
      if (status !== "all") params.set("status", status);
      if (sort !== "original") params.set("sort", sort);
    }
    function load() {
      void api<JobPage>("/jobs/page?" + params, undefined, "GET", signal)
        .then((value) => {
          if (signal.aborted) return;
          setCount(value.in_progress);
          if (offset > 0 && offset >= value.total) {
            page(Math.max(0, Math.ceil(value.total / pageSize) - 1) * pageSize);
          } else setResult(value);
        })
        .catch(() => {
          if (!signal.aborted) setLoadFailed(true);
        });
    }
    const timer = list && query ? window.setTimeout(load, 200) : undefined;
    if (timer === undefined) load();
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [section, active, isDetail, list, offset, query, sort, status, retry]);
  const visible = result?.items ?? [];
  function changeState(
    id: string,
    state: Job["application_state"],
    dismissal?: Feedback,
    finish?: (saved: boolean) => void,
  ) {
    run("Updating application", async () => {
      const saved = await api<Job>(
        "/jobs/" + id + "/application",
        { state, dismissal },
        "PUT",
      ).catch((e) => {
        finish?.(false);
        throw e;
      });
      finish?.(true);
      patch({ jobs: data.jobs.map((j) => (j.id === id ? saved : j)) });
      show(undefined);
      navigate(
        state === "in_progress"
          ? "/shortlist/in_progress"
          : "/shortlist/archive",
      );
    });
  }
  const dialog = useRef<HTMLDialogElement>(null);
  const [pending, confirm] = useState<
    Warning & {
      posting: object;
      form?: HTMLFormElement;
      intent: "score" | "build";
      origin: string;
    }
  >();
  useEffect(() => {
    const el = dialog.current;
    if (!active || pending?.origin !== path) {
      if (pending?.intent === "build") confirm(undefined);
      return;
    }
    if (!el || el.open) return;
    if (el.showModal) el.showModal();
    else el.open = true;
    return () => el.close?.();
  }, [pending, active, path]);
  const scoring = useRef<AbortController | null>(null);
  useLayoutEffect(() => {
    return () => scoring.current?.abort();
  }, [active, path]);
  function score(
    posting: object,
    form?: HTMLFormElement,
    confirmation?: string,
    intent: "score" | "build" = "score",
  ) {
    run("Scoring job", async () => {
      confirm(undefined);
      const controller = new AbortController();
      if (intent === "build") scoring.current = controller;
      let result: JobDetail | Warning;
      try {
        result = await api<JobDetail | Warning>(
          "/jobs/manual",
          {
            ...posting,
            confirmation,
          },
          "POST",
          controller.signal,
        );
      } catch (error) {
        if (controller.signal.aborted) return;
        throw error;
      }
      if (controller.signal.aborted) return;
      if ("warnings" in result) {
        confirm({ ...result, posting, form, intent, origin: path });
        return;
      }
      form?.reset();
      show(result);
      patch({ jobs: [result, ...data.jobs.filter((j) => j.id !== result.id)] });
      if (
        intent === "build" &&
        (result.application_state ?? "in_progress") === "in_progress"
      )
        await buildResume(result.id);
      else navigate("/shortlist/" + result.id);
    });
  }
  const prefs = data.profile?.preferences;
  const b = job?.score.breakdown_json;
  const packageBuilt =
    job &&
    (job.package_built ||
      data.jobs.find((item) => item.id === job.id)?.package_built);
  return (
    <>
      {isDetail && !job && (
        <div className="stack">
          <p role="status">
            {failed
              ? "Couldn’t open this application. Return to Shortlist and try again."
              : "Opening application…"}
          </p>
          <button
            className="secondary"
            onClick={() => navigate("/shortlist/in_progress")}
          >
            Back to jobs
          </button>
        </div>
      )}
      {job && b && (
        <div className="stack">
          <div className="spread">
            <button
              className="ghost"
              onClick={() =>
                navigate(
                  archive ? "/shortlist/archive" : "/shortlist/in_progress",
                )
              }
            >
              <ArrowLeft size={16} />
              {archive ? "Archive" : "In progress"}
            </button>
            <div className="row">
              <button
                className="secondary"
                onClick={() => navigate("/shortlist/" + job.id + "/tailor")}
              >
                Resume history
              </button>
              {archive ? (
                <button onClick={() => changeState(job.id, "in_progress")}>
                  Reopen application
                </button>
              ) : (
                <>
                  <DismissJob
                    title={job.title}
                    active={!!active}
                    dismiss={(feedback, finish) =>
                      changeState(job.id, "dismissed", feedback, finish)
                    }
                  />
                  <button
                    className="secondary"
                    onClick={() => changeState(job.id, "completed")}
                  >
                    Archive application
                  </button>
                  {!local && (
                    <>
                      <button
                        onClick={() =>
                          run("Building resume", () => buildResume(job.id))
                        }
                      >
                        Build resume <ArrowRight size={16} />
                      </button>
                      <BuildDisclosure />
                    </>
                  )}
                </>
              )}
            </div>
          </div>
          <section className="card stack">
            <div className="spread">
              <div>
                <h2>{job.title}</h2>
                <p>
                  {[job.company, job.location_raw, job.work_mode]
                    .filter(Boolean)
                    .join(" · ")}
                </p>
              </div>
              <Rating assessment={b} fit={job.score.final_score} />
            </div>
            {job.source_url && /^https?:\/\//i.test(job.source_url) && (
              <a
                href={job.source_url}
                target="_blank"
                rel="noopener noreferrer"
              >
                Open original posting ↗
              </a>
            )}
            {packageBuilt && <span className="tag">Package built</span>}
            {archive && (
              <>
                <strong className="capitalize">{job.application_state}</strong>
                <FeedbackNote feedback={job.dismissal} />
              </>
            )}
            <HistoryEditor
              key={job.id}
              job={{ ...job, package_built: packageBuilt }}
              run={run}
              navigate={navigate}
              fragment={active ? path.split("#")[1] : undefined}
              draft={drafts[job.id]}
              retain={(draft) =>
                keepDrafts((previous) => {
                  const next = { ...previous };
                  if (draft) next[job.id] = draft;
                  else delete next[job.id];
                  return next;
                })
              }
              saved={(saved) => {
                patch({
                  jobs: data.jobs.map((j) => (j.id === job.id ? saved : j)),
                });
                show((current) =>
                  current?.id === job.id ? { ...current, ...saved } : current,
                );
              }}
            />
            {data.profile && (
              <JobReadiness
                job={job}
                local={local}
                navigate={navigate}
                claims={data.claims ?? []}
                active={!!active}
                profileVersion={data.profile.version}
              />
            )}
            <p>Profile v{job.score.profile_version} · Saved at intake</p>
            {b.preflight?.outcome === "overridden" && (
              <p className="warning">
                Scored with your approval ·{" "}
                {b.preflight.acknowledged.map(readable).join(", ")}
              </p>
            )}
            {b.filter_reasons.length > 0 && (
              <div className="warning">
                Filtered out · {b.filter_reasons.map(readable).join(", ")}
              </div>
            )}
            {(b.points || b.qualification !== undefined) && (
              <>
                <Evidence
                  assessment={b}
                  claims={data.claims ?? []}
                  navigate={navigate}
                />
                {b.qualification === undefined &&
                  Object.entries(b.points ?? {}).map(([key, n]) => (
                    <div key={key}>
                      <div className="spread">
                        <strong className="capitalize">{key}</strong>
                        {n} / {b.weights[key]}
                      </div>
                      <progress
                        aria-label={key + " points"}
                        value={n}
                        max={b.weights[key]}
                      />
                    </div>
                  ))}
                {b.commute && (
                  <div className="info">
                    <strong>Commute from {b.commute.from}</strong>
                    <p>
                      {b.commute.estimate === null
                        ? "Unknown · neutral"
                        : b.commute.estimate +
                          " " +
                          b.commute.unit +
                          " · " +
                          readable(b.commute.source)}{" "}
                      · Target {b.commute.target} {b.commute.unit}
                    </p>
                    {b.commute.source === "rough_drive" && (
                      <p>
                        {b.commute.straight_line_km} km between city centres.
                        Rough estimate only, without traffic or live routes.
                      </p>
                    )}
                    {b.commute.credit !== null && (
                      <small>
                        {Math.round(100 * b.commute.credit)}% commute credit ·
                        soft preference
                      </small>
                    )}
                  </div>
                )}
              </>
            )}
            {!b.points &&
              b.qualification === undefined &&
              !!b.unknowns?.length && (
                <small>Unknown · {b.unknowns.map(readable).join(", ")}</small>
              )}
            <details>
              <summary>
                Posting and extracted facts <ChevronDown size={16} />
              </summary>
              <dl className="job-facts">
                {Object.entries(job.extracted_json)
                  .filter(
                    ([, v]) => v != null && (!Array.isArray(v) || v.length),
                  )
                  .map(([key, value]) => (
                    <div key={key}>
                      <dt>{readable(key)}</dt>
                      <dd>
                        {Array.isArray(value)
                          ? value.join(", ")
                          : typeof value === "boolean"
                            ? value
                              ? "Yes"
                              : "No"
                            : String(value)}
                      </dd>
                    </div>
                  ))}
              </dl>
              <JobDescription text={job.description_plain} />
              {job.source_url && <p>Reference · {job.source_url}</p>}
            </details>
          </section>
        </div>
      )}
      <div className="stack" hidden={isDetail}>
        <div className="spread job-navigation">
          <div className="section-switch" role="group" aria-label="Job lists">
            {(["discovered", "in_progress", "archive"] as const).map(
              (key, i) => (
                <button
                  key={key}
                  aria-pressed={
                    !adding && (key === "discovered" ? inbox : section === key)
                  }
                  onClick={() =>
                    navigate(
                      key === "discovered" ? discovery : "/shortlist/" + key,
                    )
                  }
                >
                  {["Discovery", "In progress", "Archive"][i]}
                  {key === "in_progress" && <span>{count}</span>}
                </button>
              ),
            )}
          </div>
          {!local && (
            <button
              className="secondary"
              onClick={() => navigate(adding ? discovery : "/shortlist/add")}
            >
              {adding ? (
                "Back to list"
              ) : (
                <>
                  <Plus size={16} />
                  Add job
                </>
              )}
            </button>
          )}
        </div>
        {pending && (
          <dialog
            className="card"
            ref={dialog}
            aria-labelledby="score-review"
            onCancel={() => confirm(undefined)}
          >
            <h2 id="score-review">Review scoring warnings</h2>
            <p>
              {pending.stage === "preflight"
                ? "Review these warnings before saving. A new extraction may use Fast tokens."
                : "Fast found an additional conflict. Confirm to reuse this extraction and save the score."}
            </p>
            <ul>
              {pending.warnings.map((w) => (
                <li key={w}>{readable(w)}</li>
              ))}
            </ul>
            {pending.intent === "build" && <BuildDisclosure scoring />}
            <div className="end">
              <button className="ghost" onClick={() => confirm(undefined)}>
                Cancel
              </button>
              <button
                onClick={() =>
                  score(
                    pending.posting,
                    pending.form,
                    pending.confirmation,
                    pending.intent,
                  )
                }
              >
                {pending.intent === "build"
                  ? "Score and build resume"
                  : "Score anyway"}
              </button>
            </div>
          </dialog>
        )}
        <div hidden={!inbox}>
          <Inbox
            claims={data.claims ?? []}
            navigate={navigate}
            active={!!active && inbox}
            query={discovery.split("#")[1] ?? ""}
            updateQuery={(query) =>
              navigate("/shortlist" + (query ? "#" + query : ""), true)
            }
            build={
              local
                ? undefined
                : (posting) => score(posting, undefined, undefined, "build")
            }
            openRanked={(id) => navigate("/shortlist/" + id)}
            score={local ? undefined : (posting) => score(posting)}
          />
        </div>
        <div className="stack" hidden={inbox && !adding}>
          <h2>
            {adding
              ? "Add a job"
              : section === "archive"
                ? "Archived applications"
                : "Applications in progress"}
          </h2>
          {!adding && !inbox && !isDetail && (
            <>
              {(filtering || !!result?.total) && (
                <div className="row">
                  <label className="grow">
                    Search applications
                    <input
                      type="search"
                      maxLength={300}
                      value={query}
                      placeholder="Job title or company"
                      onChange={(event) => {
                        page(0);
                        search(event.target.value);
                      }}
                    />
                  </label>
                  <label>
                    Application status
                    <select
                      value={status}
                      onChange={(event) => {
                        page(0);
                        filter(event.target.value);
                      }}
                    >
                      <option value="all">All stages</option>
                      <option value="unapplied">No application date</option>
                      <option value="applied">Applied</option>
                      <option value="awaiting">Awaiting reply</option>
                    </select>
                  </label>
                  <label>
                    Sort applications
                    <select
                      value={sort}
                      onChange={(event) => {
                        page(0);
                        order(event.target.value);
                      }}
                    >
                      <option value="original">Original order</option>
                      <option value="recent">Recent activity</option>
                      <option value="due">Due date</option>
                    </select>
                  </label>
                  {filtering && (
                    <button
                      className="ghost"
                      onClick={() => {
                        page(0);
                        search("");
                        filter("all");
                        order("original");
                      }}
                    >
                      Clear filters
                    </button>
                  )}
                </div>
              )}
              <FeedbackReport run={run} navigate={navigate} />
            </>
          )}
          <form
            hidden={!adding}
            onChange={() => markDirty(true)}
            onReset={() => markDirty(false)}
            className="card stack add-job-form"
            onSubmit={(e) => {
              e.preventDefault();
              const form = e.currentTarget;
              const fields = Object.fromEntries(new FormData(form));
              score(
                {
                  ...fields,
                  ...(fields.commute_minutes === ""
                    ? { commute_minutes: undefined }
                    : {}),
                  ...(fields.commute_km === ""
                    ? { commute_km: undefined }
                    : {}),
                  url: fields.url || null,
                },
                form,
              );
            }}
          >
            <div className="columns">
              <label>
                Job title
                <input name="title" required maxLength={300} />
              </label>
              <label>
                Company
                <input name="company" required maxLength={255} />
              </label>
            </div>
            <label>
              Posting URL (optional)
              <input
                name="url"
                type="url"
                placeholder="https://…"
                pattern="https?://.+"
              />
              <small>Stored as a reference. Shortlist never fetches it.</small>
            </label>
            {prefs?.hometown && prefs.commute_radius && (
              <label>
                One-way commute override ({prefs.commute_unit})
                <input
                  type="number"
                  min="0"
                  max="10000"
                  step="any"
                  name={"commute_" + prefs.commute_unit}
                  placeholder="Use offline estimate"
                />
                <small>
                  From {prefs.hometown}. Used locally for this new posting only.
                  Remote roles skip commute scoring.
                </small>
              </label>
            )}
            <label>
              Job description
              <textarea
                required
                rows={9}
                name="description"
                maxLength={50000}
                placeholder="Paste the complete posting…"
              />
            </label>
            <p>
              Remove personal details. Scoring may send the title, company and
              description to the fast model. Duplicate postings reuse the first
              score.
            </p>
            <div className="end">
              <button>
                Score job <ArrowRight size={16} />
              </button>
            </div>
          </form>
          {list && loadFailed && (
            <div role="alert" className="card spread">
              Couldn’t load applications.
              <button
                className="secondary"
                onClick={() => setRetry((n) => n + 1)}
              >
                Try again
              </button>
            </div>
          )}
          {list && !loadFailed && !result && (
            <p role="status">Loading applications…</p>
          )}
          {list && result && !visible.length && (
            <div className="card empty-state">
              {filtering
                ? "No applications match these filters."
                : section === "archive"
                  ? "Completed and dismissed applications will appear here."
                  : "Choose a discovered job or add a posting to start an application."}
            </div>
          )}
          {!adding &&
            !inbox &&
            !isDetail &&
            visible.map((item) => (
              <button
                className="card job"
                key={item.id}
                onClick={() => navigate("/shortlist/" + item.id)}
              >
                <BriefcaseBusiness size={20} />
                <span>
                  <strong>{item.title}</strong>
                  {section === "archive" && (
                    <span className="tag capitalize">
                      {item.application_state}
                    </span>
                  )}
                  {latestMilestone(item) && (
                    <span className="tag">{latestMilestone(item)}</span>
                  )}
                  {drafts[item.id] && (
                    <span className="tag">Unsaved changes</span>
                  )}
                  {item.next_action && (
                    <small>
                      {item.next_action.title} · {item.next_action.due}
                    </small>
                  )}
                  {item.package_built && (
                    <span className="tag">Package built</span>
                  )}
                  <small>
                    {[item.company, item.location_raw, item.work_mode]
                      .filter(Boolean)
                      .join(" · ")}
                  </small>
                </span>
                <Rating
                  assessment={item.score.breakdown_json}
                  fit={item.score.final_score}
                />
                <ArrowRight size={17} aria-hidden="true" />
              </button>
            ))}
          {list && result && result.total > pageSize && (
            <div className="row">
              <button
                className="secondary"
                disabled={!offset}
                onClick={() => page(offset - pageSize)}
              >
                Previous
              </button>
              <span role="status">
                Page {offset / pageSize + 1} of{" "}
                {Math.ceil(result.total / pageSize)}
              </span>
              <button
                className="secondary"
                disabled={offset + pageSize >= result.total}
                onClick={() => page(offset + pageSize)}
              >
                Next
              </button>
            </div>
          )}
        </div>
      </div>
    </>
  );
}
