import { BuildDisclosure, isFullDraft } from "./ResumeBuild";
import { useEffect, useRef, useState, type ReactNode } from "react";
import type { Navigate } from "./hooks/useNavigation";
import { ResumeComparison, SelectionPreview } from "./ResumeComparison";
import { ScreeningAnswer } from "./ScreeningAnswer";
import { GenerationDetails, wordingEvent } from "./GenerationDetails";
import { answered, EvidenceQuestion } from "./EvidenceQuestion";
import { useUnsaved } from "./hooks/useUnsaved";
import { ArrowRight, Download, Printer } from "lucide-react";
import {
  api,
  Claim,
  Data,
  date,
  docName,
  readable,
  Run,
  Summary,
  Variant,
} from "./api";

const dispositions: Record<string, string> = {
  demonstrated: "Shown through work",
  mentioned: "Mentioned only",
  missing: "No direct match",
  unresolved: "Needs review",
};
const omissionReasons: Record<string, string> = {
  page_fit: "Page limit",
  truncation: "Outside candidate limit",
  ranking: "Not selected by the writer",
  duplicate: "Similar work already included",
  wording: "Wording changed",
  selection: "Outside the saved selection",
};

function Coverage({
  report,
  review,
}: {
  report: Variant["validation_report_json"];
  review?: (id: string) => void;
}) {
  const coverage = report.responsibilities;
  if (coverage?.version !== 1) return null;
  const records = new Map(report.choices?.map((row) => [row.id, row]));
  const omitted = coverage.items.filter(
    (item) =>
      item.available === "demonstrated" && item.displayed !== "demonstrated",
  );
  const rest = coverage.items.filter((item) => !omitted.includes(item));
  return (
    <details className="card">
      <summary>
        Job coverage ·{" "}
        {omitted.length
          ? `${omitted.length} example${omitted.length === 1 ? "" : "s"} to review`
          : "saved version"}
      </summary>
      <p>
        This local check compares the posting with your eligible evidence and
        the saved resume. Listing a skill alone counts as a mention.
        {!coverage.complete &&
          " Some duties couldn’t be identified reliably. Check the posting for gaps."}
      </p>
      <div className="stack">
        {[...omitted, ...rest].map((item) => (
          <details key={item.id} className="inset">
            <summary>
              {item.label} ·{" "}
              {item.displayed === "missing" &&
              ["demonstrated", "mentioned"].includes(item.available)
                ? "Available but not shown"
                : (dispositions[item.displayed] ?? item.displayed)}
            </summary>
            <p>
              {item.priority === "optional_tool"
                ? "Optional tool"
                : item.priority === "preferred"
                  ? "Preferred"
                  : "Required"}
              {" · "}Eligible evidence ·{" "}
              {dispositions[item.available] ?? item.available}
              {item.omission_reason &&
                omissionReasons[item.omission_reason] &&
                " · " + omissionReasons[item.omission_reason]}
            </p>
            {item.evidence_ids.slice(0, 3).map((id) => {
              const source = records.get(id)?.originals[0];
              return (
                source && (
                  <div key={id} className="spread">
                    <p>
                      <strong>{source.employer_or_context}</strong> ·{" "}
                      {source.claim_text}
                    </p>
                    {review && omitted.includes(item) && (
                      <button className="secondary" onClick={() => review(id)}>
                        Review this example
                      </button>
                    )}
                  </div>
                )
              );
            })}
          </details>
        ))}
      </div>
    </details>
  );
}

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
        Choose Save as PDF in the browser print dialog. Only the saved resume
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

function savedEdits(report?: Variant["validation_report_json"]) {
  // Earlier verified exports stored automatic edits without a generation report.
  if (report?.generation || !report?.approved_suggestions)
    return report?.automatic_suggestions ?? [];
  return report.approved_suggestions;
}

function historyEntry(v: Variant): Summary {
  return { ...v, prompt_version: v.tailoring_plan_json?.prompt_version };
}

