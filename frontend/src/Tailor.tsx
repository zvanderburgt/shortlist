import { useEffect, useRef, useState } from "react";
import { useUnsaved } from "./hooks/useUnsaved";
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
  run,
  active,
  jobs,
  markBuilt,
  retainDraft,
}: {
  retainDraft: (id: string, dirty: boolean) => void;
  markBuilt: (id: string) => void;
  data: Data;
  job: string;
  run: Run;
  active: boolean;
  jobs: () => void;
}) {
  const [historyState, setHistoryState] = useState<
    "loading" | "ready" | "failed"
  >("loading");
  const [attempt, retry] = useState(0);
  const approvals = useRef<HTMLDivElement>(null);
  const [history, setHistory] = useState<Summary[]>([]),
    [variant, setVariant] = useState<Variant>();
  const [ids, select] = useState<string[]>([]),
    [contact, setContact] = useState(""),
    [stale, setStale] = useState(false);
  const dirty = !!ids.length || !!contact;
  useUnsaved(dirty);
  useEffect(() => retainDraft(job, dirty), [retainDraft, job, dirty]);
  function open(v?: Variant) {
    setVariant(v);
    select([]);
    setStale(false);
    setContact("");
  }
  useEffect(() => {
    if (!active || !job) return;
    const controller = new AbortController();
    setHistoryState("loading");
    if (job !== variant?.job_id) {
      open();
      setHistory([]);
    }
    api<Summary[]>(
      "/jobs/" + job + "/variants",
      undefined,
      "GET",
      controller.signal,
    )
      .then((list) => {
        if (!controller.signal.aborted) {
          setHistory(list);
          setHistoryState("ready");
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) setHistoryState("failed");
      });
    return () => controller.abort();
  }, [active, job, attempt]);
  function canReplace() {
    return (
      (!ids.length && !contact) ||
      window.confirm("Discard the current export selections?")
    );
  }
  function store(v: Variant) {
    markBuilt(v.job_id);
    open(v);
    setHistory((list) => [v, ...list]);
    if (window.location.pathname === `/jobs/${job}/tailor`)
      window.scrollTo(0, 0);
  }
  const verified = data.claims.filter((c) => c.verified_by_user).length;
  return (
    <div className="stack">
      <div className="spread">
        <button className="secondary" onClick={jobs}>
          Back to application
        </button>
        <strong>
          {data.jobs.find((j) => j.id === job)?.title} ·{" "}
          {data.jobs.find((j) => j.id === job)?.company}
        </strong>
      </div>
      <section className="card stack">
        {job && (
          <>
            <p>
              {verified
                ? "Send the posting and confirmed profile details without contact information to the deep model for a new draft. Review each change before exporting."
                : "Confirm a detail in My Profile before generating a draft."}
            </p>
            <div className="spread">
              <button
                disabled={!verified || historyState === "loading"}
                onClick={() =>
                  canReplace() &&
                  run("Tailoring resume", async () =>
                    store(await api<Variant>("/jobs/" + job + "/tailor", {})),
                  )
                }
              >
                Generate draft <ArrowRight size={16} />
              </button>
              <label>
                Variant history
                <select
                  disabled={historyState === "loading"}
                  value={variant?.id || ""}
                  onChange={(e) => {
                    if (!canReplace()) return;
                    const id = e.target.value;
                    if (!id) open();
                    else
                      run("Opening variant", async () =>
                        open(await api<Variant>("/variants/" + id)),
                      );
                  }}
                >
                  <option value="">
                    {historyState === "loading"
                      ? "Loading versions…"
                      : historyState === "failed"
                        ? "History unavailable"
                        : history.length
                          ? "Choose version"
                          : "No versions yet"}
                  </option>
                  {history.map((v) => (
                    <option key={v.id} value={v.id}>
                      v{v.version_num} · {v.kind} · {date(v.created_at)}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            {historyState === "failed" && (
              <div className="warning spread" role="status">
                Couldn’t load version history.
                <button
                  className="secondary"
                  onClick={() => retry((n) => n + 1)}
                >
                  Retry
                </button>
              </div>
            )}
          </>
        )}
      </section>
      {variant && (
        <>
          <h2>
            {variant.kind === "draft" ? "Review suggestions" : "ATS export"} · v
            {variant.version_num}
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
              {!stale && (
                <div className="info spread approval-bar">
                  <span role="status">
                    {ids.length} approved ·{" "}
                    {
                      variant.validation_report_json.bullets.filter(
                        (b) => b.eligible,
                      ).length
                    }{" "}
                    eligible
                  </span>
                  <button
                    className="secondary"
                    onClick={() =>
                      approvals.current
                        ?.querySelector<HTMLInputElement>(
                          "input:enabled:not(:checked)",
                        )
                        ?.focus()
                    }
                    disabled={
                      !variant.validation_report_json.bullets.some(
                        (b) => b.eligible && !ids.includes(b.id),
                      )
                    }
                  >
                    First unapproved
                  </button>
                </div>
              )}
              <div className="stack" ref={approvals}>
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
              </div>
              {stale ? (
                <div className="warning">
                  Evidence has changed. Review your experience and generate a
                  new draft.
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
                        <option key={d.source_doc_id} value={d.source_doc_id}>
                          {docName(d)}
                        </option>
                      ))}
                    </select>
                  </label>
                  <div className="spread">
                    <p>
                      {ids.length} selected · Only approved text will appear.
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
    </div>
  );
}
