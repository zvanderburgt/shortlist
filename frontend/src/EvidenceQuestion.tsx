import { useEffect, useId, useRef, useState } from "react";
import { api, Claim, date, EvidenceUse, Run } from "./api";

const prompts: Record<string, string> = {
  ownership:
    "What were you personally responsible for, and what did others do?",
  scale:
    "What changed as a result? Include scale or measurable outcomes only if known.",
  decision: "What problem did you solve, and why did you choose that approach?",
  validation: "How did you test or verify the result?",
  operations: "What happened after delivery? What support did you provide?",
  collaboration: "Who did you work with, and what did you decide together?",
  methods: "Which methods or tools did you use, and for what purpose?",
  on_call:
    "Did you participate in a formal on-call rotation, or provide routine support?",
};

export function answered(scope: Claim, topic: string, claims: Claim[]) {
  const a = scope.experience?.answers?.[topic];
  return (
    !!a &&
    (a.state !== "answered" ||
      claims.some((c) => c.verified_by_user && a.ids?.includes(c.id)))
  );
}

export function topics(scope: Claim, claims: Claim[], roles: string[]) {
  const work = [
    scope.claim_text,
    ...claims
      .filter(
        (c) =>
          (c.parent_id === scope.id || c.experience?.anchor === scope.id) &&
          c.verified_by_user &&
          c.kind !== "heading",
      )
      .map((c) => c.claim_text),
  ].join(" ");
  const technical = /software|developer|devops|backend|site reliability/i.test(
    [...roles, scope.claim_text].join(" "),
  );
  const priority = [
    "ownership",
    "scale",
    technical ? "validation" : "methods",
    "decision",
    "collaboration",
    "operations",
  ];
  if (technical && /support|incident|production/i.test(work))
    priority.splice(2, 0, "on_call");
  const covered: Record<string, RegExp> = {
    ownership: /\b(led|owned|assisted|sole|solo|co-designed)\b/i,
    scale:
      /\d+\s*(%|users|customers|patients|accounts|clients|requests|vendors?|files?|queues?|items?)/i,
    validation: /\b(tested|verified|audited|tests)\b/i,
    on_call: /on[- ]call/i,
  };
  const reopened = (scope.experience?.answer_history ?? [])
    .map((answer) => answer.topic)
    .reverse();
  return [...new Set([...reopened, ...priority])]
    .filter(
      (t) =>
        !answered(scope, t, claims) &&
        (reopened.includes(t) || !covered[t]?.test(work)),
    )
    .slice(0, 3);
}

export function Usage({
  value,
  change,
}: {
  value: EvidenceUse;
  change: (v: EvidenceUse) => void;
}) {
  return (
    <label>
      Allow use for
      <select
        value={value}
        onChange={(e) => change(e.target.value as EvidenceUse)}
      >
        <option value="private">Private record only</option>
        <option value="local">Local matching only</option>
        <option value="matching">Local and AI matching, not resumes</option>
        <option value="resume">Matching, AI tailoring and resumes</option>
      </select>
    </label>
  );
}

const focusedQuestions: Record<string, string> = {
  "AI validation":
    "If you used an AI coding tool here, what change did you check and how did you test or correct it?",
  testing:
    "Which behavior did you test and what would a failure have affected?",
  security:
    "What security risk did you check and how did you verify the result?",
  performance:
    "What performance issue did you address and what changed? Include measurements only if known.",
  integrations:
    "Which systems did you connect and how did you handle failures?",
  "data modeling": "What data model or schema decision did you make and why?",
};