export function Tailor({
  updateClaims,
  data,
  job,
  run,
  active,
  jobs,
  markBuilt,
  retainDraft,
  buildResume,
  building,
  built,
  consume,
  navigate,
  variantId,
  local,
  buildControls,
}: {
  navigate?: Navigate;
  variantId?: string;
  local?: boolean;
  buildControls?: ReactNode;
  updateClaims: (claims: Claim[]) => void;
  buildResume: (id: string) => Promise<void>;
  building: boolean;
  built?: Variant;
  consume: () => void;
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

  const [history, setHistory] = useState<Summary[]>([]),
    [variant, setVariant] = useState<Variant>();
  const [ids, select] = useState<string[]>([]),
    [contact, setContact] = useState("");
  const [approved, approve] = useState<number[]>([]);
  const [screening, setScreening] = useState(false);
  const application = data.jobs.find((item) => item.id === job);
  const submitted = application?.submitted_variant_id;
  const selection = useRef<HTMLDetailsElement>(null);
  const inputs = useRef(new Map<string, HTMLInputElement>());
  const edits = useRef(new Map<number, HTMLInputElement>());
  const report = variant?.validation_report_json;
  const generation = report?.generation;
  const suggestions = report?.suggestions ?? [];
  const choices = report?.choices ?? [];
  const byId = new Map(choices.map((c) => [c.id, c]));
  const selectedEdits = approved.filter((i) =>
    suggestions[i]?.source_ids.every((id) => ids.includes(id)),
  );
  const combined = new Map<string, string[]>();
  const folded = new Set<string>();
  for (const index of selectedEdits) {
    const s = suggestions[index];
    if (s.kind !== "bullet" || s.source_ids.length === 1) continue;
    combined.set(s.source_ids[0], s.source_ids);
    s.source_ids.slice(1).forEach((id) => folded.add(id));
  }
  // Read-only exports can retain selected IDs without an editable snapshot.
  const selected = ids.flatMap((id) => byId.get(id) ?? []);
  const source = report?.summary_source;
  const canMove =
    source &&
    !folded.has(source) &&
    !combined.has(source) &&
    selected.some(
      (row) =>
        row.id !== source &&
        !folded.has(row.id) &&
        row.originals[0].kind !== "stack" &&
        row.group === byId.get(source)?.group &&
        row.supports.join() === byId.get(source)?.supports.join(),
    );
  const needsContext = (s: (typeof suggestions)[number]) =>
    s.kind === "summary" &&
    (s.source_ids.some((id) => byId.get(id)?.summary_eligible === false) ||
      (s.source_ids[0] === source && !canMove));
  const applicable = selectedEdits
    .filter((i) => !needsContext(suggestions[i]))
    .sort((a, b) => a - b);
  const moved =
    canMove &&
    applicable.some(
      (i) =>
        suggestions[i].kind === "summary" &&
        suggestions[i].source_ids[0] === source,
    )
      ? source
      : null;
  function review(id: string) {
    if (!selection.current) return;
    selection.current.open = true;
    // When shortening removed the demonstration, the original is already
    // selected. Reverting the wording can recover it without dropping the fact.
    const edit = applicable.find((i) =>
      suggestions[i].kind === "bullet"
        ? suggestions[i].source_ids.includes(id)
        : id === moved,
    );
    const input =
      edit === undefined ? inputs.current.get(id) : edits.current.get(edit);
    input?.focus({ preventScroll: true });
    input?.scrollIntoView?.({ block: "center" });
  }
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const saved = variant?.tailoring_plan_json?.selected_claim_ids ?? [];
  const contacts = data.docs.filter((d) => d.has_contact);
  const availableContact = (id?: string | null) =>
    contacts.some((d) => d.source_doc_id === id) ? id! : "";
  const activeContact = availableContact(contact);
  const contactRemoved = Boolean(
    report?.contact_source_doc_id &&
    !availableContact(report.contact_source_doc_id),
  );
  const dirty =
    applicable.join() !== savedEdits(report).join() ||
    ids.join() !== saved.join() ||
    activeContact !== availableContact(report?.contact_source_doc_id);
  const [notice, setNotice] = useState("");
  function questionScope(id: string) {
    const originals = byId.get(id)?.originals;
    const source = originals?.[1] ?? originals?.[0];
    const claim = data.claims.find((c) => c.id === source?.id);
    return claim?.experience?.anchor
      ? data.claims.find(
          (c) => c.id === claim.experience?.anchor && c.verified_by_user,
        )
      : claim;
  }
  const questions = (report?.follow_ups ?? []).filter(
    ({ source_id, topic }) =>
      questionScope(source_id) &&
      !answered(questionScope(source_id)!, topic, data.claims) &&
      byId
        .get(source_id)
        ?.originals.every((source) =>
          data.claims.some(
            (c) =>
              c.id === source.id &&
              c.verified_by_user &&
              c.parent_id === source.parent_id &&
              c.claim_text === source.claim_text &&
              c.employer_or_context === source.employer_or_context &&
              c.date_range === source.date_range &&
              c.source_doc_id === source.source_doc_id,
          ),
        ),
  );
  const pending = questions.some(({ source_id, topic }) =>
    Boolean(answers[source_id + ":" + topic]),
  );
  const supported = new Set(selected.flatMap((c) => c.supports));
  const ordered = [...selected, ...choices.filter((c) => !ids.includes(c.id))];
  function toggle(id: string, checked: boolean) {
    const next = checked ? [...ids, id] : ids.filter((k) => k !== id);
    const groups = new Set(next.flatMap((k) => byId.get(k)!.supports));
    select(
      next.filter((k) => {
        const row = byId.get(k)!;
        return row.originals[0].kind !== "stack" || groups.has(row.group);
      }),
    );
  }
  function move(i: number, other: number) {
    const visible = ids.filter((id) => !folded.has(id));
    const swapped = visible.map((id) =>
      id === ids[i] ? ids[other] : id === ids[other] ? ids[i] : id,
    );
    select(swapped.flatMap((id) => combined.get(id) ?? [id]));
  }
  const revision = {
    selected_claim_ids: ids,
    ...(suggestions.length && { approved_suggestions: applicable }),
    contact_source_doc_id: activeContact || null,
  };
  const hasDraft = dirty || pending || screening;
  useUnsaved(hasDraft);
  useEffect(() => retainDraft(job, hasDraft), [retainDraft, job, hasDraft]);
  function open(v?: Variant) {
    if (v?.id !== variant?.id) setScreening(false);
    setNotice("");
    approve(savedEdits(v?.validation_report_json));
    setVariant(v);
    select(v?.tailoring_plan_json?.selected_claim_ids ?? []);
    setContact(v?.validation_report_json.contact_source_doc_id ?? "");
  }
  useEffect(() => {
    if (!active || !job || building) return;
    const controller = new AbortController();
    setHistoryState("loading");

    api<Summary[]>(
      "/jobs/" + job + "/variants",
      undefined,
      "GET",
      controller.signal,
    )
      .then(async (list) => {
        if (!controller.signal.aborted) {
          const target = variantId
            ? list.find((v) => v.id === variantId)
            : !variant
              ? list[0]
              : undefined;
          if (!built && target && target.id !== variant?.id && !hasDraft) {
            const latest = await api<Variant>(
              "/variants/" + target.id,
              undefined,
              "GET",
              controller.signal,
            );
            if (controller.signal.aborted) return;
            open(latest);
          }
          setHistory(
            built
              ? [historyEntry(built), ...list.filter((v) => v.id !== built.id)]
              : list,
          );
          setHistoryState("ready");
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) setHistoryState("failed");
      });
    return () => controller.abort();
  }, [active, job, attempt, building, variantId]);
  useEffect(() => {
    if (built) {
      setAnswers({});
      store(built);
      consume();
    }
  }, [built]);
  function canReplace() {
    if (
      (pending || screening) &&
      !window.confirm("Discard unsaved answers and selection changes?")
    )
      return false;
    setAnswers({});
    return (
      pending ||
      screening ||
      !dirty ||
      window.confirm("Discard the current export selections?")
    );
  }
  function store(v: Variant) {
    markBuilt(v.job_id);
    open(v);
    setHistory((list) => [
      historyEntry(v),
      ...list.filter((x) => x.id !== v.id),
    ]);
    if (variantId && variantId !== v.id)
      navigate?.("/shortlist/" + job + "/tailor", true);
    if (window.location.pathname === `/shortlist/${job}/tailor`)
      window.scrollTo(0, 0);
  }
  const verified = data.claims.some(
    (c) =>
      c.verified_by_user &&
      c.kind !== "heading" &&
      c.kind !== "stack" &&
      !["skill", "education"].includes(c.category),
  );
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
        {buildControls}
        {job && (
          <>
            {!local && <BuildDisclosure />}
            {!local && !verified && (
              <p>
                Confirm an experience bullet in Experience to build a resume.
              </p>
            )}
            {!local &&
              verified &&
              !contacts.length &&
              data.profile.preferences.resume_contact !== "" && (
                <p className="warning">
                  Without an approved contact header, the resume will have no
                  name or contact details. Review the local header in Add
                  Experience.
                </p>
              )}
            {!local &&
              data.claims.some((c) => c.category === "education") &&
              !data.claims.some(
                (c) => c.category === "education" && c.verified_by_user,
              ) && (
                <p className="warning">
                  Education is unconfirmed. Review it in Experience &amp; Skills
                  before building if you want it included.
                </p>
              )}
            <div className="spread">
              {!local && (
                <button
                  disabled={building || !verified || historyState === "loading"}
                  onClick={() => run("Building resume", () => buildResume(job))}
                >
                  Build resume <ArrowRight size={16} />
                </button>
              )}
              <label>
                Variant history
                <select
                  disabled={building || historyState === "loading"}
                  value={variant?.id || ""}
                  onChange={(e) => {
                    if (!canReplace()) return;
                    const id = e.target.value;
                    if (!id) return open();
                    run("Opening variant", async () => {
                      const selected = await api<Variant>("/variants/" + id);
                      open(selected);
                      // Update the deep link only after loading succeeds. A
                      // refresh must reopen the copy the user actually chose.
                      if (variantId)
                        navigate?.(
                          "/shortlist/" + job + "/tailor#variant=" + id,
                          true,
                        );
                    });
                  }}
                >
                  <option value="" disabled={!!variantId}>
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
                      v{v.version_num} ·{" "}
                      {isFullDraft(v.prompt_version) ? "Full draft" : v.kind} ·{" "}
                      {date(v.created_at)}
                      {v.id === submitted && " · Submitted"}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            {historyState === "ready" &&
              variantId &&
              variantId !== variant?.id && (
                <p className="warning" role="status">
                  {history.some((v) => v.id === variantId)
                    ? "You have unsaved changes. Choose the linked version in Variant history to switch."
                    : "This version is unavailable for this application. Choose a saved version above."}
                </p>
              )}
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
          {variant.kind === "export" && (
            <div className="row">
              {submitted === variant.id && (
                <span className="tag">Submitted résumé</span>
              )}
              {navigate && !application?.outcomes?.applied && (
                <button
                  className="secondary"
                  onClick={() =>
                    navigate("/shortlist/" + job + "#record=" + variant.id)
                  }
                >
                  Record application
                </button>
              )}
            </div>
          )}
          <p>
            {isFullDraft(variant.tailoring_plan_json?.prompt_version) &&
              "Full draft · "}
            Profile v{variant.profile_version} · {date(variant.created_at)}
          </p>
          {variant.evidence_status === "stale" && (
            <p className="warning" role="alert">
              This saved copy uses evidence or contact details that have
              changed. Build a new resume before sharing. Earlier downloads are
              unchanged.
            </p>
          )}
          {variant.evidence_status === "unknown" && (
            <p className="warning">
              This older copy has incomplete source history. Build a new resume
              to check it against your current evidence.
            </p>
          )}
          {generation?.mode === "draft" && generation.fallback && (
            <p className="warning" role="status">
              {generation.review === "budget"
                ? "Review reached your usage limit. "
                : generation.review === "unavailable"
                  ? "Review was unavailable. "
                  : ""}
              {generation.fallback === "source"
                ? "This draft uses original wording only."
                : "Some proposed changes were omitted or replaced with original wording."}
            </p>
          )}
          {generation?.mode !== "draft" &&
            generation?.review &&
            generation.review !== "complete" && (
              <p className="warning">
                {generation.review === "budget"
                  ? "The draft review reached your usage limit."
                  : generation.review === "unavailable"
                    ? "The draft review was unavailable."
                    : "No new draft wording passed the initial checks."}{" "}
                This version uses source wording and conservative edits.
              </p>
            )}
          {generation && (
            <details className="card">
              <summary>
                Generation report · {saved.length} entries included
              </summary>
              <p>
                {choices.length} eligible ·{" "}
                {generation.context_only != null
                  ? `${generation.sent} citable · ${generation.context_only} for context · ${generation.ranked} selected by the writer`
                  : `${generation.sent} sent to the model · ${generation.ranked} ranked`}{" "}
                · {generation.page_excluded} excluded for space
              </p>
              <p>
                {generation.mode === "draft" ? (
                  <>
                    Full draft used {generation.master_chars} characters of
                    approved material, including project stacks for context.{" "}
                    {generation.job_chars != null &&
                      generation.brief_chars != null &&
                      (generation.job_chars === generation.brief_chars
                        ? `Deep received the full job description after privacy checks (${generation.job_chars} characters). `
                        : `Deep received ${generation.brief_chars} of ${generation.job_chars} job description characters. `)}
                    Education is handled locally.
                  </>
                ) : (
                  "Education and project stacks are attached locally. Shortlist can restore matching roles and skills."
                )}{" "}
                See Review selection for individual omissions.
              </p>
              {generation.mode !== "draft" && (
                <p>
                  {generation.proposed} model suggestions · {generation.local}{" "}
                  local edits · {report?.rejected_suggestions ?? 0} filtered or
                  superseded · {report?.automatic_suggestions?.length ?? 0}{" "}
                  applied automatically
                </p>
              )}
              {generation.review && (
                <p>
                  {generation.composed} draft edits ·{" "}
                  {generation.locally_filtered} filtered before review
                  {generation.review === "complete" && (
                    <>
                      {" "}
                      · {generation.supported} supported by review
                      {generation.mode !== "draft" && (
                        <> · {generation.promoted} entries prioritized</>
                      )}
                    </>
                  )}
                </p>
              )}
              {!!generation.review_gaps?.length && (
                <p>
                  Check these possible gaps in the draft against the saved
                  version · {generation.review_gaps.join(", ")}
                </p>
              )}
              <p>
                Estimated page use · {generation.estimated_points} of{" "}
                {generation.limit_points} pt. Confirm pagination in print
                preview.
              </p>
              <GenerationDetails generation={generation} />
            </details>
          )}
          {variant.kind === "export" && (
            <ResumeComparison
              key={variant.id}
              variant={variant}
              history={history}
              submitted={submitted}
              active={active}
            />
          )}
          {report && (
            <Coverage
              report={report}
              review={
                variant.kind === "export" && report.choices ? review : undefined
              }
            />
          )}
          {!!report?.editorial?.length && (
            <details className="warning">
              <summary>
                Editorial review ({report.editorial.length}) · private
              </summary>
              {report.editorial.map((message) => (
                <p key={message}>{message}</p>
              ))}
            </details>
          )}
          {variant.gap_flags_json.length > 0 && (
            <details className="warning">
              <summary>
                Qualification review ({variant.gap_flags_json.length}) · private
              </summary>
              <p>
                Matches use verified evidence and skill aliases. Check wording
                for requirements with no direct match. “Not shown” means the
                evidence is available but omitted from this version. Use Review
                selection to include it. For missing evidence, ask: which
                project demonstrates this, what did I do, and how did I verify
                the result? Add a detail under that project in Experience &amp;
                Skills, confirm it, then build again. Leave genuine gaps blank.
              </p>
              {variant.gap_flags_json.map((g, i) => (
                <p key={i}>{readable(g)}</p>
              ))}
            </details>
          )}
          {variant.kind === "draft" ? (
            <section className="card stack">
              <p>
                Historical draft · Build a new resume to use current verified
                sources.
              </p>
              {report?.bullets?.map((b) => (
                <p key={b.id}>
                  {b.proposed_text} {!b.eligible && "(blocked)"}
                </p>
              ))}
            </section>
          ) : (
            <>
              {report?.choices && (
                <>
                  {contactRemoved && (
                    <p className="warning">
                      The saved contact header is no longer available. New
                      versions will omit it unless you choose another header.
                    </p>
                  )}
                  {!report.contact_source_doc_id &&
                    data.profile.preferences.resume_contact !== "" && (
                      <p className="warning">
                        This version has no contact details.{" "}
                        {contacts.length
                          ? "Choose an approved header in Review selection."
                          : "Review the local contact header in Add Experience and save it for export."}
                      </p>
                    )}
                  {report.check_print_fit && (
                    <p className="warning">
                      This version may exceed one page. Check print preview or
                      remove lower-priority details.
                    </p>
                  )}
                  <span role="status">{notice}</span>
                  {!!questions.length && (
                    <details className="card" key={variant.id + ":questions"}>
                      <summary>Strengthen your evidence for this job</summary>
                      {questions.slice(0, 1).map(({ source_id, topic }) => {
                        const key = source_id + ":" + topic;
                        const source = byId.get(source_id)?.originals[0];
                        return (
                          source && (
                            <EvidenceQuestion
                              key={source_id + topic}
                              source={source}
                              topic={topic}
                              focus={report?.question_focus?.[topic]}
                              scope={questionScope(source_id)!}
                              update={updateClaims}
                              done={(state, use) =>
                                setNotice(
                                  state === "answered" && use !== "resume"
                                    ? "Saved outside resumes. Change Use & limits in Experience & Skills to include these facts."
                                    : "Answer saved. Rebuild to use eligible facts. Manage decisions in Experience & Skills.",
                                )
                              }
                              answer={answers[key] ?? ""}
                              setAnswer={(value) =>
                                setAnswers((old) => ({ ...old, [key]: value }))
                              }
                              run={run}
                            />
                          )
                        );
                      })}
                    </details>
                  )}
                  <details
                    ref={selection}
                    className="card"
                    key={variant.id}
                    open={
                      !!suggestions.length &&
                      !variant.tailoring_plan_json?.parent_id
                    }
                  >
                    <summary>Review selection · {ids.length} included</summary>
                    <div className="stack">
                      <p>
                        Choose verified details and move bullets within a role.
                        Saving creates a new version without using AI.
                      </p>
                      {!!suggestions.length && (
                        <section className="stack">
                          <h3>Review proposed wording</h3>
                          <p>
                            Check meaning, ownership and numbers against each
                            source. Uncheck an edit to restore the original.
                            Save a new version to update the download.
                          </p>
                          {suggestions.map((s, i) => (
                            <div className="inset stack" key={i}>
                              <strong>
                                {s.kind === "summary"
                                  ? "Professional summary"
                                  : byId.get(s.source_ids[0])?.originals[0]
                                        .category === "skill"
                                    ? "Compact skills"
                                    : s.source_ids.length > 1
                                      ? "Combined bullet"
                                      : "Condensed bullet"}
                              </strong>
                              {report.reviewed_indices?.includes(i) && (
                                <small>
                                  Checked by the model against the cited
                                  evidence. Verify meaning and ownership.
                                </small>
                              )}
                              {s.source_ids.map((id) => {
                                const c = byId.get(id)!.originals[0];
                                return (
                                  <small key={id}>
                                    {c.employer_or_context} · {c.claim_text}
                                  </small>
                                );
                              })}
                              <p>{s.text}</p>
                              {needsContext(s) && (
                                <small>
                                  Keep this result under its original heading to
                                  preserve its scope and ownership.
                                </small>
                              )}
                              {!s.source_ids.every((id) =>
                                ids.includes(id),
                              ) && (
                                <small>
                                  Select the cited evidence below to use this
                                  wording.
                                </small>
                              )}
                              <label className="check">
                                <input
                                  type="checkbox"
                                  checked={applicable.includes(i)}
                                  ref={(el) => {
                                    if (el) edits.current.set(i, el);
                                    else edits.current.delete(i);
                                  }}
                                  disabled={
                                    needsContext(s) ||
                                    !s.source_ids.every((id) =>
                                      ids.includes(id),
                                    )
                                  }
                                  onChange={(e) =>
                                    approve(
                                      e.target.checked
                                        ? [
                                            ...approved.filter((n) => n !== i),
                                            i,
                                          ]
                                        : approved.filter((n) => n !== i),
                                    )
                                  }
                                />
                                {report.automatic_suggestions?.includes(i)
                                  ? "Keep automatic edit"
                                  : "Approve this " + s.kind}
                              </label>
                            </div>
                          ))}
                        </section>
                      )}
                      {!!report.skipped && (
                        <p>
                          {report.skipped} verified entries excluded by source,
                          privacy or evidence checks.
                        </p>
                      )}
                      <label>
                        Local contact details
                        <select
                          value={activeContact}
                          onChange={(e) => setContact(e.target.value)}
                        >
                          <option value="">No contact details</option>
                          {contacts.map((d) => (
                            <option
                              key={d.source_doc_id}
                              value={d.source_doc_id}
                            >
                              {docName(d)}
                            </option>
                          ))}
                        </select>
                      </label>
                      {ordered.map(
                        (
                          {
                            id,
                            originals,
                            reason,
                            omission,
                            wording_events,
                            group,
                            promoted,
                            ranked,
                            sent,
                            context_only,
                          },
                          i,
                        ) => {
                          const [c, ...parents] = originals;
                          const doc = data.docs.find(
                            (d) => d.source_doc_id === c.source_doc_id,
                          );
                          const checked = i < ids.length;
                          const stack = c.kind === "stack";
                          const siblings = selected.flatMap((row, index) =>
                            row.id !== moved &&
                            !folded.has(row.id) &&
                            row.group === group &&
                            row.originals[0].kind !== "stack"
                              ? [index]
                              : [],
                          );
                          const position = siblings.indexOf(i);
                          return (
                            <div key={id} className="stack">
                              <label className="check">
                                <input
                                  type="checkbox"
                                  checked={checked}
                                  ref={(el) => {
                                    if (el) inputs.current.set(id, el);
                                    else inputs.current.delete(id);
                                  }}
                                  disabled={stack && !supported.has(group)}
                                  onChange={(e) => toggle(id, e.target.checked)}
                                />
                                {c.claim_text}
                              </label>
                              <small>
                                {[
                                  c.employer_or_context,
                                  ...parents.map((p) => p.claim_text),
                                  c.date_range,
                                  doc ? docName(doc) : "Verified entry",
                                  moved === id
                                    ? "Shown in the summary"
                                    : folded.has(id)
                                      ? "Combined with another bullet"
                                      : reason ===
                                          "Combined with another bullet"
                                        ? null
                                        : reason,
                                  !checked && omission,
                                  ...(wording_events ?? []).map(wordingEvent),
                                  context_only != null
                                    ? ranked
                                      ? "Selected by the writer"
                                      : sent && checked
                                        ? "Added in Review selection"
                                        : null
                                    : promoted
                                      ? "Prioritized during review"
                                      : ranked
                                        ? "Ranked by model"
                                        : sent && checked
                                          ? "Added during fitting"
                                          : null,
                                ]
                                  .filter(Boolean)
                                  .join(" · ")}
                              </small>
                              {checked &&
                                !stack &&
                                position >= 0 &&
                                siblings.length > 1 && (
                                  <div className="row">
                                    <button
                                      className="secondary"
                                      disabled={position === 0}
                                      aria-label={"Move up " + c.claim_text}
                                      onClick={() =>
                                        move(i, siblings[position - 1])
                                      }
                                    >
                                      ↑
                                    </button>
                                    <button
                                      className="secondary"
                                      disabled={
                                        position === siblings.length - 1
                                      }
                                      aria-label={"Move down " + c.claim_text}
                                      onClick={() =>
                                        move(i, siblings[position + 1])
                                      }
                                    >
                                      ↓
                                    </button>
                                  </div>
                                )}
                            </div>
                          );
                        },
                      )}
                      {!supported.size && (
                        <p role="status">
                          Choose at least one experience bullet.
                        </p>
                      )}
                      {ids.length > 50 && (
                        <p role="status">Choose up to 50 entries.</p>
                      )}
                      {(dirty || contactRemoved) &&
                        !!supported.size &&
                        ids.length <= 50 && (
                          <SelectionPreview
                            key={JSON.stringify(revision)}
                            variant={variant}
                            revision={revision}
                          />
                        )}
                      <div className="row">
                        <button
                          disabled={
                            (!dirty && !contactRemoved) ||
                            !supported.size ||
                            ids.length > 50
                          }
                          onClick={() => {
                            if (
                              screening &&
                              !window.confirm(
                                "Discard the private screening draft and save this résumé revision?",
                              )
                            )
                              return;
                            run("Checking evidence", async () =>
                              store(
                                await api<Variant>(
                                  "/variants/" + variant.id + "/render",
                                  revision,
                                ),
                              ),
                            );
                          }}
                        >
                          Save new version
                        </button>
                        <button
                          className="secondary"
                          disabled={!dirty}
                          onClick={() => open(variant)}
                        >
                          Reset selection
                        </button>
                      </div>
                    </div>
                  </details>
                </>
              )}
              {dirty && (
                <p className="warning">
                  Preview and downloads show the saved version until you save
                  your changes.
                </p>
              )}
              <Export key={variant.id} variant={variant} />
              {variant.evidence_status === "current" && (
                <ScreeningAnswer
                  key={"screening:" + variant.id}
                  variant={variant}
                  active={active}
                  changed={setScreening}
                />
              )}
            </>
          )}
        </>
      )}
    </div>
  );
}
