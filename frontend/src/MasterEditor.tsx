import {
  Clarification,
  Question,
  type DeepReply,
  type Thread,
} from "./Clarification";
import { ErrorNotice } from "./ErrorNotice";
import {
  lazy,
  Suspense,
  useCallback,
  useLayoutEffect,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  Eye,
  Check,
  CheckCheck,
  X,
  Pencil,
  MessageSquareText,
  ArrowDown,
  ArrowUp,
  Download,
  Plus,
  Sparkles,
} from "lucide-react";
import {
  api,
  ApiError,
  claimContextLimit,
  usageChanged,
  date,
  readable,
  type Data,
  type Run,
  type EvidenceUse,
} from "./api";
import { Usage } from "./EvidenceQuestion";
import { useUnsaved } from "./hooks/useUnsaved";
import {
  approvals,
  blockedUse,
  canAsk,
  canGroup,
  describe,
  narrative,
  differences,
  missingParent,
  needsReview,
  outline,
  permission,
  projectDateIssue,
  readyForApproval,
  reviewQueue,
  unchanged,
  type Decision,
  type Entry,
  type Section,
  type Workspace,
} from "./masterEditorModel";
import "./MasterEditor.css";

const Markdown = lazy(() => import("react-markdown"));

type EditorProps = {
  editingId?: string;
  onEdit: (id?: string) => void;
  data: Pick<Data, "claims" | "docs" | "profile">;
  localOnly?: boolean;
  run: Run;
  patch: (data: Partial<Data>) => void;
  onAdd: (targetId?: string) => void;
  onStrengthen: (targetId?: string) => void;
  active: boolean;
};

function focusAt(id: string, block: ScrollLogicalPosition = "nearest") {
  const element = document.getElementById(id);
  element?.focus({ preventScroll: true });
  element?.scrollIntoView?.({ block });
}

function message(error: unknown) {
  return error instanceof Error
    ? error.message
    : "Check your connection and try again.";
}

type Session = {
  id: string;
  state:
    "pending" | "running" | "failed" | "completed" | "cancelled" | "expired";
  stage: string;
  error?: string | null;
  created_at: string;
  can_resume: boolean;
};
const running = (session: Session) =>
  session.state === "pending" || session.state === "running";

function Sessions({
  active,
  refresh,
  onAdd,
  run,
  localOnly,
}: Pick<EditorProps, "active" | "onAdd" | "run" | "localOnly"> & {
  refresh: () => void;
}) {
  const [sessions, setSessions] = useState<Session[]>([]);
  const unfinished = useRef(new Map<string, Session["state"]>());
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [actionError, setActionError] = useState("");
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    if (!active || busy) return;
    let timer: number | undefined;
    const controller = new AbortController();
    async function poll() {
      try {
        const result = await api<Session[]>(
          "/experience/sessions",
          undefined,
          "GET",
          controller.signal,
        );
        if (controller.signal.aborted) return;
        const states = new Map(result.map((s) => [s.id, s.state]));
        let completed = false;
        let settled = false;
        for (const [id, previous] of unfinished.current) {
          const state = states.get(id);
          // A long-running draft may finish outside the recent history window.
          if (!state || state === "completed") completed = true;
          if (state !== previous && state !== "running" && state !== "pending")
            settled = true;
        }
        if (completed) refresh();
        if (settled) usageChanged();
        unfinished.current = new Map(
          result
            .filter((s) => running(s) || s.can_resume)
            .map((s) => [s.id, s.state]),
        );
        setSessions(result);
        setError("");
        if (result.some(running)) timer = window.setTimeout(poll, 2000);
      } catch (e) {
        if (!controller.signal.aborted) setError(message(e));
      }
    }
    void poll();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [active, busy, retry, refresh]);

  function update(id: string, action: "cancel" | "resume") {
    run(
      action === "resume" ? "Resuming draft" : "Cancelling draft",
      async () => {
        setBusy(id);
        setActionError("");
        try {
          await api(
            "/experience/sessions/" + encodeURIComponent(id) + "/" + action,
            {},
          );
          if (action === "resume") unfinished.current.set(id, "running");
        } catch (e) {
          setActionError(message(e));
          if (e instanceof ApiError && [401, 428].includes(e.status)) throw e;
        } finally {
          setBusy("");
          setRetry((n) => n + 1);
        }
      },
    );
  }

  function row(session: Session) {
    const { id, state, stage, error, can_resume } = session;
    return (
      <div className="spread" key={id}>
        <div>
          <strong>
            Draft {state} · {readable(stage)}
          </strong>
          <p>{date(session.created_at)}</p>
          {running(session) && (
            <p role="status">
              You can leave and return while this draft is in progress.
            </p>
          )}
          {error && <ErrorNotice message={error} />}
          {can_resume && (
            <p>
              {localOnly
                ? "Connect a provider to resume."
                : "Resuming can use your Deep budget."}
            </p>
          )}
          {(state === "expired" || (state === "failed" && !can_resume)) && (
            <p>Start again and reselect any supporting files.</p>
          )}
        </div>
        <div className="end">
          {can_resume && !localOnly && (
            <button
              className="secondary"
              disabled={!!busy}
              onClick={() => update(id, "resume")}
            >
              Resume draft
            </button>
          )}
          {(running(session) || can_resume) && (
            <button
              className="secondary danger-text"
              disabled={!!busy}
              onClick={() => update(id, "cancel")}
            >
              Cancel draft
            </button>
          )}
          {state === "failed" && !can_resume && (
            <button className="secondary" onClick={() => onAdd()}>
              Start again
            </button>
          )}
        </div>
      </div>
    );
  }
  const actionable = (s: Session) =>
    running(s) || s.can_resume || s.state === "failed";
  const history = sessions.filter((s) => !actionable(s));
  return (
    <>
      {error && (
        <ErrorNotice summary="Draft status unavailable." message={error}>
          <button className="secondary" onClick={() => setRetry((n) => n + 1)}>
            Retry draft status
          </button>
        </ErrorNotice>
      )}
      {actionError && <ErrorNotice message={actionError} />}
      {sessions.filter(actionable).map(row)}
      {!!history.length && (
        <details>
          <summary>Draft history (recent, {history.length})</summary>
          {history.map(row)}
        </details>
      )}
    </>
  );
}

function Diff({ before, after }: { before: string; after: string }) {
  const { original, proposed } = differences(before, after);
  return (
    <div className="columns master-diff">
      <div>
        <small>Before</small>
        <div>
          {original.map((part, i) =>
            part.changed ? <del key={i}>{part.text}</del> : part.text,
          )}
        </div>
      </div>
      <div>
        <small>After</small>
        <div>
          {after
            ? proposed.map((part, i) =>
                part.changed ? <ins key={i}>{part.text}</ins> : part.text,
              )
            : "Removed from the narrative"}
        </div>
      </div>
    </div>
  );
}

function Evidence({ entry }: { entry: Entry }) {
  const review = needsReview(entry);
  const sameFact = entry.facts.length === 1 && entry.facts[0] === entry.text;
  return (
    <>
      {review && entry.quote && entry.quote !== entry.text && (
        <blockquote>{entry.quote}</blockquote>
      )}
      {!!entry.facts.length && !sameFact && (
        <div>
          <strong>{review ? "Included facts" : "Original facts"}</strong>
          <ul>
            {entry.facts.map((fact, i) => (
              <li key={i}>{fact}</li>
            ))}
          </ul>
        </div>
      )}
    </>
  );
}

