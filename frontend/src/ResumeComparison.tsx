import { useEffect, useState } from "react";
import { api, type Summary, type Variant } from "./api";

type Report = Variant["validation_report_json"];
type Impact = Pick<Report, "responsibilities" | "check_print_fit">;

// The server's IDs include the position in the original posting. Match the
// duty text, since applying updated exclusions can shift those positions.
function DutyChanges({ before, after }: { before: Report; after: Impact }) {
  const a = before.responsibilities,
    b = after.responsibilities;
  if (a?.version !== 1 || b?.version !== 1)
    return <p>Duty comparison unavailable for this version.</p>;
  function required(report: NonNullable<typeof a>) {
    return new Map(
      report.items
        .filter((d) => d.priority === "required")
        .map((d) => [d.label, d.displayed]),
    );
  }
  const original = required(a),
    updated = required(b);
  const lost: string[] = [],
    gained: string[] = [];
  let skipped = false;
  for (const [label, status] of original) {
    const next = updated.get(label);
    if (!next || next === "unresolved" || status === "unresolved")
      skipped = true;
    else if (next === "demonstrated" && status !== next) gained.push(label);
    else if (status === "demonstrated" && next !== status) lost.push(label);
  }
  return (
    <div>
      <h3>Required duties</h3>
      {!!gained.length && (
        <p className="info">Now demonstrated · {gained.join(" · ")}</p>
      )}
      {!!lost.length && (
        <p className="warning">No longer demonstrated · {lost.join(" · ")}</p>
      )}
      {!gained.length && !lost.length && (
        <p>No change in demonstrated work for comparable duties.</p>
      )}
      {(skipped ||
        original.size !== updated.size ||
        !a.complete ||
        !b.complete) && (
        <small>
          Only comparable requirements are included. Check the posting for
          missing or ambiguous duties.
        </small>
      )}
    </div>
  );
}

export function SelectionPreview({
  variant,
  revision,
}: {
  variant: Variant;
  revision: {
    selected_claim_ids: string[];
    approved_suggestions?: number[];
    contact_source_doc_id: string | null;
  };
}) {
  const [result, setResult] = useState<Impact>();
  const [status, setStatus] = useState("");
  const [pending, setPending] = useState(false);
  async function preview() {
    setPending(true);
    setStatus("");
    try {
      setResult(
        await api<Impact>("/variants/" + variant.id + "/preview", revision),
      );
    } catch (error) {
      setStatus(
        error instanceof Error
          ? error.message
          : "Couldn’t check the selection. Try again.",
      );
    } finally {
      setPending(false);
    }
  }
  return (
    <div className="inset stack">
      {result ? (
        <div role="status">
          <DutyChanges before={variant.validation_report_json} after={result} />
          <p className={result.check_print_fit ? "warning" : "info"}>
            {result.check_print_fit
              ? "Your selection may exceed one page. Try removing a less relevant detail."
              : "Estimated to fit one page on Letter and A4."}{" "}
            Check print preview after saving.
          </p>
        </div>
      ) : (
        <div className="spread">
          <small>
            Check required duties and estimated page fit without saving.
          </small>
          <button className="secondary" disabled={pending} onClick={preview}>
            {pending ? "Checking selection…" : "Preview changes"}
          </button>
        </div>
      )}
      {status && (
        <p role="alert" className="warning">
          {status}
        </p>
      )}
    </div>
  );
}

// Compare the two rendered documents, not just suggestions. Reordering a
// bullet shouldn't count as rewriting it. Preserve duplicate line counts.
function changedLines(lines: string[], other: string[]) {
  const counts = new Map<string, number>();
  for (const line of other) counts.set(line, (counts.get(line) ?? 0) + 1);
  return lines.filter((line) => {
    const remaining = counts.get(line) ?? 0;
    counts.set(line, remaining - 1);
    return remaining < 1;
  });
}

