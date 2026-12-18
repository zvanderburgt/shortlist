import { useUnsaved } from "./hooks/useUnsaved";
import { DismissJob, FeedbackNote } from "./DismissJob";
import type { Navigate } from "./hooks/useNavigation";
import { JobDescription } from "./JobDescription";
import { Inbox } from "./Inbox";
import { useEffect, useRef, useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  Plus,
  ChevronDown,
  BriefcaseBusiness,
} from "lucide-react";
import { api, Data, Feedback, Job, JobDetail, readable, Run } from "./api";

type Warning = {
  warnings: string[];
  confirmation: string;
  stage: "preflight" | "extracted";
};

export function Jobs({
  active,
  path,
  discovery,
  navigate,
  data,
  patch,
  run,
  tailor,
}: {
  data: Data;
  active?: boolean;
  path: string;
  discovery: string;
  navigate: Navigate;
  patch: (p: Partial<Data>) => void;
  run: Run;
  tailor: (id: string) => void;
}) {
  const section = path.split("#")[0].split("/")[2] || "discovered";
  const adding = section === "add";
  const [dirty, markDirty] = useState(false);
  useUnsaved(dirty);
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
  const visible = data.jobs.filter(
    (j) =>
      ((j.application_state ?? "in_progress") === "in_progress") ===
      (section === "in_progress"),
  );
  const count = data.jobs.filter(
    (j) => (j.application_state ?? "in_progress") === "in_progress",
  ).length;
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
      navigate(state === "in_progress" ? "/jobs/in_progress" : "/jobs/archive");
    });
  }
  const dialog = useRef<HTMLDialogElement>(null);
  const [pending, confirm] = useState<
    Warning & {
      posting: object;
      form?: HTMLFormElement;
      build: boolean;
      origin: string;
    }
  >();
  useEffect(() => {
    const el = dialog.current;
    if (!active || pending?.origin !== path || !el || el.open) return;
    if (el.showModal) el.showModal();
    else el.open = true;
    return () => el.close?.();
  }, [pending, active, path]);
  function score(
    posting: object,
    form?: HTMLFormElement,
    confirmation?: string,
    build = false,
  ) {
    run("Scoring job", async () => {
      confirm(undefined);
      const result = await api<JobDetail | Warning>("/jobs/manual", {
        ...posting,
        confirmation,
      });
      if ("warnings" in result) {
        confirm({ ...result, posting, form, build, origin: path });
        return;
      }
      form?.reset();
      show(result);
      patch({ jobs: [result, ...data.jobs.filter((j) => j.id !== result.id)] });
      if (
        build &&
        (result.application_state ?? "in_progress") === "in_progress"
      )
        tailor(result.id);
      else navigate("/jobs/" + result.id);
    });
  }
  const prefs = data.profile.preferences;
  const b = job?.score.breakdown_json;
  return (
    <>
      {isDetail && !job && (
        <div className="stack">
          <p role="status">
            {failed
              ? "Couldn’t open this application. Return to Jobs and try again."
              : "Opening application…"}
          </p>
          <button
            className="secondary"
            onClick={() => navigate("/jobs/in_progress")}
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
                navigate(archive ? "/jobs/archive" : "/jobs/in_progress")
              }
            >
              <ArrowLeft size={16} />
              {archive ? "Archive" : "In progress"}
            </button>
            {archive ? (
              <button onClick={() => changeState(job.id, "in_progress")}>
                Reopen application
              </button>
            ) : (
              <div className="row">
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
                  Mark complete
                </button>
                <button onClick={() => tailor(job.id)}>
                  Review & tailor <ArrowRight size={16} />
                </button>
              </div>
            )}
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
              <strong className="score">
                {job.score.final_score ?? "Filtered"}
                {b.points && " / 100"}
              </strong>
            </div>
            {(job.package_built ||
              data.jobs.find((item) => item.id === job.id)?.package_built) && (
              <span className="tag">Package built</span>
            )}
            {archive && (
              <>
                <strong className="capitalize">{job.application_state}</strong>
                <FeedbackNote feedback={job.dismissal} />
              </>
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
            {b.points && (
              <>
                {Object.entries(b.points).map(([key, n]) => (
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
                <div className="columns">
                  {(["required", "preferred"] as const).map((k) => (
                    <div className="inset stack" key={k}>
                      <h3 className="capitalize">{k} skills</h3>
                      {Object.entries(b[k].matches).map(([skill, ids]) => (
                        <details key={skill}>
                          <summary>
                            {skill} · matched <ChevronDown size={16} />
                          </summary>
                          {ids.map((id) => (
                            <p key={id}>
                              {data.claims.find(
                                (c) => c.id === id && c.verified_by_user,
                              )?.claim_text ?? "Evidence unavailable"}{" "}
                              · {id}
                            </p>
                          ))}
                        </details>
                      ))}
                      {!Object.keys(b[k].matches).length && (
                        <p>No confirmed matches</p>
                      )}
                      <div>Gaps · {b[k].gaps.join(", ") || "None listed"}</div>
                    </div>
                  ))}
                </div>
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
                <p>Role fit · {b.role}</p>
                <div className="row">
                  {Object.entries(b.practical).map(([k, v]) => (
                    <span className="tag" key={k}>
                      {readable(k)} ·{" "}
                      {v === null ? "unknown" : v ? "match" : "gap"}
                    </span>
                  ))}
                </div>
                <p>
                  Unknown factors get half credit. Required and preferred skills
                  account for up to 66.67 points.
                </p>
              </>
            )}
            {b.unknowns.length > 0 && (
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
        <div className="spread">
          <div className="section-switch" role="group" aria-label="Job lists">
            {(["discovered", "in_progress", "archive"] as const).map(
              (key, i) => (
                <button
                  key={key}
                  aria-pressed={
                    !adding && (key === "discovered" ? inbox : section === key)
                  }
                  onClick={() =>
                    navigate(key === "discovered" ? discovery : "/jobs/" + key)
                  }
                >
                  {["Discovery", "In progress", "Archive"][i]}
                  {key === "in_progress" && <span>{count}</span>}
                </button>
              ),
            )}
          </div>
          <button
            className="secondary"
            onClick={() => navigate(adding ? discovery : "/jobs/add")}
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
                    pending.build,
                  )
                }
              >
                Score anyway
              </button>
            </div>
          </dialog>
        )}
        <div hidden={!inbox}>
          <Inbox
            active={!!active && inbox}
            query={discovery.split("#")[1] ?? ""}
            updateQuery={(query) =>
              navigate("/jobs" + (query ? "#" + query : ""), true)
            }
            build={(posting) => score(posting, undefined, undefined, true)}
            openRanked={(id) => navigate("/jobs/" + id)}
            score={(posting) => score(posting)}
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
          <form
            hidden={!adding}
            onChange={() => markDirty(true)}
            onReset={() => markDirty(false)}
            className="card stack"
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
            {prefs.hometown && prefs.commute_radius && (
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
          {!adding && !inbox && !isDetail && !visible.length && (
            <div className="card empty-state">
              {section === "archive"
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
                onClick={() => navigate("/jobs/" + item.id)}
              >
                <BriefcaseBusiness size={20} />
                <span>
                  <strong>{item.title}</strong>
                  {section === "archive" && (
                    <span className="tag capitalize">
                      {item.application_state}
                    </span>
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
                <span className="score">
                  {item.score.final_score ?? "Filtered"}
                </span>
                <ArrowRight size={17} aria-hidden="true" />
              </button>
            ))}
        </div>
      </div>
    </>
  );
}