function ApprovalBlockers({
  entry,
  byId,
  visit,
}: {
  entry: Entry;
  byId: Map<string, Entry>;
  visit: (id: string) => void;
}) {
  const blockers = entry.blocking_facts;
  if (!blockers?.length) return null;
  return (
    <div className="master-blockers">
      <strong>Review before approval ({blockers.length})</strong>
      <ul>
        {blockers.map(({ id, reason }) => {
          const fact = id && byId.get(id);
          return (
            <li key={id}>
              {fact && (
                <a
                  href={"#master-block-" + fact.id}
                  onClick={(event) => {
                    event.preventDefault();
                    visit(fact.id);
                  }}
                >
                  {describe(fact)}
                </a>
              )}
              <span>{reason}</span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

type Save = (decisions: Decision[]) => void;

function ReviewGroup({
  entries,
  byId,
  save,
  selected,
  change,
}: {
  entries: Entry[];
  byId: Map<string, Entry>;
  save: Save;
  selected: string[];
  change: (ids: string[]) => void;
}) {
  const exact = entries.filter((entry) => unchanged(entry, byId));
  const picked = entries.filter((e) => selected.includes(e.id));
  const missing = missingParent(picked, byId);

  if (!picked.length && !exact.length) return null;
  return (
    <div className="master-group">
      {!!exact.length && (
        <button
          className="secondary"
          onClick={() => {
            change(exact.map((e) => e.id));
          }}
        >
          Approve unchanged text in this section ({exact.length})
        </button>
      )}
      {!!picked.length && (
        <>
          <div>
            <strong>Selected for approval</strong>
            <ul>
              {picked.map((e) => (
                <li key={e.id}>
                  {describe(e)} · {permission[e.use]}
                </li>
              ))}
            </ul>
          </div>
          {missing && <p className="warning">{missing}</p>}
          <div className="end">
            <button
              className="ghost"
              onClick={() => {
                change([]);
              }}
            >
              Clear selection
            </button>
            <button
              disabled={!!missing}
              onClick={() => save(approvals(picked))}
            >
              Approve selected ({picked.length})
            </button>
          </div>
        </>
      )}
    </div>
  );
}

type Draft = {
  revision: string;
  entry: Entry;
  text: string;
  context: string;
  dates: string;
  use: EvidenceUse;
  attested: boolean;
  confirmEarlyStart?: boolean;
  editFact?: boolean;
  caret?: number;
  thread?: Thread;
};

type EditOptions = Pick<Draft, "editFact" | "caret" | "thread">;

function hasChanges(draft: Draft) {
  const { entry, thread } = draft;
  return (
    !!thread?.answer?.trim() ||
    !!thread?.history?.length ||
    draft.text !== (draft.editFact ? entry.original : entry.text) ||
    draft.context !== entry.context ||
    draft.dates !== (entry.dates ?? "") ||
    draft.use !== entry.use ||
    draft.attested ||
    !!draft.confirmEarlyStart
  );
}

function ProjectDates({
  issue,
  dates,
  role,
  checked,
  confirm,
}: {
  issue: NonNullable<ReturnType<typeof projectDateIssue>>;
  dates: string | null;
  role: Entry;
  checked: boolean;
  confirm: (checked: boolean) => void;
}) {
  return (
    <div className="warning">
      {issue === "early_start" ? (
        <>
          This project ({dates}) started before the {role.text} role (
          {role.dates}).
          <label className="check">
            <input
              type="checkbox"
              checked={checked}
              onChange={(event) => confirm(event.target.checked)}
            />
            I started this work before taking the role. Keep both date ranges.
          </label>
        </>
      ) : (
        <>
          Check the project dates ({dates}) against the {role.text} role (
          {role.dates}). Correct the dates or the role assignment before
          approving.
        </>
      )}
    </div>
  );
}

function Correction({
  draft,
  change,
  current,
  revision,
  save,
  missing,
  send,
  parent,
}: {
  draft: Draft;
  change: (next?: Draft) => void;
  current?: Entry;
  revision: string;
  save: Save;
  missing: string;
  send?: () => void;
  parent?: Entry;
}) {
  const { text, context, dates, use, entry, attested } = draft;
  const field = useRef<HTMLTextAreaElement>(null);
  useLayoutEffect(() => {
    const input = field.current!;
    const resize = () => {
      input.style.height = "auto";
      input.style.height = input.scrollHeight + "px";
    };
    resize();
    window.addEventListener("resize", resize);
    return () => window.removeEventListener("resize", resize);
  }, [text]);
  useLayoutEffect(() => {
    if (draft.caret !== undefined)
      field.current?.setSelectionRange(draft.caret, draft.caret);
  }, [draft.caret]);
  const stale = draft.revision !== revision;
  const discuss = !stale && send && current?.can_clarify && current.reason;
  const fixed = !draft.editFact && narrative(entry);
  const report = entry.agent_report || current?.agent_report;
  const inherited = !!entry.parent_id && entry.kind !== "heading";
  const dateIssue = projectDateIssue(
    {
      ...entry,
      dates,
      early_start_confirmed:
        entry.early_start_confirmed &&
        dates === entry.dates &&
        text === entry.text &&
        context === entry.context,
    },
    parent,
  );
  const contextTooLong =
    !fixed && Array.from(context.trim()).length > claimContextLimit;
  const blocked =
    !current ||
    current.blocking_facts?.length ||
    (dateIssue && (dateIssue === "invalid" || !draft.confirmEarlyStart)) ||
    draft.thread?.sending ||
    stale ||
    missing ||
    !text.trim() ||
    contextTooLong ||
    (report && !attested) ||
    blockedUse(current);
  function update(patch: Partial<Draft>) {
    const changedProject =
      "dates" in patch ||
      "text" in patch ||
      "context" in patch ||
      "revision" in patch;
    change({
      ...draft,
      attested: false,
      ...(changedProject && { confirmEarlyStart: false }),
      ...patch,
    });
  }
  function cancel() {
    if (
      !hasChanges(draft) ||
      window.confirm(
        draft.thread?.answer || draft.thread?.history?.length
          ? "Discard your correction and conversation with Deep?"
          : "Discard your unsaved correction?",
      )
    ) {
      change();
      focusAt("master-block-" + entry.id);
    }
  }
  return (
    <form
      className="master-correction"
      onKeyDown={(e) => {
        if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
          e.preventDefault();
          if (!blocked) e.currentTarget.requestSubmit();
        }
        if (e.key === "Escape") {
          e.preventDefault();
          cancel();
        }
      }}
      onSubmit={(e) => {
        e.preventDefault();
        if (blocked) return;
        if (
          draft.thread?.answer?.trim() &&
          !window.confirm(
            "Save the wording above and discard your unsent reply?",
          )
        )
          return;
        save([
          {
            id: entry.id,
            action: "edit",
            ...(draft.editFact && { edit_fact: true }),
            ...(dateIssue === "early_start" && { confirm_early_start: true }),
            attest: true,
            text,
            use,
            ...(!fixed && { context, dates: dates || null }),
          },
        ]);
      }}
    >
      <textarea
        ref={field}
        className="master-writing"
        aria-label="Wording"
        autoFocus={!draft.thread?.initiallyOpen}
        required
        rows={1}
        maxLength={4000}
        value={text}
        onChange={(e) => update({ text: e.target.value })}
      />
      {discuss ? (
        <Clarification
          reason={discuss}
          thread={draft.thread ?? {}}
          text={text}
          change={(thread) => change({ ...draft, thread })}
          send={send}
          apply={(text) => {
            update({ text });
            field.current?.focus();
          }}
        />
      ) : (
        current?.reason && <p className="warning">{current.reason}</p>
      )}
      {current?.quote && current.quote !== current.text && (
        <details>
          <summary>Source text</summary>
          <blockquote>{current.quote}</blockquote>
        </details>
      )}

      {stale && (
        <div className="stack">
          <p className="warning">
            This résumé changed while you were editing.{" "}
            {current
              ? "Compare the latest saved version with your correction before saving."
              : "This block is no longer available. Copy your correction before closing."}
          </p>
          {current &&
          (entry.original !== undefined) !==
            (current.original !== undefined) ? (
            <p>
              The approved wording changed. Copy your correction and reopen the
              original fact or wording to review it.
            </p>
          ) : (
            current && (
              <>
                <Diff
                  before={describe(current)}
                  after={describe({ ...entry, text, context, dates })}
                />
                <p>Current use · {permission[current.use]}</p>
                <button
                  type="button"
                  className="secondary"
                  onClick={() =>
                    update({
                      revision,
                      entry: current,
                      use: current.use,
                      thread: { answer: draft.thread?.answer },
                    })
                  }
                >
                  Continue from latest version
                </button>
              </>
            )
          )}
        </div>
      )}
      {fixed ? (
        <small>
          Wording only · {permission[use]}. Fact permissions stay the same.
        </small>
      ) : (
        <details
          open={
            !entry.context ||
            !!dateIssue ||
            entry.status === "private" ||
            entry.status === "excluded" ||
            entry.context.length > claimContextLimit ||
            draft.editFact ||
            report
          }
        >
          <summary>Context, dates and permissions · {permission[use]}</summary>
          <div className="columns">
            <label>
              Employer or context
              <input
                required
                readOnly={inherited}
                maxLength={claimContextLimit}
                aria-invalid={contextTooLong}
                value={context}
                onChange={(e) => update({ context: e.target.value })}
              />
            </label>
            <label>
              Dates (optional)
              <input
                readOnly={inherited}
                maxLength={100}
                value={dates}
                onChange={(e) => update({ dates: e.target.value })}
              />
            </label>
          </div>
          {contextTooLong && (
            <p className="warning" role="alert">
              {inherited
                ? "Shorten the context on the parent heading first."
                : `Shorten the employer or context to ${claimContextLimit} characters or fewer.`}
            </p>
          )}
          {inherited && !contextTooLong && (
            <small>
              Edit the parent heading to change the context or dates.
            </small>
          )}
          <Usage value={use} change={(use) => update({ use })} />
        </details>
      )}
      {dateIssue && parent && !stale && (
        <ProjectDates
          issue={dateIssue}
          dates={dates}
          role={parent}
          checked={!!draft.confirmEarlyStart}
          confirm={(confirmEarlyStart) =>
            change({ ...draft, confirmEarlyStart })
          }
        />
      )}
      <small className="master-edit-hint">
        Saving confirms this is your statement.
        <span>
          <kbd>Ctrl / Cmd + Enter</kbd> Save <kbd>Esc</kbd> Cancel
        </span>
      </small>
      {report && (
        <label className="check">
          <input
            type="checkbox"
            required
            checked={attested}
            onChange={(e) => update({ attested: e.target.checked })}
          />
          I confirm this is my contribution
        </label>
      )}
      {missing && <p className="warning">{missing}</p>}
      <div className="master-tools" role="group" aria-label="Edit actions">
        <button
          type="button"
          className="ghost danger-text"
          title="Cancel edit"
          aria-label="Cancel edit"
          onClick={cancel}
        >
          <X size={18} />
        </button>
        <button
          type="submit"
          title="Save as my correction"
          aria-label="Save as my correction"
          disabled={!!blocked}
        >
          <Check size={18} />
        </button>
      </div>
    </form>
  );
}

function approvalLabel(entry: Entry, use: EvidenceUse) {
  if (entry.action === "remove") return "Approve removal";
  if (use === "resume") return "Approve for résumés";
  return use === "private" ? "Keep private" : "Approve for matching";
}

const statuses = {
  approved: "Approved",
  private: "Private",
  excluded: "Excluded",
  conflict: "Needs clarification",
  pending: "Needs your review",
};
const changes = {
  add: "New text",
  replace: "Replacement",
  remove: "Removal",
  move: "Move",
};

function Block({
  entry,
  localOnly,
  byId,
  save,
  onAdd,
  onStrengthen,
  edit,
  checked,
  toggle,
  editDisabled,
  revision,
  use,
  setUse,
}: {
  entry: Entry;
  byId: Map<string, Entry>;
  save: Save;
  edit: (options?: EditOptions) => void;
  checked: boolean;
  toggle: () => void;
  editDisabled: boolean;
  use: EvidenceUse;
  setUse: (use: EvidenceUse) => void;
  revision: string;
} & Pick<EditorProps, "onAdd" | "onStrengthen" | "localOnly">) {
  const {
    id,
    status,
    action,
    reason,
    previous,
    kind,
    source,
    ai,
    text,
    history,
    claim_id,
  } = entry;
  const review = needsReview(entry);
  const heading = kind === "heading";
  const parent = entry.parent_id && byId.get(entry.parent_id);
  const old = claim_id && byId.get(claim_id);
  const priorParent = old && old.parent_id && byId.get(old.parent_id);
  const originalFact =
    ai &&
    kind !== "summary" &&
    entry.facts.length === 1 &&
    entry.facts[0] !== text
      ? entry.facts[0]
      : "";
  const before = previous || (action === "remove" ? text : originalFact);
  const scope =
    heading &&
    ["project", "role"].includes(entry.category) &&
    !review &&
    status !== "excluded";
  const [open, setOpen] = useState(false);
  const [confirmedRevision, confirm] = useState<string>();
  const confirmed = confirmedRevision === revision;
  const dateIssue = projectDateIssue(entry, parent || undefined);
  const [confirmedStart, confirmStart] = useState<string>();
  const missing =
    open && status === "pending" ? missingParent([entry], byId) : "";
  const approve = approvalLabel(entry, use);
  const editable =
    !entry.removed &&
    action !== "remove" &&
    action !== "move" &&
    !blockedUse(entry);
  const resolve = status === "conflict" ? "Resolve" : "Edit";
  const compare =
    before || (entry.quote?.trim().replace(/^[-*•]\s+/, "") ?? "");
  const changedContext = review && old && old.context !== entry.context;
  const changedDates = review && old && old.dates !== entry.dates;
  const parts = useMemo(
    () =>
      review && compare && compare !== text && action !== "remove"
        ? differences(compare, text).proposed
        : [],
    [review, compare, text, action],
  );
  const pinpoint = parts.some((part) => part.changed && part.text.trim());
  const markAll = review && !pinpoint && !changedContext && !changedDates;
  const Line = heading ? "h4" : "div";
  const detailsLabel = review ? "Review suggestion" : "Details and history";
  return (
    <>
      <div className="master-line">
        <Line className={kind === "bullet" ? "master-bullet" : ""}>
          <span
            className="master-copy"
            data-editable={editable && !editDisabled}
            onClick={(event) => {
              const selection = window.getSelection();
              if (selection && !selection.isCollapsed) return;
              if (
                (event.target as Element).closest("mark") ||
                !editable ||
                editDisabled
              ) {
                setOpen(true);
                return;
              }
              let caret;
              if (
                selection?.anchorNode &&
                event.currentTarget.contains(selection.anchorNode)
              ) {
                const range = document.createRange();
                range.selectNodeContents(event.currentTarget);
                range.setEnd(selection.anchorNode, selection.anchorOffset);
                caret = range.toString().length;
              }
              edit({ caret });
            }}
          >
            {pinpoint ? (
              parts.map((part, i) =>
                part.changed ? <mark key={i}>{part.text}</mark> : part.text,
              )
            ) : markAll ? (
              <mark>{text}</mark>
            ) : (
              text
            )}
          </span>
        </Line>
        {(changedContext ||
          (entry.context &&
            entry.context !== text &&
            (!parent || entry.context !== parent.context))) && (
          <span className="master-context">
            {changedContext ? (
              <mark onClick={() => setOpen(true)}>
                {entry.context || "Context removed"}
              </mark>
            ) : (
              entry.context
            )}
          </span>
        )}
        {(changedDates ||
          (entry.dates && (!parent || entry.dates !== parent.dates))) && (
          <span className="master-dates">
            {changedDates ? (
              <mark onClick={() => setOpen(true)}>
                {entry.dates || "Dates removed"}
              </mark>
            ) : (
              entry.dates
            )}
          </span>
        )}
        {(status === "private" ||
          status === "excluded" ||
          checked ||
          action === "remove") && (
          <small>
            {checked
              ? "Selected"
              : action === "remove"
                ? "Proposed removal"
                : statuses[status]}
          </small>
        )}
      </div>
      <div className="master-tools" role="group" aria-label="Entry actions">
        {editable && (
          <button
            className="ghost"
            disabled={editDisabled}
            title={resolve}
            aria-label={resolve}
            onClick={() => edit()}
          >
            <Pencil size={16} />
          </button>
        )}
        <button
          className="ghost"
          title={detailsLabel}
          aria-label={detailsLabel}
          aria-expanded={open}
          onClick={() => {
            confirm(undefined);
            confirmStart(undefined);
            setOpen(!open);
          }}
        >
          <MessageSquareText size={16} />
        </button>
        {open && review && !(status === "conflict" && id === claim_id) && (
          <button
            className="ghost danger-text"
            title="Reject"
            aria-label="Reject"
            onClick={() => save([{ id, action: "reject", use: entry.use }])}
          >
            <X size={18} />
          </button>
        )}
        {open && status === "pending" && !blockedUse(entry) && (
          <button
            title={approve}
            aria-label={approve}
            disabled={
              !!missing ||
              !!entry.blocking_facts?.length ||
              dateIssue === "invalid" ||
              (dateIssue === "early_start" && confirmedStart !== revision) ||
              (entry.agent_report && !confirmed)
            }
            onClick={() =>
              save([
                {
                  id,
                  action: "approve",
                  use,
                  ...(entry.agent_report ? { attest: true } : {}),
                  ...(dateIssue === "early_start" && {
                    confirm_early_start: true,
                  }),
                },
              ])
            }
          >
            <Check size={18} />
          </button>
        )}
        {scope && (
          <>
            <button
              className="ghost"
              title="Add detail"
              aria-label="Add detail"
              onClick={() => onAdd(claim_id ?? id)}
            >
              <Plus size={16} />
            </button>
            <button
              className="ghost"
              title={"Strengthen this " + entry.category}
              aria-label={"Strengthen this " + entry.category}
              onClick={() => onStrengthen(claim_id ?? id)}
            >
              <Sparkles size={16} />
            </button>
          </>
        )}
      </div>
      {open && (
        <div className="master-notes">
          <div className="spread">
            <div className="row">
              <strong className="master-status">
                {ai && status === "pending"
                  ? "AI suggestion"
                  : statuses[status]}
              </strong>
              {heading && (
                <small>
                  {entry.category === "project" ? "Project" : "Role"}
                </small>
              )}
              {review && <small>{changes[action]}</small>}
              {entry.agent_report && <small>Agent report</small>}
              {kind === "stack" && !parent && (
                <small>Technology stack · No linked project</small>
              )}
            </div>
            {canGroup(entry, byId) &&
              !entry.blocking_facts?.length &&
              use === entry.use && (
                <label className="check">
                  <input
                    type="checkbox"
                    aria-label={"Select for approval · " + text}
                    checked={checked}
                    onChange={toggle}
                  />
                  Select for approval
                </label>
              )}
          </div>
          {action === "move" && (
            <p className="info">
              Move from{" "}
              {priorParent ? describe(priorParent) : "the previous position"} to{" "}
              {parent ? describe(parent) : "a standalone section"}.
            </p>
          )}
          {review && before && (
            <Diff before={before} after={action === "remove" ? "" : text} />
          )}
          {review &&
            old &&
            (entry.context !== old.context || entry.dates !== old.dates) && (
              <p>
                Previous context ·{" "}
                {[old.context, old.dates].filter(Boolean).join(" · ") || "None"}
              </p>
            )}
          {reason &&
            (!localOnly && editable && entry.can_clarify ? (
              <Question
                reason={reason}
                disabled={editDisabled}
                respond={() => edit({ thread: { initiallyOpen: true } })}
              />
            ) : (
              <p
                className={
                  status === "conflict" || status === "excluded"
                    ? "warning"
                    : ""
                }
              >
                {reason}
              </p>
            ))}
          {status === "conflict" && !reason && (
            <p className="warning">
              Which details can you confirm? Check the source and save your
              correction.
            </p>
          )}
          {entry.removed && (
            <button
              className="secondary"
              onClick={() => save([{ id, action: "approve", use: entry.use }])}
            >
              Restore to narrative
            </button>
          )}
          {status === "excluded" && !entry.removed && (
            <p>
              Check the source selection, linked evidence and permissions in
              your experience records.
            </p>
          )}
          <Evidence entry={entry} />
          <div className="spread master-source">
            <small>
              {source === "resume" ? "From your résumé" : readable(source)}
              {!review && " · " + permission[entry.use]}
            </small>
            <details>
              <summary>Source and history</summary>
              <div className="master-evidence">
                <p>{readable(source)}</p>
                {entry.quote && (!review || entry.quote === text) && (
                  <blockquote>{entry.quote}</blockquote>
                )}
                {history.length ? (
                  <ol>
                    {history.map((item, i) => (
                      <li key={i}>{item}</li>
                    ))}
                  </ol>
                ) : (
                  <small>No earlier changes</small>
                )}
                {!review && status !== "excluded" && (
                  <button
                    className="secondary danger-text"
                    onClick={() => {
                      if (
                        window.confirm(
                          claim_id
                            ? "Suspend this fact and stop using it in résumés immediately?"
                            : "Remove this wording from the master résumé and keep the cited facts?",
                        )
                      )
                        save([{ id, action: "dispute", use: entry.use }]);
                    }}
                  >
                    {claim_id ? "Dispute fact" : "Remove narrative"}
                  </button>
                )}
              </div>
            </details>
            {entry.original !== undefined && (
              <button
                className="secondary"
                disabled={editDisabled}
                onClick={() => edit({ editFact: true })}
              >
                Edit fact and permissions
              </button>
            )}
          </div>
          {dateIssue && parent && status === "pending" && (
            <ProjectDates
              issue={dateIssue}
              dates={entry.dates}
              role={parent}
              checked={confirmedStart === revision}
              confirm={(checked) =>
                confirmStart(checked ? revision : undefined)
              }
            />
          )}
          {status === "pending" && (
            <div className="end">
              {blockedUse(entry) ? (
                <p className="warning">
                  Review the original facts and their permissions before using
                  this wording for résumés.
                </p>
              ) : (
                <>
                  {action === "remove" && (
                    <p>
                      Remove this wording from the narrative. The underlying
                      fact stays in your records.
                    </p>
                  )}
                  {narrative(entry) ? (
                    <small>
                      {permission[use]} · Change permissions on the original
                      fact.
                    </small>
                  ) : (
                    action !== "remove" && <Usage value={use} change={setUse} />
                  )}
                  {entry.agent_report && (
                    <label className="check">
                      <input
                        type="checkbox"
                        checked={confirmed}
                        onChange={(e) =>
                          confirm(e.target.checked ? revision : undefined)
                        }
                      />
                      I confirm this is my contribution
                    </label>
                  )}
                  {missing && <p>{missing}</p>}
                </>
              )}
            </div>
          )}
        </div>
      )}
    </>
  );
}

function AskDeep({
  entries,
  revision,
  submit,
  close,
}: {
  entries: Entry[];
  revision: string;
  submit: (ids: string[], instruction: string) => void;
  close: () => void;
}) {
  const [instruction, setInstruction] = useState("");
  const [selection, setSelection] = useState<string[]>([]);
  const [scope, setScope] = useState("all");
  const [base, setBase] = useState(revision);
  useUnsaved(!!instruction);
  const eligible = entries.filter(canAsk);
  const byId = new Map(entries.map((e) => [e.id, e]));
  function belongsTo(entry: Entry, id: string) {
    const visited = new Set<string>();
    let parent = entry.parent_id;
    while (parent && !visited.has(parent)) {
      if (parent === id) return true;
      visited.add(parent);
      parent = byId.get(parent)?.parent_id ?? null;
    }
    return false;
  }
  const groups = entries.filter(
    (e) =>
      e.kind === "heading" && eligible.some((item) => belongsTo(item, e.id)),
  );
  const chosen = eligible.filter(
    (e) =>
      scope === "all" ||
      (scope === "custom" ? selection.includes(e.id) : belongsTo(e, scope)),
  );
  const stale = base !== revision;
  const personal = /\S+@\S+\.\S+|(?:\+?\d[ ().-]*){10,}|https?:\/\//i.test(
    instruction,
  );
  function cancel() {
    if (!instruction || window.confirm("Discard your request to Deep?")) {
      close();
      window.requestAnimationFrame(() => focusAt("master-ask"));
    }
  }
  return (
    <form
      className="inset stack"
      onSubmit={(e) => {
        e.preventDefault();
        if (
          chosen.length &&
          chosen.length <= 250 &&
          instruction.trim() &&
          !personal &&
          !stale
        )
          submit(
            chosen.map((e) => e.claim_id ?? e.id),
            instruction.trim(),
          );
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          cancel();
        }
      }}
    >
      <label>
        Ask Deep about
        <select
          autoFocus
          value={scope}
          onChange={(e) => setScope(e.target.value)}
        >
          <option value="all">Whole approved master</option>
          <option value="custom">Selected details</option>
          {groups.map((e) => (
            <option key={e.id} value={e.id}>
              {describe(e)}
            </option>
          ))}
        </select>
      </label>
      {scope === "custom" ? (
        <fieldset>
          <legend>Choose approved details</legend>
          {eligible.map((entry) => (
            <label className="check" key={entry.id}>
              <input
                type="checkbox"
                checked={selection.includes(entry.id)}
                onChange={(e) =>
                  setSelection(
                    e.target.checked
                      ? [...selection, entry.id]
                      : selection.filter((id) => id !== entry.id),
                  )
                }
              />
              {describe(entry)}
            </label>
          ))}
        </fieldset>
      ) : (
        <details>
          <summary>Included details ({chosen.length})</summary>
          <ul>
            {chosen.map((e) => (
              <li key={e.id}>{describe(e)}</li>
            ))}
          </ul>
        </details>
      )}
      <label>
        What should Deep change?
        <textarea
          rows={3}
          required
          maxLength={2000}
          value={instruction}
          aria-invalid={personal}
          aria-describedby="master-request-help"
          placeholder="Explain why we added retries and shorten this paragraph."
          onChange={(e) => setInstruction(e.target.value)}
        />
      </label>
      <p className={personal ? "warning" : ""} id="master-request-help">
        Leave out personal details, links and private material. Deep receives
        your request and {chosen.length} approved{" "}
        {chosen.length === 1 ? "detail" : "details"} for drafting and
        verification. Requests may incur charges. Review each change before it
        takes effect.
      </p>
      {stale && (
        <div className="warning spread">
          Your résumé changed. Check the included details again.
          <button
            type="button"
            className="secondary"
            onClick={() => setBase(revision)}
          >
            Use current selection
          </button>
        </div>
      )}
      {chosen.length > 250 && (
        <p className="warning">Narrow the selection to 250 details or fewer.</p>
      )}
      {!chosen.length && <p>Select at least one approved detail.</p>}
      <div className="end">
        <button className="ghost" type="button" onClick={cancel}>
          Cancel request
        </button>
        <button
          disabled={
            personal ||
            chosen.length > 250 ||
            !chosen.length ||
            !instruction.trim() ||
            stale
          }
        >
          Request suggestions
        </button>
      </div>
    </form>
  );
}

function jump(id: string) {
  focusAt("master-" + id, id.startsWith("block-") ? "start" : "nearest");
}

function SectionPicker({
  sections,
  activeLine,
  select,
}: {
  sections: Section[];
  activeLine: string;
  select: (id: string) => void;
}) {
  function goTo(id: string) {
    select(id);
    jump("block-" + id);
  }
  return (
    <div>
      <label className="master-picker">
        Go to section
        <select value="" onChange={(e) => goTo(e.target.value)}>
          <option value="" disabled>
            Choose a section
          </option>
          {sections.map((section) => (
            <option key={section.id} value={section.entries[0].id}>
              {section.label}
            </option>
          ))}
        </select>
      </label>
      <div
        className="master-outline"
        role="navigation"
        aria-label="Résumé sections"
      >
        <strong>Sections</strong>
        {sections.map(({ id, label, entries }) => {
          const count = entries.filter(needsReview).length;
          const heading = entries[0].kind === "heading" ? entries[0] : null;
          return (
            <button
              key={id}
              className="ghost"
              aria-current={
                entries.some((e) => e.id === activeLine)
                  ? "location"
                  : undefined
              }
              onClick={() => goTo(entries[0].id)}
            >
              <span>
                {heading?.text ?? label}
                {heading && (
                  <small>
                    {[heading.context, heading.dates]
                      .filter(Boolean)
                      .join(" · ")}
                  </small>
                )}
              </span>
              {count > 0 && (
                <span
                  className="master-count"
                  aria-label={count + " to review"}
                >
                  {count}
                </span>
              )}
            </button>
          );
        })}
        <button className="ghost" onClick={() => jump("top")}>
          <ArrowUp size={16} aria-hidden />
          Back to top
        </button>
      </div>
    </div>
  );
}

async function download(bundle: boolean) {
  const file = await api<Blob>(
    bundle ? "/experience/bundle" : "/experience/master.md",
  );
  const link = document.createElement("a");
  link.href = URL.createObjectURL(file);
  link.download = bundle ? "master-resume.zip" : "master-resume.md";
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

export function MasterEditor({
  editingId,
  onEdit,
  data,
  run,
  patch,
  onAdd: add,
  onStrengthen,
  active,
  localOnly,
}: EditorProps) {
  const [workspace, setWorkspace] = useState<Workspace>();
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [working, setWorking] = useState("");
  const [note, setNote] = useState("");
  const [refreshKey, setRefreshKey] = useState(0);
  const refresh = useCallback(() => setRefreshKey((n) => n + 1), []);
  const [drafts, setDrafts] = useState(new Map<string, Draft>());
  const draft = editingId ? drafts.get(editingId) : undefined;
  const unsaved = new Map([...drafts].filter(([, value]) => hasChanges(value)));
  const unfinished = !!draft || unsaved.size > 0;
  const [ask, setAsk] = useState(false);
  const [preview, setPreview] = useState(false);
  const [downloadOpen, setDownloadOpen] = useState(false);
  const [selection, setSelection] = useState<{
    revision: string;
    ids: string[];
  }>();
  const [permissions, setPermissions] = useState<{
    revision: string;
    values: Record<string, EvidenceUse>;
  }>();
  // Keep the previous toolbar in place until the click lands. Moving it on
  // pointer-down shifts the next line out from under a tap on small screens.
  const [activeLine, setActiveLine] = useState("");
  const [reviewLink, setReviewLink] = useState<{ from: string; to: string }>();
  const [cursor, setCursor] = useState("");
  const request = useRef<AbortController | undefined>(undefined);
  const [destination, setDestination] = useState<
    string | { following: string[]; from?: string }
  >("");
  useUnsaved(unfinished || !!working);

  // Only skip the claims patch produced by this exact save. A new source,
  // profile, refresh or return to the editor must still reload permissions.
  const savedPatch = useRef<
    (EditorProps["data"] & { refreshKey: number }) | undefined
  >(undefined);
  useEffect(() => {
    const saved = savedPatch.current;
    savedPatch.current = undefined;
    if (!active) return;
    if (
      saved &&
      saved.claims === data.claims &&
      saved.docs === data.docs &&
      saved.profile === data.profile &&
      saved.refreshKey === refreshKey
    )
      return;
    const controller = new AbortController();
    request.current = controller;
    setLoading(true);
    void api<Workspace>(
      "/experience/workspace",
      undefined,
      "GET",
      controller.signal,
    )
      .then((result) => {
        if (controller.signal.aborted) return;
        if (!Array.isArray(result.blocks))
          throw new Error("Unable to load your résumé.");
        setWorkspace(result);
        setError("");
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(message(e));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [active, data.claims, data.docs, data.profile, refreshKey]);

  const sections = useMemo(() => outline(workspace?.blocks ?? []), [workspace]);
  const blocks = sections.flatMap((section) => section.entries);
  const byId = new Map(blocks.map((entry) => [entry.id, entry]));
  const revision = workspace?.revision ?? "";
  const overrides =
    permissions?.revision === revision ? permissions.values : {};
  const selected = selection?.revision === revision ? selection.ids : [];
  const pending = blocks.filter(needsReview);
  const queue = reviewQueue(pending, byId, overrides, workspace?.skipped);
  const ready = readyForApproval(byId, overrides, workspace?.skipped);
  const canRequest = !localOnly && blocks.some(canAsk);
  function updateDraft(next: Draft) {
    setDrafts((current) => new Map(current).set(next.entry.id, next));
  }
  function startEdit(
    entry: Entry,
    { editFact = false, caret, thread }: EditOptions = {},
  ) {
    const previous = unsaved.get(entry.id);
    const next: Draft = previous
      ? {
          ...previous,
          caret,
          thread: {
            ...previous.thread,
            initiallyOpen: thread?.initiallyOpen,
          },
        }
      : {
          entry,
          revision,
          editFact,
          caret,
          thread,
          text: editFact ? (entry.original ?? entry.text) : entry.text,
          context: entry.context,
          dates: entry.dates ?? "",
          use: overrides[entry.id] ?? entry.use,
          attested: false,
        };
    // Keep changed text independently of which single editor is visible.
    setDrafts(new Map(unsaved).set(entry.id, next));
    onEdit(entry.id);
  }
  function finishEdit() {
    if (!draft) return;
    setDrafts((current) => {
      const next = new Map(current);
      next.delete(draft.entry.id);
      return next;
    });
    onEdit(undefined);
  }
  const openReview = useCallback((id: string) => {
    setActiveLine(id);
    const article = document.getElementById("master-block-" + id);
    article
      ?.querySelector<HTMLButtonElement>(
        '.master-tools [aria-expanded="false"]',
      )
      ?.click();
    setDestination("block-" + id);
  }, []);
  useEffect(() => {
    if (!destination || working) return;
    if (!active || typeof destination === "string") {
      if (active && typeof destination === "string") jump(destination);
      setDestination("");
      return;
    }
    // Resolve against the saved outline, once the review controls are enabled.
    const targets = queue.length ? queue : pending;
    const available = new Set(targets.map((entry) => entry.id));
    const origin = byId.get(destination.from ?? "");
    const linked = origin?.blocking_facts?.find(
      ({ id }) => id && available.has(id),
    )?.id;
    const id =
      origin && available.has(origin.id)
        ? origin.id
        : (linked ??
          destination.following.find((id) => available.has(id)) ??
          targets[0]?.id);
    if (!id) return setDestination("feedback");
    if (origin && id === linked) setReviewLink({ from: origin.id, to: id });
    setCursor(id);
    openReview(id);
  }, [destination, working, active, queue, pending, byId, openReview]);
  function onAdd(targetId?: string) {
    if (
      (unfinished || ask) &&
      !window.confirm("Leave your unfinished edit to add experience?")
    )
      return;
    add(targetId);
  }
  function reviewNext() {
    const targets = queue.length ? queue : pending;
    const index = targets.findIndex((entry) => entry.id === cursor);
    const id = targets[(index + 1) % targets.length].id;
    setCursor(id);
    setPreview(false);
    if (!queue.length) return openReview(id);
    setActiveLine(id);
    setDestination("block-" + id);
  }
  function perform(label: string, operation: () => Promise<void>) {
    run(label, async () => {
      setWorking(label);
      setNote("");
      setError("");
      try {
        await operation();
      } catch (e) {
        if (e instanceof ApiError && [401, 428].includes(e.status)) throw e;
        setDestination("feedback");
        if (e instanceof ApiError && e.status === 409) {
          setNote(e.message + " Check the latest version before trying again.");
          refresh();
        } else setError(message(e));
      } finally {
        setWorking("");
      }
    });
  }
  function save(decisions: Decision[], approveAll = false) {
    perform("Saving decisions", async () => {
      const result = await api<Workspace>("/experience/decisions", {
        revision,
        decisions,
        ...(approveAll && { approve_all: true }),
      });
      request.current?.abort();
      setLoading(false);
      setWorkspace(result);
      setSelection(undefined);
      const edited = decisions.some((d) => d.action === "edit");
      if (edited) finishEdit();
      const merged = Object.keys(result.merged ?? {}).length;
      const saved = decisions.filter(
        ({ id }) => !result.skipped?.[id] && !result.merged?.[id],
      ).length;
      setNote(
        (approveAll ? `Approved ${saved}. ` : merged ? "" : "Saved. ") +
          (merged
            ? `Merged ${merged} ${merged === 1 ? "duplicate" : "duplicates"}. Kept existing wording and permissions. `
            : "") +
          result.pending +
          " left to review.",
      );
      const originals = new Set(
        decisions.map(
          ({ id }) => result.merged?.[id] ?? byId.get(id)?.claim_id ?? id,
        ),
      );
      const target =
        result.blocks.find((e) => originals.has(e.id)) ??
        result.blocks.find(needsReview);
      const linked =
        reviewLink &&
        !approveAll &&
        decisions.some((d) => d.id === reviewLink.to) &&
        result.blocks.some((e) => e.id === reviewLink.from);
      if (linked) setReviewLink(undefined);
      const last = decisions.at(-1);
      if (
        !approveAll &&
        !draft &&
        result.pending &&
        last?.action === "approve" &&
        byId.get(last.id)?.status === "pending"
      ) {
        // Approving a proposal can replace its ID. Keep the following entries
        // in reading order so we can continue even when the original is gone.
        const index = pending.findIndex((entry) => entry.id === last.id);
        setDestination({
          following: pending.slice(index + 1).map((entry) => entry.id),
          from: linked ? reviewLink.from : undefined,
        });
      } else if (linked) {
        setActiveLine(reviewLink.from);
        setDestination("block-" + reviewLink.from);
      } else {
        setDestination(
          !approveAll && target ? "block-" + target.id : "feedback",
        );
      }
      const claims = await api<Data["claims"]>("/claims");
      savedPatch.current = {
        claims,
        docs: data.docs,
        profile: data.profile,
        refreshKey,
      };
      patch({ claims });
    });
  }
  function submit(ids: string[], instruction: string) {
    perform("Requesting suggestions", async () => {
      const result = await api<Workspace>("/experience/ask", {
        revision,
        ids,
        instruction,
      });
      request.current?.abort();
      setLoading(false);
      setWorkspace(result);
      setAsk(false);
      const first = result.blocks.find(
        (e) => needsReview(e) && !byId.has(e.id),
      );
      setDestination(first ? "block-" + first.id : "feedback");
      setNote(
        result.pending
          ? "Deep finished. Review the proposed changes below."
          : "Deep returned no new changes.",
      );
    });
  }
  function reply(draft: Draft) {
    const answer = draft.thread?.answer?.trim();
    if (!answer || draft.thread?.sending || draft.revision !== revision) return;
    const history = draft.thread?.history ?? [];
    const pending = { answer, history, sending: true };
    function finish(thread: Thread) {
      setDrafts((current) => {
        const active = current.get(draft.entry.id);
        if (active?.thread !== pending) return current;
        return new Map(current).set(draft.entry.id, { ...active, thread });
      });
    }
    run("Waiting for Deep", async () => {
      updateDraft({ ...draft, thread: pending });
      try {
        const result = await api<DeepReply>("/experience/clarify", {
          revision,
          id: draft.entry.id,
          wording: draft.text,
          answer,
          history: history.slice(-6),
        });
        finish({ history: [...history, { answer, ...result }] });
      } catch (e) {
        finish({ answer, history, error: message(e) });
        if (e instanceof ApiError && e.status === 409) refresh();
        if (e instanceof ApiError && [401, 428].includes(e.status)) throw e;
      }
    });
  }
  function correction(entry?: Entry) {
    return (
      draft && (
        <Correction
          draft={draft}
          change={(next) => (next ? updateDraft(next) : finishEdit())}
          current={entry}
          parent={byId.get(draft.entry.parent_id ?? "")}
          send={localOnly ? undefined : () => reply(draft)}
          revision={revision}
          save={save}
          missing={entry ? missingParent([entry], byId) : ""}
        />
      )
    );
  }
  return (
    <div className="master-editor stack" id="master-top" tabIndex={-1}>
      <div className="spread">
        <div>
          <h2>Master résumé</h2>
          {workspace && (
            <p>
              {workspace.approved} approved · {pending.length} to review
            </p>
          )}
        </div>
        <div className="end">
          <button
            className={pending.length ? "secondary" : ""}
            onClick={() => onAdd()}
          >
            <Plus size={16} aria-hidden />
            Add experience
          </button>
          {!!pending.length && (
            <button onClick={reviewNext}>
              {queue.length ? "Review next" : "Review blockers"} (
              {pending.length})
              <ArrowDown size={16} aria-hidden />
            </button>
          )}
        </div>
      </div>
      <Sessions
        localOnly={localOnly}
        active={active}
        refresh={refresh}
        onAdd={onAdd}
        run={run}
      />
      {loading && (
        <p role="status">
          {workspace ? "Updating résumé…" : "Loading résumé…"}
        </p>
      )}
      {working && <p role="status">{working}…</p>}
      {(note || error) && (
        <div tabIndex={-1} id="master-feedback" className="stack">
          {note && (
            <div className="info" role="status">
              {note}
            </div>
          )}
          {error && (
            <ErrorNotice message={error}>
              <button className="secondary" onClick={refresh}>
                Reload résumé
              </button>
            </ErrorNotice>
          )}
        </div>
      )}
      {workspace && (
        <fieldset className="stack" disabled={!!working} aria-busy={!!working}>
          {!!blocks.length && (
            <div className="master-commands">
              <button
                className="secondary"
                disabled={!!draft || (!preview && !workspace.approved)}
                aria-pressed={preview}
                onClick={() => setPreview(!preview)}
              >
                {preview ? (
                  <Pencil size={16} aria-hidden />
                ) : (
                  <Eye size={16} aria-hidden />
                )}
                {preview ? "Back to editing" : "Preview approved résumé"}
              </button>
              <button className="secondary" onClick={() => onStrengthen()}>
                Strengthen my profile
              </button>
              <button
                className="secondary"
                id="master-ask"
                disabled={!canRequest || ask}
                onClick={() => setAsk(true)}
              >
                <Sparkles size={16} aria-hidden />
                Ask Deep
              </button>
              <button
                className="secondary"
                aria-controls="master-download"
                aria-expanded={downloadOpen}
                onClick={() => setDownloadOpen(!downloadOpen)}
              >
                <Download size={16} aria-hidden />
                Download
              </button>
            </div>
          )}
          {!canRequest && !!blocks.length && (
            <p>
              {localOnly
                ? "Connect a provider to ask Deep for changes."
                : "Approve a detail or skill for résumés to use Ask Deep across entries."}
            </p>
          )}
          {ask && !localOnly && (
            <AskDeep
              entries={blocks}
              revision={revision}
              submit={submit}
              close={() => setAsk(false)}
            />
          )}
          <div
            className="inset stack"
            id="master-download"
            hidden={!downloadOpen}
          >
            {workspace.approved ? (
              <>
                <p>
                  {workspace.approved} approved ·{" "}
                  {Math.max(0, blocks.length - workspace.approved)} omitted.
                  Pending edits keep the last approved wording in use.
                </p>
                <div className="row">
                  <button
                    onClick={() =>
                      perform("Downloading master", () => download(false))
                    }
                  >
                    Download approved master
                  </button>
                  <button
                    className="secondary"
                    onClick={() =>
                      perform("Downloading bundle", () => download(true))
                    }
                  >
                    Download approved Markdown bundle
                  </button>
                </div>
              </>
            ) : (
              <div className="spread">
                <p>No approved résumé content yet.</p>
                {!pending.length && blocks.length > 0 && (
                  <button
                    className="secondary"
                    onClick={() => jump("block-" + blocks[0].id)}
                  >
                    Check use and sources
                  </button>
                )}
                {!!pending.length && (
                  <button className="secondary" onClick={reviewNext}>
                    {queue.length ? "Review a block" : "Show blockers"}
                  </button>
                )}
              </div>
            )}
          </div>
          {[...unsaved.values()].map(({ entry }) =>
            entry.id !== editingId && !byId.has(entry.id) ? (
              <button
                key={entry.id}
                className="secondary"
                disabled={!!draft?.thread?.sending}
                onClick={() => startEdit(entry)}
              >
                Recover unsaved edit · {entry.text}
              </button>
            ) : null,
          )}
          {draft && !byId.has(draft.entry.id) && correction()}
          {!blocks.length ? (
            <p className="empty-state">
              Your draft will appear here. Add a job, project or skill to get
              started.
            </p>
          ) : preview ? (
            <div className="master-paper master-approved">
              <Suspense fallback={<p role="status">Rendering résumé…</p>}>
                <Markdown
                  skipHtml
                  allowedElements={[
                    "h1",
                    "h2",
                    "h3",
                    "h4",
                    "h5",
                    "h6",
                    "p",
                    "ul",
                    "ol",
                    "li",
                    "strong",
                    "em",
                    "code",
                  ]}
                  unwrapDisallowed
                >
                  {workspace.markdown}
                </Markdown>
              </Suspense>
            </div>
          ) : (
            <div className="master-page">
              <SectionPicker
                sections={sections}
                activeLine={activeLine}
                select={setActiveLine}
              />
              <div className="master-paper">
                {!!pending.length && (
                  <div className="master-review-bar">
                    <div className="master-key">
                      <span>Needs review</span>
                      <span>Conflict</span>
                      <div>Select underlined text to review.</div>
                    </div>
                    {!!ready.length && (
                      <button
                        className="secondary"
                        disabled={loading || unfinished}
                        title="Approve eligible entries in all sections with their current permissions"
                        onClick={() => save(approvals(ready), true)}
                      >
                        <CheckCheck size={16} aria-hidden />
                        Approve all ({ready.length})
                      </button>
                    )}
                  </div>
                )}
                {sections.map(({ id, name, entries }, i) => {
                  const groupIds = entries.map((e) => e.id);
                  const picked = selected.filter((key) =>
                    groupIds.includes(key),
                  );
                  function choose(ids: string[]) {
                    setSelection({
                      revision,
                      ids: [
                        ...selected.filter((key) => !groupIds.includes(key)),
                        ...ids,
                      ],
                    });
                  }
                  return (
                    <section
                      key={id}
                      id={"master-" + id}
                      tabIndex={-1}
                      aria-label={sections[i].label}
                    >
                      {sections[i - 1]?.name !== name && <h3>{name}</h3>}
                      {entries.map((entry) => {
                        const checked = picked.includes(entry.id);
                        return (
                          <article
                            className="master-block"
                            tabIndex={0}
                            key={entry.id}
                            id={"master-block-" + entry.id}
                            aria-label={entry.text}
                            aria-description={statuses[entry.status]}
                            data-active={activeLine === entry.id}
                            onClickCapture={() => setActiveLine(entry.id)}
                            onFocus={(event) => {
                              if (event.target.matches(":focus-visible"))
                                setActiveLine(entry.id);
                            }}
                            onKeyDown={(event) => {
                              if (
                                event.key === "Escape" &&
                                !event.defaultPrevented
                              ) {
                                const toggle =
                                  event.currentTarget.querySelector<HTMLButtonElement>(
                                    '.master-tools [aria-expanded="true"]',
                                  );
                                if (toggle) {
                                  event.preventDefault();
                                  toggle.click();
                                  event.currentTarget.focus({
                                    preventScroll: true,
                                  });
                                }
                                return;
                              }
                              if (
                                event.target !== event.currentTarget ||
                                event.key !== "Enter"
                              )
                                return;
                              event.preventDefault();
                              event.currentTarget
                                .querySelector<HTMLButtonElement>(
                                  needsReview(entry)
                                    ? ".master-tools [aria-expanded]"
                                    : ".master-tools button:enabled",
                                )
                                ?.click();
                            }}
                            data-status={entry.status}
                            data-kind={entry.kind}
                            data-nested={
                              !!entry.parent_id &&
                              byId.get(entry.parent_id)?.category === "project"
                            }
                          >
                            {reviewLink?.to === entry.id &&
                              draft?.entry.id !== entry.id &&
                              byId.has(reviewLink.from) && (
                                <button
                                  type="button"
                                  className="ghost master-back"
                                  onClick={() => {
                                    openReview(reviewLink.from);
                                    setReviewLink(undefined);
                                  }}
                                >
                                  <ArrowUp size={14} aria-hidden />
                                  {byId.get(reviewLink.from)?.kind === "summary"
                                    ? "Back to overview"
                                    : "Back to suggestion"}
                                </button>
                              )}
                            {workspace.skipped?.[entry.id] &&
                              !entry.blocking_facts?.length && (
                                <p className="warning">
                                  {workspace.skipped[entry.id]}
                                </p>
                              )}
                            {draft?.entry.id === entry.id ? (
                              correction(entry)
                            ) : (
                              <Block
                                entry={entry}
                                localOnly={localOnly}
                                byId={byId}
                                revision={revision}
                                save={save}
                                onAdd={onAdd}
                                onStrengthen={onStrengthen}
                                checked={checked}
                                editDisabled={!!draft?.thread?.sending}
                                use={overrides[entry.id] ?? entry.use}
                                setUse={(use) => {
                                  choose(
                                    picked.filter((key) => key !== entry.id),
                                  );
                                  setPermissions({
                                    revision,
                                    values: { ...overrides, [entry.id]: use },
                                  });
                                }}
                                toggle={() =>
                                  choose(
                                    checked
                                      ? picked.filter((key) => key !== entry.id)
                                      : [...picked, entry.id],
                                  )
                                }
                                edit={(options) => {
                                  choose(
                                    picked.filter((key) => key !== entry.id),
                                  );
                                  startEdit(entry, options);
                                }}
                              />
                            )}
                            {entry.id !== editingId &&
                              unsaved.has(entry.id) && (
                                <small>Unsaved edit</small>
                              )}
                            <ApprovalBlockers
                              entry={entry}
                              byId={byId}
                              visit={(id) => {
                                setReviewLink({ from: entry.id, to: id });
                                openReview(id);
                              }}
                            />
                          </article>
                        );
                      })}
                      <ReviewGroup
                        entries={entries.filter(
                          (e) =>
                            e.id !== draft?.entry.id &&
                            (!overrides[e.id] || overrides[e.id] === e.use),
                        )}
                        byId={byId}
                        save={save}
                        selected={picked}
                        change={choose}
                      />
                    </section>
                  );
                })}
                <button
                  className="ghost master-return"
                  onClick={() => jump("top")}
                >
                  <ArrowUp size={16} aria-hidden />
                  Back to top
                </button>
              </div>
            </div>
          )}
        </fieldset>
      )}
    </div>
  );
}