function Changes({
  version,
  other,
  removed,
}: {
  version: Variant;
  other: Variant;
  removed: boolean;
}) {
  const selected = version.tailoring_plan_json?.selected_claim_ids;
  const compared = other.tailoring_plan_json?.selected_claim_ids;
  const claims = new Map(
    version.validation_report_json.choices?.map((c) => [c.id, c.originals[0]]),
  );
  const evidence = selected?.filter((id) => !compared?.includes(id));
  const lines = (v: Variant) =>
    v.rendered_markdown?.split("\n").filter(Boolean);
  const a = lines(version),
    b = lines(other);
  const wording = a && b && changedLines(a, b);
  return (
    <div className="inset stack">
      <h3>
        {removed ? "Before" : "After"} · v{version.version_num}
      </h3>
      <div>
        <strong>{removed ? "Removed evidence" : "Added evidence"}</strong>
        {!compared || !evidence ? (
          <p>Selection history unavailable.</p>
        ) : !evidence.length ? (
          <p>None</p>
        ) : (
          evidence.map((id) => {
            const claim = claims.get(id);
            return (
              <p key={id}>
                {claim
                  ? [claim.employer_or_context, claim.claim_text]
                      .filter(Boolean)
                      .join(" · ")
                  : "Source unavailable"}
              </p>
            );
          })
        )}
      </div>
      <div>
        <strong>{removed ? "Previous wording" : "New wording"}</strong>
        {!wording ? (
          <p>Wording unavailable.</p>
        ) : !wording.length ? (
          <p>No changed lines</p>
        ) : (
          wording.map((line, i) => <p key={i}>{line}</p>)
        )}
      </div>
    </div>
  );
}

export function ResumeComparison({
  variant,
  history,
  submitted,
  active,
}: {
  variant: Variant;
  history: Summary[];
  submitted?: string | null;
  active: boolean;
}) {
  const versions = history.filter(
    (v) => v.kind === "export" && v.id !== variant.id,
  );
  const [choice, choose] = useState("");
  const selected =
    versions.find((v) => v.id === choice) ??
    versions.find((v) => v.id === submitted) ??
    versions[0];
  const [expanded, expand] = useState(false);
  const [other, setOther] = useState<Variant>();
  const [failed, fail] = useState(false);
  const [attempt, retry] = useState(0);
  const id = selected?.id;
  useEffect(() => {
    if (!active || !expanded || !id) return;
    const controller = new AbortController();
    fail(false);
    setOther(undefined);
    api<Variant>("/variants/" + id, undefined, "GET", controller.signal)
      .then((v) => {
        if (!controller.signal.aborted) setOther(v);
      })
      .catch(() => {
        if (!controller.signal.aborted) fail(true);
      });
    return () => controller.abort();
  }, [active, expanded, id, attempt]);
  if (!versions.length) return null;
  return (
    <details className="card" onToggle={(e) => expand(e.currentTarget.open)}>
      <summary>Compare saved résumés</summary>
      <div className="stack">
        <div className="row">
          <label>
            Compare from
            <select value={id} onChange={(e) => choose(e.target.value)}>
              {versions.map((v) => (
                <option key={v.id} value={v.id}>
                  v{v.version_num}
                  {submitted === v.id && " · Submitted"}
                </option>
              ))}
            </select>
          </label>
          <span>
            to the open version · v{variant.version_num}
            {submitted === variant.id && " · Submitted"}
          </span>
        </div>
        {failed ? (
          <div className="warning spread" role="status">
            Couldn’t load that version.
            <button className="secondary" onClick={() => retry((n) => n + 1)}>
              Retry
            </button>
          </div>
        ) : !other || other.id !== id ? (
          <p role="status">Loading comparison…</p>
        ) : (
          <>
            {(other.evidence_status !== "current" ||
              variant.evidence_status !== "current") && (
              <p className="warning">
                One or both copies have changed evidence or incomplete history.
                Check the sources before sharing.
              </p>
            )}
            <DutyChanges
              before={other.validation_report_json}
              after={variant.validation_report_json}
            />
            <div className="columns">
              <Changes version={other} other={variant} removed />
              <Changes version={variant} other={other} removed={false} />
            </div>
            <small>
              Only changed Markdown lines are shown. Moving an unchanged line
              does not count as a rewrite.
            </small>
          </>
        )}
      </div>
    </details>
  );
}
