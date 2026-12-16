import { MorningDigest } from "./Digest";
import { Inbox } from "./Inbox";
import { useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  Plus,
  ChevronDown,
  BriefcaseBusiness,
} from "lucide-react";
import { api, Data, Job, JobDetail, readable, Run } from "./api";

export function Jobs({
  active,
  data,
  patch,
  run,
  tailor,
}: {
  data: Data;
  active?: boolean;
  patch: (p: Partial<Data>) => void;
  run: Run;
  tailor: (id: string) => void;
}) {
  const [adding, add] = useState(!data.jobs.length),
    [job, show] = useState<JobDetail>();
  const [inbox, toggleInbox] = useState(false);
  const prefs = data.profile.preferences;
  const b = job?.score.breakdown_json;
  function open(detail?: JobDetail) {
    show(detail);
    toggleInbox(false);
    add(false);
    window.scrollTo(0, 0);
  }
  if (job && b)
    return (
      <div className="stack">
        <div className="spread">
          <button className="ghost" onClick={() => open()}>
            <ArrowLeft size={16} />
            Ranked jobs
          </button>
          <button onClick={() => tailor(job.id)}>
            Review & tailor <ArrowRight size={16} />
          </button>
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
          <p>Profile v{job.score.profile_version} · Saved at intake</p>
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
                Unknown factors get half credit. With embeddings off, points are
                shared proportionally across the four categories.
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
            <p>{job.description_plain}</p>
            {Object.entries(job.extracted_json)
              .filter(([, v]) => v !== null)
              .map(([key, value]) => (
                <div key={key}>
                  {readable(key)} ·{" "}
                  {Array.isArray(value) ? value.join(", ") : String(value)}
                </div>
              ))}
            {job.source_url && <p>Reference · {job.source_url}</p>}
          </details>
        </section>
      </div>
    );

  return (
    <div className="stack">
      <div className="row">
        <button
          className="secondary"
          aria-expanded={inbox}
          onClick={() => toggleInbox(!inbox)}
        >
          {inbox ? "Back to my jobs" : "Discovered jobs"}
        </button>
      </div>
      {active && !inbox && <MorningDigest browse={() => toggleInbox(true)} />}
      {inbox && (
        <Inbox
          openRanked={(id) =>
            run("Opening job", async () =>
              open(await api<JobDetail>("/jobs/" + id)),
            )
          }
          score={(posting) =>
            run("Scoring job", async () => {
              const result = await api<JobDetail>("/jobs/manual", posting);
              open(result);
              patch({ jobs: await api<Job[]>("/jobs") });
            })
          }
        />
      )}
      <div className="stack" hidden={inbox}>
        <div className="spread">
          <h2>{adding ? "Add a job" : "Ranked jobs · " + data.jobs.length}</h2>
          <button className="secondary" onClick={() => add(!adding)}>
            {adding ? (
              "View list"
            ) : (
              <>
                <Plus size={16} />
                Add job
              </>
            )}
          </button>
        </div>
        <form
          hidden={!adding}
          className="card stack"
          onSubmit={(e) => {
            e.preventDefault();
            const form = e.currentTarget;
            const fields = Object.fromEntries(new FormData(form));
            run("Scoring job", async () => {
              const result = await api<JobDetail>("/jobs/manual", {
                ...fields,
                ...(fields.commute_minutes === ""
                  ? { commute_minutes: undefined }
                  : {}),
                ...(fields.commute_km === "" ? { commute_km: undefined } : {}),
                url: fields.url || null,
              });
              form.reset();
              open(result);
              patch({ jobs: await api<Job[]>("/jobs") });
            });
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
        {!adding && !data.jobs.length && (
          <div className="card">
            No jobs yet. Add a posting to see how it matches your confirmed
            experience.
          </div>
        )}
        {!adding &&
          data.jobs.map((item) => (
            <button
              className="card job"
              key={item.id}
              onClick={() =>
                run("Opening job", async () =>
                  open(await api<JobDetail>("/jobs/" + item.id)),
                )
              }
            >
              <BriefcaseBusiness size={20} />
              <span>
                <strong>{item.title}</strong>
                <small>
                  {[item.company, item.location_raw, item.work_mode]
                    .filter(Boolean)
                    .join(" · ")}
                </small>
              </span>
              <span className="score">
                {item.score.final_score ?? "Filtered"}
              </span>
              <ArrowRight size={17} />
            </button>
          ))}
      </div>
    </div>
  );
}
