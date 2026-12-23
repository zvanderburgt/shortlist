import { useState } from "react";
import { api, Claim, Run } from "./api";
import { Usage } from "./EvidenceQuestion";
import {
  BatchPreview,
  BatchRow,
  applicableRestrictions,
  headingWarning,
  prepareBatch,
  selectedSource,
} from "./supportBatch";

type Result = {
  digest: string;
  reports: {
    candidates: { relation: string; related: string | null; peer?: number }[];
  }[];
};

const allowed = ["new", "corroborating", "restore"];
const messages: Record<string, string> = {
  new: "New fact",
  restore: "Reconfirm withdrawn fact",
  conflict:
    "Conflicting figures or units. Check the source and correct or deselect this fact.",
  clarify: "Clarify the scope or wording, or deselect overlapping facts.",
  duplicate: "Duplicate citation. Keep only one copy of the same source.",
  restricted:
    "A source restriction applies to this role or project. Remove the restricted claim.",
  contribution:
    "Describe your part in the shared work or confirm your contribution below.",
  ownership:
    "Shared work cannot claim sole credit. Check the title and public wording.",
};
const label = (c: Claim) =>
  [c.employer_or_context, c.claim_text, c.date_range]
    .filter(Boolean)
    .join(" · ");

export function BatchReview({
  files,
  scopes,
  claims,
  initial,
  run,
  saved,
  individual,
}: {
  files: (BatchPreview & { links: string[] })[];
  scopes: Claim[];
  claims: Claim[];
  initial: string;
  run: Run;
  saved: (items: Claim[], count: number) => void;
  individual: () => void;
}) {
  const [mapped, setMapped] = useState(() =>
    prepareBatch(files, scopes, initial),
  );
  const rows = mapped.filter((row) => row.facts.length);
  const [result, setResult] = useState<Result>();
  const [confirmed, confirm] = useState(false);
  const groups = new Map<string, BatchRow[]>();
  for (const row of rows) {
    if (!groups.has(row.scopeId)) groups.set(row.scopeId, []);
    groups.get(row.scopeId)!.push(row);
  }
  const selected = rows.filter((r) => r.facts.some((f) => f.selected));
  const restrictions = new Map(
    rows.map((row) => [row, applicableRestrictions(row, mapped, scopes)]),
  );
  const sources = selected.map((row) =>
    selectedSource(row, restrictions.get(row)),
  );
  const count = sources.reduce((n, s) => n + s.facts.length, 0);
  const conflicts = result?.reports.some((r) =>
    r.candidates.some((c) => !allowed.includes(c.relation)),
  );
  const other = files.filter((f) => f.blocked || !f.batch?.facts.length);
  const corrections = files.flatMap((f) =>
    f.mappings.flatMap((m) =>
      m.correction ? [`${f.name} · ${m.correction}`] : [],
    ),
  );
  const links = files
    .flatMap((f) => f.links)
    .filter((l) => !l.endsWith(" · selected"));
  const warnings = new Map(
    rows.map((row) => [row, headingWarning(row, selected, scopes)]),
  );
  function change(row: BatchRow, patch: Partial<BatchRow>) {
    if ("ownership" in patch || "scopeId" in patch || "title" in patch)
      patch.facts = row.facts.map((f) => ({
        ...f,
        contributionConfirmed: false,
      }));
    setMapped(mapped.map((r) => (r === row ? { ...r, ...patch } : r)));
    setResult(undefined);
    confirm(false);
  }
  const incomplete = selected.some(
    (r) =>
      !r.scopeId ||
      !r.ownership ||
      warnings.get(r) ||
      r.facts.some((f) => f.selected && !f.text.trim()),
  );
  return (
    <>
      <h3>Review supporting files together</h3>
      <p>
        {rows.length} of {files.length} files have public proposals. Select
        facts from “Safe to claim”, “Public facts” or “Resume bullets”. Check
        names, figures, attribution and dates before approving. Links and
        corrections are private hints.
      </p>
      {!!other.length && (
        <details open>
          <summary>Files without proposals ({other.length})</summary>
          <ul>
            {other.map((file, i) => (
              <li key={i}>
                {file.name} ·{" "}
                {file.blocked
                  ? "Excluded application, posting, draft or log"
                  : "Index or no eligible public section"}
                {file.questions ? ` · ${file.questions} unresolved` : ""}
              </li>
            ))}
          </ul>
        </details>
      )}
      {!!(corrections.length || links.length) && (
        <details open>
          <summary>Check private corrections and unresolved links</summary>
          <ul>
            {[...new Set([...links, ...corrections])].map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </details>
      )}
      <button
        className="secondary"
        onClick={() => {
          if (
            !count ||
            window.confirm(
              "Discard batch selections and edits to review files separately?",
            )
          )
            individual();
        }}
      >
        Review files separately
      </button>
      <small>
        Use individual review for unmarked notes, table entries, source
        replacements or independent confirmation.
      </small>
      {Array.from(groups, ([id, group]) => {
        const scope = scopes.find((c) => c.id === id);
        return (
          <section key={id} className="stack">
            <h3>
              {scope ? label(scope) : "Choose a role or project"} ·{" "}
              {group.length} {group.length === 1 ? "file" : "files"}
            </h3>
            {group.map((row) => {
              const report = result?.reports[selected.indexOf(row)];
              const { file } = row;
              const rules = restrictions.get(row)!;
              return (
                <fieldset key={row.index} className="stack inset">
                  <legend>
                    {file.name} · Version {file.source_hash.slice(0, 8)}
                  </legend>
                  {row.hint && <small>Private hint · {row.hint}</small>}
                  {row.warning && (
                    <small className="warning">
                      {row.warning} · Check the link manually.
                    </small>
                  )}
                  {!!(file.questions || file.masked || rules.length) && (
                    <small>
                      {file.questions} unresolved · {file.masked} redactions ·{" "}
                      {rules.length} applicable restrictions from mapped notes
                    </small>
                  )}
                  <label>
                    Attach to
                    <select
                      value={row.scopeId}
                      onChange={(e) =>
                        change(row, { scopeId: e.target.value, title: "" })
                      }
                    >
                      <option value="">
                        Choose a confirmed role or project
                      </option>
                      {scopes.map((c) => (
                        <option value={c.id} key={c.id}>
                          {label(c)}
                        </option>
                      ))}
                    </select>
                  </label>
                  {scope?.kind === "heading" && scope.category === "role" && (
                    <label>
                      New public project title (optional)
                      <input
                        maxLength={160}
                        value={row.title}
                        onChange={(e) => change(row, { title: e.target.value })}
                      />
                    </label>
                  )}
                  <div className="columns">
                    <label>
                      Source date
                      <input
                        type="date"
                        value={row.asOf}
                        onChange={(e) => change(row, { asOf: e.target.value })}
                      />
                    </label>
                    <label>
                      Role or project dates
                      <input
                        maxLength={100}
                        value={row.dateRange}
                        placeholder={
                          row.title
                            ? "Optional"
                            : (scope?.date_range ?? "Unknown")
                        }
                        onChange={(e) =>
                          change(row, { dateRange: e.target.value })
                        }
                      />
                    </label>
                  </div>
                  {warnings.get(row) && (
                    <small className="warning">{warnings.get(row)}</small>
                  )}
                  {row.facts.map((fact, i) => {
                    const candidate = fact.selected
                      ? report?.candidates[
                          row.facts.filter((f) => f.selected).indexOf(fact)
                        ]
                      : undefined;
                    const existing = claims.find(
                      (c) => c.id === candidate?.related,
                    );
                    const peer =
                      candidate?.peer == null
                        ? undefined
                        : selected[candidate.peer];
                    function edit(patch: Partial<typeof fact>) {
                      change(row, {
                        facts: row.facts.map((f) =>
                          f === fact ? { ...f, ...patch } : f,
                        ),
                      });
                    }
                    return (
                      <div className="stack" key={i}>
                        <label className="check">
                          <input
                            type="checkbox"
                            checked={fact.selected}
                            onChange={(e) =>
                              edit({
                                selected: e.target.checked,
                                contributionConfirmed: false,
                              })
                            }
                          />
                          <span>Excerpt · {fact.excerpt}</span>
                        </label>
                        <label>
                          Public wording
                          <textarea
                            rows={2}
                            maxLength={4000}
                            value={fact.text}
                            onChange={(e) =>
                              edit({
                                text: e.target.value,
                                contributionConfirmed: false,
                              })
                            }
                          />
                        </label>
                        {fact.text.trim() !== fact.excerpt && (
                          <small>
                            Owner correction · Only the edited wording will be
                            cited.
                          </small>
                        )}
                        {candidate && (
                          <strong
                            className={
                              allowed.includes(candidate.relation)
                                ? ""
                                : "warning"
                            }
                          >
                            {candidate.relation === "corroborating"
                              ? `Additional source · existing permission stays ${existing?.experience?.use ?? "resume"}`
                              : (messages[candidate.relation] ??
                                "Check or deselect this fact.")}
                            {peer && ` Compare with ${peer.file.name}.`}
                            {existing && ` · ${existing.claim_text}`}
                          </strong>
                        )}
                        {row.ownership === "shared" && fact.selected && (
                          <label className="check">
                            <input
                              type="checkbox"
                              checked={fact.contributionConfirmed}
                              onChange={(e) =>
                                edit({
                                  contributionConfirmed: e.target.checked,
                                })
                              }
                            />
                            I confirm this wording describes my own contribution
                            to the shared work.
                          </label>
                        )}
                      </div>
                    );
                  })}
                  <div className="columns">
                    <label>
                      Ownership
                      <select
                        value={row.ownership}
                        onChange={(e) =>
                          change(row, { ownership: e.target.value })
                        }
                      >
                        <option value="">Choose your contribution</option>
                        <option value="individual">My own work</option>
                        <option value="shared">Shared work</option>
                      </select>
                    </label>
                    <Usage
                      value={row.use}
                      change={(use) => change(row, { use })}
                    />
                  </div>
                </fieldset>
              );
            })}
          </section>
        );
      })}
      {!!rows.length && (
        <>
          <strong>
            {count} facts selected · {selected.length} files · maximum 100 facts
          </strong>
          {incomplete && (
            <p className="warning">
              Check the links, wording, ownership and dates of each selected
              file.
            </p>
          )}
          <button
            disabled={!count || count > 100 || incomplete}
            onClick={() =>
              run("Comparing selected files", async () => {
                confirm(false);
                setResult(
                  await api<Result>("/support/batch/review", { sources }),
                );
              })
            }
          >
            Compare selected facts
          </button>
          {conflicts && (
            <p role="alert">
              Resolve or deselect the flagged facts above, then compare again.
            </p>
          )}
          {result && !conflicts && (
            <>
              <small>
                Only approved wording, public headings, ownership, permissions,
                source dates and fingerprints of sources and restrictions are
                saved. Edits are recorded as corrections. Existing facts keep
                their permissions.
              </small>
              <label className="check">
                <input
                  type="checkbox"
                  checked={confirmed}
                  onChange={(e) => confirm(e.target.checked)}
                />
                I checked confidentiality and confirm my contributions, project
                links, dates, wording and selected uses for all {count} facts.
              </label>
              <button
                disabled={!confirmed}
                onClick={() =>
                  run("Saving selected files", async () => {
                    saved(
                      await api<Claim[]>("/support/batch/accept", {
                        sources,
                        digest: result.digest,
                        confirmed,
                      }),
                      count,
                    );
                  })
                }
              >
                Save approved facts together
              </button>
            </>
          )}
        </>
      )}
    </>
  );
}
