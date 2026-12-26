import { useEffect, useRef, useState } from "react";
import { api, type Variant } from "./api";

type Example = { id: string; context: string; fact: string };

function terms(text: string) {
  return new Set(
    (text.toLowerCase().match(/[\p{L}\p{N}+#.]+/gu) ?? [])
      .map((t) => t.replace(/\.$/, ""))
      .filter(
        (t) =>
          t.length > 1 &&
          !/^(you|your|what|the|for|that|with|and|from|are|have|how|you've|when|was|were|did|describe)$/i.test(
            t,
          ),
      ),
  );
}

// Evidence freshness covers only the selected IDs. Unselected entries can
// still appear in a saved copy after their permissions have changed.
async function originals(variant: Variant, signal: AbortSignal) {
  const saved = await api<Variant>(
    "/variants/" + variant.id,
    undefined,
    "GET",
    signal,
  );
  if (
    saved.evidence_status !== "current" ||
    saved.id !== variant.id ||
    saved.job_id !== variant.job_id
  )
    throw new Error(
      "The evidence for this version has changed or is incomplete. Open a current résumé before preparing an answer.",
    );
  const selected = new Set(saved.tailoring_plan_json?.selected_claim_ids);
  return (saved.validation_report_json.choices ?? [])
    .filter((row) => selected.has(row.id) && row.supports.length)
    .map(({ id, originals: [claim, ...parents] }) => ({
      id,
      fact: claim.claim_text,
      context: [
        claim.employer_or_context,
        ...parents.reverse().map((p) => p.claim_text),
      ]
        .filter(Boolean)
        .join(" · "),
    }));
}

export function ScreeningAnswer({
  variant,
  active,
  changed,
}: {
  variant: Variant;
  active: boolean;
  changed: (dirty: boolean) => void;
}) {
  const [question, ask] = useState("");
  const [examples, show] = useState<Example[]>();
  const [selected, select] = useState<Example[]>([]);
  const [answer, edit] = useState<string>();
  const [checked, check] = useState(false);
  const [message, notify] = useState("");
  const [error, fail] = useState("");
  const [pending, wait] = useState(false);
  const request = useRef<AbortController | null>(null);
  useEffect(() => {
    wait(false);
    check(false);
    return () => request.current?.abort();
  }, [active]);
  function reset(value: string) {
    ask(value);
    changed(!!value);
    show(undefined);
    select([]);
    edit(undefined);
    check(false);
    notify("");
    fail("");
  }
  async function verify(action: "find" | "draft" | "copy") {
    const controller = new AbortController();
    request.current = controller;
    wait(true);
    notify("");
    fail("");
    try {
      const rows = await originals(variant, controller.signal);
      if (controller.signal.aborted) return;
      if (action === "find") {
        const keywords = terms(question);
        const matches = (row: Example) =>
          [...terms(row.fact)].filter((t) => keywords.has(t)).length;
        show(rows.sort((a, b) => matches(b) - matches(a)));
        if (rows.length && !matches(rows[0]))
          notify(
            "No matching terms. Check the examples yourself or add a verified detail in Experience.",
          );
        return;
      }
      if (
        !selected.every((e) =>
          rows.some(
            (r) =>
              r.id === e.id && r.fact === e.fact && r.context === e.context,
          ),
        )
      )
        throw new Error(
          "An example is no longer available. Choose a current résumé.",
        );
      if (action === "draft") {
        edit(
          selected
            .map((e) => [e.context, e.fact].filter(Boolean).join(" — "))
            .join("\n\n"),
        );
        check(false);
      } else {
        try {
          await navigator.clipboard.writeText(answer!.trim());
          notify("Answer copied. Private citations stayed here.");
        } catch {
          notify(
            "Automatic copying is unavailable. Select and copy your answer manually.",
          );
        }
      }
    } catch (e) {
      if (controller.signal.aborted) return;
      check(false);
      fail(
        e instanceof Error
          ? e.message
          : "Couldn’t verify your evidence. Try again.",
      );
    } finally {
      if (!controller.signal.aborted) wait(false);
    }
  }
  return (
    <details className="card">
      <summary>Prepare a screening answer</summary>
      <div className="stack">
        <p>
          Paste one question. Shortlist searches the original experience behind
          v{variant.version_num} and assembles only the examples you choose.
          Your question and answer stay in this tab.
        </p>
        <fieldset disabled={pending} className="stack">
          <label>
            Screening question
            <textarea
              rows={3}
              value={question}
              readOnly={answer !== undefined}
              onChange={(e) => reset(e.target.value)}
              maxLength={4000}
            />
          </label>
          {!examples && (
            <div>
              <button
                className="secondary"
                disabled={!question.trim()}
                onClick={() => verify("find")}
              >
                Find verified examples
              </button>
            </div>
          )}
          {examples && !examples.length && (
            <p>
              No eligible work examples on this résumé. Review your experience
              before answering.
            </p>
          )}
          {!!examples?.length && answer === undefined && (
            <>
              <p>
                Choose up to three examples. Shared words are a starting point.
                Leave unsupported claims out.
              </p>
              {examples.map((row) => {
                const chosen = selected.some((e) => e.id === row.id);
                return (
                  <label className="check" key={row.id}>
                    <input
                      type="checkbox"
                      checked={chosen}
                      disabled={!chosen && selected.length >= 3}
                      onChange={(e) =>
                        select(
                          e.target.checked
                            ? [...selected, row]
                            : selected.filter((s) => s.id !== row.id),
                        )
                      }
                    />
                    <span>
                      <strong>{row.context}</strong> · {row.fact}
                    </span>
                  </label>
                );
              })}
              <div>
                <button
                  disabled={!selected.length}
                  onClick={() => verify("draft")}
                >
                  Draft from selected examples
                </button>
              </div>
            </>
          )}
          {answer !== undefined && (
            <>
              <label>
                Your answer
                <textarea
                  rows={6}
                  value={answer}
                  onChange={(e) => {
                    edit(e.target.value);
                    check(false);
                    notify("");
                  }}
                />
              </label>
              <div className="inset">
                <strong>Private citations · v{variant.version_num}</strong>
                {selected.map((row) => (
                  <p key={row.id}>
                    {row.context} · {row.fact} <small>({row.id})</small>
                  </p>
                ))}
              </div>
              <p>
                Check your own edits. Add availability or work authorization
                yourself if requested.
              </p>
              <label className="check">
                <input
                  type="checkbox"
                  checked={checked}
                  onChange={(e) => check(e.target.checked)}
                />
                I reviewed the answer for accuracy and permission to share.
              </label>
              <div className="row">
                <button
                  disabled={!checked || !answer.trim()}
                  onClick={() => verify("copy")}
                >
                  Copy answer
                </button>
                <button
                  className="secondary"
                  onClick={() => {
                    if (
                      window.confirm(
                        "Discard this answer and choose examples again?",
                      )
                    ) {
                      edit(undefined);
                      check(false);
                      notify("");
                      fail("");
                    }
                  }}
                >
                  Change examples
                </button>
              </div>
            </>
          )}
          {question && (
            <div>
              <button
                className="ghost"
                onClick={() => {
                  if (window.confirm("Clear the private question and answer?"))
                    reset("");
                }}
              >
                Clear question
              </button>
            </div>
          )}
        </fieldset>
        {pending && <p role="status">Checking current evidence…</p>}
        {message && (
          <p className="info" role="status">
            {message}
          </p>
        )}
        {error && (
          <p className="warning" role="alert">
            {error}
          </p>
        )}
      </div>
    </details>
  );
}
