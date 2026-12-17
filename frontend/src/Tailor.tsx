import { useEffect, useRef, useState } from "react";
import { ArrowRight, Download, Printer, ShieldAlert } from "lucide-react";
import {
  api,
  ApiError,
  Data,
  date,
  docName,
  readable,
  Run,
  Summary,
  Variant,
} from "./api";

function Export({ variant }: { variant: Variant }) {
  const frame = useRef<HTMLIFrameElement>(null);
  const [ready, setReady] = useState(false);
  function download() {
    const url = URL.createObjectURL(
      new Blob([variant.rendered_markdown!], {
        type: "text/markdown;charset=utf-8",
      }),
    );
    const link = document.createElement("a");
    link.href = url;
    link.download = "resume-v" + variant.version_num + ".md";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
  }
  return (
    <div className="stack">
      <div className="spread">
        <button className="secondary" onClick={download}>
          <Download size={16} />
          Download Markdown
        </button>
        <button
          disabled={!ready}
          onClick={() => frame.current?.contentWindow?.print()}
        >
          <Printer size={16} />
          Print to PDF
        </button>
      </div>
      <p>
        Choose Save as PDF in the browser print dialog. Only the approved resume
        will print.
      </p>
      <iframe
        title="ATS resume preview"
        ref={frame}
        sandbox="allow-same-origin allow-modals"
        onLoad={() => setReady(true)}
        srcDoc={`<!doctype html><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">${variant.rendered_html?.replace(/<!doctype html>/i, "")}`}
      />
    </div>
  );
}