type Actions = { run: Run; update: (claims: Claim[]) => void };
export function EvidenceQuestion({
  scope,
  source,
  topic,
  focus,
  answer,
  setAnswer,
  run,
  update,
  done,
}: Actions & {
  scope: Claim;
  source: Claim;
  topic: string;
  focus?: string;
  answer: string;
  setAnswer: (value: string) => void;
  done: (state: string, use: EvidenceUse) => void;
}) {
  const [mode, setMode] = useState<"write" | "review" | "deny">("write");
  const [use, setUse] = useState<EvidenceUse>("private");
  const [busy, setBusy] = useState(false);
  const [routineOnly, setRoutineOnly] = useState(false);
  const context = scope.claim_text + " " + scope.employer_or_context;
  const prompt =
    (focus && focusedQuestions[focus]) ||
    (topic !== "scale"
      ? prompts[topic]
      : /nurse|clinic|health|caregiver/i.test(context)
        ? "What caseload or improvement can you describe without identifying patients?"
        : /sales|account executive/i.test(context)
          ? "How large was your portfolio, and what changed for customers?"
          : /electrician|trades|construction/i.test(context)
            ? "How many sites or installations did you handle, and what improved?"
            : prompts.scale);
  const hint = useId();
  const field = useRef<HTMLTextAreaElement>(null);
  function save(state: string) {
    if (busy) return;
    run("Saving experience answer", async () => {
      setBusy(true);
      try {
        const result = await api<Claim[]>(
          `/claims/${scope.id}/answers`,
          {
            topic,
            state,
            use,
            facts:
              state === "answered"
                ? answer
                    .split("\n")
                    .map((s) => s.trim())
                    .filter(Boolean)
                : [],
            phrase:
              state === "denied"
                ? answer.trim()
                : state === "answered" && routineOnly
                  ? "on-call"
                  : "",
            updated_at: scope.updated_at,
          },
          "PUT",
        );
        setAnswer("");
        update(result);
        done(state, use);
      } finally {
        setBusy(false);
      }
    });
  }
  return (
    <fieldset className="stack evidence-question" disabled={busy}>
      <legend>
        {scope.employer_or_context} ·{" "}
        {scope.kind === "heading" ? scope.claim_text : scope.category}
      </legend>
      {source.kind !== "heading" && <small>{source.claim_text}</small>}
      <label>
        {mode === "deny"
          ? "Exact phrase to exclude for this work"
          : mode === "review"
            ? "Check each fact · one per line"
            : prompt}
        <textarea
          ref={field}
          aria-describedby={hint}
          rows={3}
          maxLength={mode === "deny" ? 120 : 4000}
          value={answer}
          onChange={(e) => setAnswer(e.target.value)}
        />
      </label>
      <small id={hint}>
        {mode === "deny"
          ? "Matching details are excluded from future use here, not from other roles. This is a phrase filter, not a synonym check."
          : mode === "review"
            ? "Edit or remove anything inaccurate. Each remaining line becomes a verified fact, not a change to an existing resume."
            : "Use your own words. No need to write a resume. Keep confidential details out. Drafts stay on this device until you confirm."}
      </small>
      {mode === "review" && topic === "on_call" && (
        <label className="check">
          <input
            type="checkbox"
            checked={routineOnly}
            onChange={(e) => setRoutineOnly(e.target.checked)}
          />
          Routine support only · exclude “on-call” for this work
        </label>
      )}
      {mode === "review" && <Usage value={use} change={setUse} />}
      <div className="row">
        {mode === "write" ? (
          <>
            <button
              disabled={!answer.trim()}
              onClick={() => {
                setAnswer(
                  answer.trim().replace(/([.!?])\s+(?=[A-Z])/g, "$1\n"),
                );
                setMode("review");
                field.current?.focus();
              }}
            >
              Review facts
            </button>
            <button
              className="secondary"
              disabled={!!answer.trim()}
              onClick={() => {
                setMode("deny");
                if (topic === "on_call") setAnswer("on-call");
                field.current?.focus();
              }}
            >
              Not part of my work
            </button>
            <button
              className="secondary"
              disabled={!!answer.trim()}
              onClick={() => save("unknown")}
            >
              I don’t know
            </button>
            <button
              className="secondary"
              disabled={!!answer.trim()}
              onClick={() => save("skipped")}
            >
              Skip until reopened
            </button>
          </>
        ) : (
          <>
            <button
              disabled={!answer.trim()}
              onClick={() => save(mode === "deny" ? "denied" : "answered")}
            >
              {mode === "deny"
                ? "Save exclusion"
                : use === "private"
                  ? "Save privately"
                  : use === "resume"
                    ? "Confirm for résumés"
                    : "Confirm facts"}
            </button>
            <button
              className="secondary"
              onClick={() => {
                if (mode === "deny") setAnswer("");
                setMode("write");
                field.current?.focus();
              }}
            >
              Back
            </button>
          </>
        )}
      </div>
    </fieldset>
  );
}