export function Tailor({
  data,
  job,
  choose,
  run,
  active,
  jobs,
  markBuilt,
}: {
  markBuilt: (id: string) => void;
  data: Data;
  job: string;
  choose: (id: string) => void;
  run: Run;
  active: boolean;
  jobs: () => void;
}) {
  const [history, setHistory] = useState<Summary[]>([]),
    [variant, setVariant] = useState<Variant>();
  const [ids, select] = useState<string[]>([]),
    [contact, setContact] = useState(""),
    [stale, setStale] = useState(false);
  function open(v?: Variant) {
    setVariant(v);
    select([]);
    setStale(false);
    setContact("");
  }
  useEffect(() => {
    if (!active || !job) return;
    let live = true;
    if (job !== variant?.job_id) {
      open();
      setHistory([]);
    }
    run("Loading variants", async () => {
      const list = await api<Summary[]>("/jobs/" + job + "/variants");
      if (live) setHistory(list);
    });
    return () => {
      live = false;
    };
  }, [active, job]);
  function store(v: Variant) {
    markBuilt(v.job_id);
    open(v);
    setHistory((list) => [v, ...list]);
    window.scrollTo(0, 0);
  }
  const verified = data.claims.filter((c) => c.verified_by_user).length;
  return (
    <div className="stack">
      {!data.jobs.length ? (
        <div className="card stack">
          <h2>Start with a job</h2>
          <p>Choose a posting to tailor a resume using confirmed experience.</p>
          <div>
            <button onClick={jobs}>
              Go to jobs <ArrowRight size={16} />
            </button>
          </div>
        </div>
      ) : (
        <>
          <section className="card stack">
            <label>
              Target job
              <select
                value={job}
                onChange={(e) => {
                  open();
                  setHistory([]);
                  choose(e.target.value);
                }}
              >
                <option value="">Choose a job</option>
                {data.jobs.map((j) => (
                  <option key={j.id} value={j.id}>
                    {j.title} · {j.company}
                  </option>
                ))}
              </select>
            </label>
            {job && (
              <>
                <p>
                  {verified
                    ? "Send the posting and confirmed profile details without contact information to the deep model for a new draft. Review each change before exporting."
                    : "Confirm a detail in My Profile before generating a draft."}
                </p>
                <div className="spread">
                  <button
                    disabled={!verified}
                    onClick={() =>
                      run("Tailoring resume", async () =>
                        store(
                          await api<Variant>("/jobs/" + job + "/tailor", {}),
                        ),
                      )
                    }
                  >
                    Generate draft <ArrowRight size={16} />
                  </button>
                  <label>
                    Variant history
                    <select
                      value={variant?.id || ""}
                      onChange={(e) => {
                        const id = e.target.value;
                        if (!id) open();
                        else
                          run("Opening variant", async () =>
                            open(await api<Variant>("/variants/" + id)),
                          );
                      }}
                    >
                      <option value="">
                        {history.length ? "Choose version" : "No versions yet"}
                      </option>
                      {history.map((v) => (
                        <option key={v.id} value={v.id}>
                          v{v.version_num} · {v.kind} · {date(v.created_at)}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
              </>
            )}
          </section>
          {variant && (
            <>
              <h2>
                {variant.kind === "draft" ? "Review suggestions" : "ATS export"}{" "}
                · v{variant.version_num}
              </h2>
              <p>
                Profile v{variant.profile_version} · {date(variant.created_at)}
              </p>
              {variant.kind === "export" ? (
                <Export key={variant.id} variant={variant} />
              ) : (
                <>
                  {variant.gap_flags_json.length > 0 && (
                    <div className="warning">
                      <strong>Gaps to review</strong>
                      {variant.gap_flags_json.map((g, i) => (
                        <div key={i}>{readable(g)}</div>
                      ))}
                    </div>
                  )}
                  {variant.validation_report_json.bullets.map((b) => (
                    <article className="card stack" key={b.id}>
                      <div className="spread">
                        <h3>
                          {b.id === "summary" ? "Summary · " : ""}
                          {b.employer_or_context}
                        </h3>
                        <span className="tag">{b.id}</span>
                      </div>
                      <div className="columns">
                        <div>
                          <span className="eyebrow">Original evidence</span>
                          {b.originals.map((c, i) => (
                            <div key={i}>
                              {c.claim_text}
                              <small className="block">
                                {c.employer_or_context} · {c.id}
                              </small>
                            </div>
                          ))}
                          {!b.originals.length && <p>No confirmed source</p>}
                        </div>
                        <div>
                          <span className="eyebrow">Proposed</span>
                          <div>{b.proposed_text}</div>
                        </div>
                      </div>
                      {!b.eligible && (
                        <div className="row warning">
                          <ShieldAlert size={18} />
                          Blocked · {b.issues.map(readable).join(", ")}
                        </div>
                      )}
                      <label className="check">
                        <input
                          type="checkbox"
                          disabled={!b.eligible || stale}
                          checked={ids.includes(b.id)}
                          onChange={(e) =>
                            select(
                              e.target.checked
                                ? [...ids, b.id]
                                : ids.filter((id) => id !== b.id),
                            )
                          }
                        />
                        Approve {b.id} for export
                      </label>
                    </article>
                  ))}
                  {stale ? (
                    <div className="warning">
                      Evidence has changed. Review your experience and generate
                      a new draft.
                    </div>
                  ) : (
                    <div className="card stack">
                      <label>
                        Local contact header
                        <select
                          value={contact}
                          onChange={(e) => setContact(e.target.value)}
                        >
                          <option value="">No contact details</option>
                          {data.docs.map((d) => (
                            <option
                              key={d.source_doc_id}
                              value={d.source_doc_id}
                            >
                              {docName(d)}
                            </option>
                          ))}
                        </select>
                      </label>
                      <div className="spread">
                        <p>
                          {ids.length} selected · Only approved text will
                          appear.
                        </p>
                        <button
                          disabled={!ids.length}
                          onClick={() =>
                            run("Checking evidence", async () => {
                              try {
                                store(
                                  await api<Variant>(
                                    "/variants/" + variant.id + "/render",
                                    {
                                      approved_bullet_ids: ids,
                                      contact_source_doc_id: contact || null,
                                    },
                                  ),
                                );
                              } catch (e) {
                                if (e instanceof ApiError && e.status === 409) {
                                  select([]);
                                  setStale(true);
                                }
                                throw e;
                              }
                            })
                          }
                        >
                          Create export <ArrowRight size={16} />
                        </button>
                      </div>
                    </div>
                  )}
                </>
              )}
            </>
          )}
        </>
      )}
    </div>
  );
}