export function Limits({
  claim,
  claims,
  run,
  update,
}: Actions & { claim: Claim; claims: Claim[] }) {
  const [reopening, reopen] = useState<string>();
  const history = claim.experience?.answer_history ?? [];
  function facts(ids?: string[]) {
    const rows = claims.filter((c) => ids?.includes(c.id));
    return rows.length ? (
      <ul>
        {rows.map((c) => (
          <li key={c.id}>{c.claim_text}</li>
        ))}
      </ul>
    ) : null;
  }
  function reset(topic: string, supersede: boolean) {
    save("Reopening question", async () => {
      update(
        await api<Claim[]>(
          "/claims/" + claim.id + "/answers",
          { topic, state: "reset", supersede, updated_at: claim.updated_at },
          "PUT",
        ),
      );
      reopen(undefined);
      setNotice(
        supersede
          ? "Question reopened. Previous facts retired from future use."
          : "Question reopened. Existing facts are unchanged.",
      );
    });
  }
  const [use, setUse] = useState<EvidenceUse>(
    claim.experience?.use ?? "resume",
  );
  const [notice, setNotice] = useState("");
  const savedRules = claim.experience?.excluded?.join("\n") ?? "";
  const [rules, setRules] = useState(savedRules);
  const approved =
    claim.experience?.correction_approval?.text === claim.claim_text;
  const [confirmCorrection, setConfirmCorrection] = useState(approved);
  const excluded = rules
    .split("\n")
    .map((s) => s.trim())
    .filter(Boolean);
  const canConfirm =
    claim.provenance === "owner_correction" &&
    claim.verified_by_user &&
    !["heading", "stack"].includes(claim.kind ?? "") &&
    /^co-(designed|authored|developed) /i.test(claim.claim_text) &&
    excluded.some(
      (rule) =>
        rule.includes(" ") &&
        claim.claim_text.slice(3).toLowerCase().startsWith(rule.toLowerCase()),
    );
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    setRules(savedRules);
    setConfirmCorrection(approved);
    setUse(claim.experience?.use ?? "resume");
  }, [savedRules, claim.experience?.use, claim.id, approved]);
  const save: Run = (label, fn) => {
    if (!busy)
      run(label, async () => {
        setBusy(true);
        try {
          await fn();
        } finally {
          setBusy(false);
        }
      });
  };
  return (
    <details>
      <summary>
        Use &amp; limits · {claim.experience?.use ?? "resume"} ·{" "}
        {Object.keys(claim.experience?.answers ?? {}).length} reviewed
      </summary>
      <fieldset className="stack evidence-question" disabled={busy}>
        {Object.entries(claim.experience?.answers ?? {}).map(([topic, a]) => (
          <div key={topic}>
            <p>
              {prompts[topic]} · {a.state} {a.phrase}
            </p>
            {facts(a.ids)}
            {reopening === topic ? (
              <>
                <p>
                  Should the next answer replace the previous one? Replacing
                  retires the facts above immediately. Saved applications stay
                  unchanged and may need review.
                </p>
                <div className="row">
                  <button className="ghost" onClick={() => reopen(undefined)}>
                    Cancel
                  </button>
                  <button
                    className="secondary"
                    onClick={() => reset(topic, false)}
                  >
                    Keep previous facts
                  </button>
                  <button
                    className="secondary danger-text"
                    onClick={() => reset(topic, true)}
                  >
                    Replace previous facts
                  </button>
                </div>
              </>
            ) : (
              <button
                className="secondary"
                onClick={() =>
                  a.ids?.length ? reopen(topic) : reset(topic, false)
                }
              >
                Reopen
              </button>
            )}
          </div>
        ))}
        {!!history.length && (
          <details>
            <summary>Answer history ({history.length})</summary>
            {history.map((a, index) => (
              <div key={index}>
                <p>
                  {prompts[a.topic]} · {a.state} {a.phrase} ·{" "}
                  {a.supersede ? "Replaced" : "Reopened"} · {date(a.at)}
                </p>
                {facts(a.ids)}
              </div>
            ))}
          </details>
        )}
        <Usage value={use} change={setUse} />
        <label>
          Do not use matching details · one phrase per line
          <textarea
            value={rules}
            onChange={(e) => {
              setRules(e.target.value);
              setConfirmCorrection(false);
            }}
            rows={2}
          />
        </label>
        {canConfirm && (
          <label className="check">
            <input
              type="checkbox"
              checked={confirmCorrection}
              onChange={(e) => setConfirmCorrection(e.target.checked)}
            />
            Allow this exact shared contribution despite the matching opening
            phrase on this entry only. “{claim.claim_text}”
          </label>
        )}
        <small>
          Applies to this entry and its children. Parent limits still apply.
          Saved resumes and past assessments do not change.
        </small>
        <button
          className="secondary"
          onClick={() =>
            save("Saving limits", async () => {
              const result = await api<Claim>(
                `/claims/${claim.id}/permissions`,
                {
                  use,
                  excluded,
                  ...(canConfirm &&
                    confirmCorrection && { confirm_correction: true }),
                  updated_at: claim.updated_at,
                },
                "PUT",
              );
              update([result]);
              setNotice("Limits saved for future use.");
            })
          }
        >
          Save limits
        </button>
        <span role="status">{notice}</span>
      </fieldset>
    </details>
  );
}
