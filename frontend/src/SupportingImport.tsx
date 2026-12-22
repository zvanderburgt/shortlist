import { useRef, useState } from "react";
import { api, ApiError, Claim, Run } from "./api";
import { useUnsaved } from "./hooks/useUnsaved";
import { topics } from "./EvidenceQuestion";

type FilePreview = {
  filename: string;
  text: string;
  masked: number;
  links: string[];
  as_of: string;
};
type Relation = "new" | "duplicate" | "corroborating" | "conflict" | "clarify";
type Report = {
  digest: string;
  candidates: { text: string; relation: Relation; related: string | null }[];
};
const labels: Record<Relation, string> = {
  new: "New fact",
  duplicate: "Already linked",
  corroborating: "Additional source",
  conflict: "Possible conflict",
  clarify: "Needs clarification",
};
const max = 200000;
const stem = (name: string) =>
  name
    .trim()
    .replace(/\.(md|txt|pdf|docx)$/i, "")
    .toLowerCase();

// A reference is only a name in this batch. No paths, recursive expansion or fetch.
export function references(text: string, names: string[]) {
  const targets = new Set(
    Array.from(text.matchAll(/\[\[([^\]\n]+)\]\]/g), (m) =>
      m[1].split(/[|#]/)[0].trim(),
    ).filter(Boolean),
  );
  return [...targets].map((target) => {
    const matches = names.filter((name) => stem(name) === stem(target));
    return `${target} · ${matches.length === 1 ? "selected" : matches.length ? "ambiguous" : "not supplied"}`;
  });
}

export async function readMaterial(file: File) {
  if (file.size > 5 * 1024 ** 2)
    throw new ApiError(413, "Choose files up to 5 MiB each.");
  if (/\.(md|txt)$/i.test(file.name)) {
    let text: string;
    try {
      text = new TextDecoder("utf-8", { fatal: true }).decode(
        await file.arrayBuffer(),
      );
    } catch {
      throw new ApiError(422, "Save the file as UTF-8 text and try again.");
    }
    if (text.includes("\0") || text.length > max)
      throw new ApiError(422, "Use UTF-8 text under 200,000 characters.");
    return text;
  }
  return (await api<{ text: string }>("/intake/read-file", file)).text;
}

type Actions = { run: Run; update: (items: Claim[]) => void };
export function SupportingImport({
  scopes,
  claims,
  roles,
  initial,
  close,
  run,
  update,
}: Actions & {
  scopes: Claim[];
  claims: Claim[];
  roles: string[];
  initial: string;
  close: (notice: string) => void;
}) {
  const [scopeId, attach] = useState(initial);
  const [paste, write] = useState("");
  const files = useRef<HTMLInputElement>(null);
  const [queue, setQueue] = useState<FilePreview[]>([]);
  const [report, review] = useState<Report>();
  const [choices, choose] = useState<number[]>([]);
  const [consent, confirm] = useState(false);
  const [notice, announce] = useState("");
  const lastSaved = useRef("");
  const status = useRef<HTMLParagraphElement>(null);
  const batch = useRef<string[]>([]);
  const [busy, wait] = useState(false);
  const current = queue[0];
  const scope = scopes.find((c) => c.id === scopeId);
  useUnsaved(!!(current || paste));
  function reset() {
    review(undefined);
    choose([]);
    confirm(false);
  }
  function change(part: Partial<FilePreview>) {
    setQueue([{ ...current, ...part }, ...queue.slice(1)]);
    reset();
  }
  function advance(message: string) {
    announce(message);
    status.current?.focus();
    setQueue(queue.slice(1));
    attach("");
    reset();
  }
  function runOnce(label: string, fn: () => Promise<void>) {
    if (!busy)
      run(label, async () => {
        wait(true);
        try {
          await fn();
        } finally {
          wait(false);
        }
      });
  }
  function load() {
    const selected = Array.from(files.current?.files ?? []);
    const names = selected.map((f) => f.name);
    if (paste.trim()) names.push("Pasted notes.txt");
    runOnce("Reviewing documents locally", async () => {
      if (!names.length || names.length > 20)
        throw new ApiError(422, "Choose 1–20 files or paste notes.");
      let total = 0;
      const previews: FilePreview[] = [];
      for (const [i, filename] of names.entries()) {
        try {
          const text = selected[i] ? await readMaterial(selected[i]) : paste;
          total += text.length;
          if (total > max || !text.trim())
            throw new ApiError(
              422,
              "Choose non-empty documents with at most 200,000 characters combined.",
            );
          const preview = await api<{ text: string; masked: number }>(
            "/support/preview",
            { text },
          );
          previews.push({
            ...preview,
            filename,
            as_of: "",
            links: references(preview.text, names),
          });
        } catch (error) {
          if (error instanceof ApiError)
            throw new ApiError(error.status, `${filename}: ${error.message}`);
          throw error;
        }
      }
      batch.current = names;
      setQueue(previews);
      write("");
      announce(
        "Review each file separately. Linked files are never merged automatically.",
      );
    });
  }
  function payload() {
    return {
      scope_id: scopeId,
      filename: current.filename.trim(),
      as_of: current.as_of || null,
      text: current.text.trim(),
    };
  }
  return (
    <fieldset className="stack evidence-question" disabled={busy}>
      <legend>Supporting documents</legend>
      <p ref={status} tabIndex={-1} role="status">
        {notice}
      </p>
      {!current ? (
        <>
          <p>
            Attach evidence to an existing role or project. Choose a master note
            and its linked files together. Only selected files are read. This
            review runs on your Shortlist server, without AI.
          </p>
          <label>
            Choose supporting files
            <input
              ref={files}
              type="file"
              multiple
              accept=".txt,.md,.pdf,.docx"
            />
          </label>
          <small>
            PDF, DOCX, Markdown or UTF-8 text · up to 20 files, 5 MiB each and
            200,000 characters combined. Remove secrets before uploading.
          </small>
          <label>
            Or paste project notes
            <textarea
              value={paste}
              rows={4}
              maxLength={max}
              onChange={(e) => write(e.target.value)}
            />
          </label>
          <button onClick={load}>Check for sensitive details</button>
        </>
      ) : (
        <>
          <strong>
            {current.filename} · {queue.length} remaining
          </strong>
          {current.links.length > 0 && (
            <details>
              <summary>Wiki references ({current.links.length})</summary>
              <ul>
                {current.links.map((l) => (
                  <li key={l}>{l}</li>
                ))}
              </ul>
            </details>
          )}
          <label>
            Attach to
            <select
              value={scope?.id ?? ""}
              onChange={(e) => {
                attach(e.target.value);
                reset();
              }}
            >
              <option value="">Choose a confirmed role or project</option>
              {scopes.map((c) => (
                <option value={c.id} key={c.id}>
                  {[
                    c.employer_or_context,
                    c.claim_text.slice(0, 85),
                    c.date_range,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </option>
              ))}
            </select>
          </label>
          <div className="columns">
            <label>
              Source label
              <input
                maxLength={255}
                value={current.filename}
                onChange={(e) => change({ filename: e.target.value })}
              />
            </label>
            <label>
              Source date (optional)
              <input
                type="date"
                value={current.as_of}
                onChange={(e) => change({ as_of: e.target.value })}
              />
            </label>
          </div>
          <p className="warning">
            {current.masked} redaction markers. Remove customer names,
            credentials, private figures and unrelated work from the text and
            label. Automatic checks can miss them. Keep one complete fact per
            line. Headings, private sections, code blocks, tables, wiki-link
            lines and marked lines are not candidates.
          </p>
          <label>
            Review redacted text
            <textarea
              rows={8}
              maxLength={max}
              value={current.text}
              onChange={(e) => change({ text: e.target.value, links: [] })}
            />
          </label>
          <button
            className="secondary"
            disabled={!current.text.trim()}
            onClick={() =>
              runOnce("Checking redactions", async () => {
                const scan = await api<{ text: string; masked: number }>(
                  "/support/preview",
                  { text: current.text },
                );
                change({
                  ...scan,
                  links: references(scan.text, batch.current),
                });
                announce(
                  "Redactions checked again. Review the text, then compare.",
                );
              })
            }
          >
            Re-check redactions
          </button>
          <button
            disabled={
              !scope || !current.filename.trim() || !current.text.trim()
            }
            onClick={() =>
              runOnce("Comparing evidence", async () => {
                reset();
                review(await api<Report>("/support/review", payload()));
              })
            }
          >
            Compare with experience
          </button>
          {report && !report.candidates.length && (
            <p role="status">
              No eligible excerpts. Check for marked lines, wiki links or lines
              over 4,000 characters.
            </p>
          )}
          {report && report.candidates.length > 0 && (
            <>
              <strong>
                {report.candidates.length} distinct lines · {choices.length}{" "}
                selected · maximum 100 per save
              </strong>
              <small>
                Matches are suggestions based on words and numbers. For
                differences, check dates, units and ownership. Resolve conflicts
                in Experience &amp; Skills or clarify the source before
                comparing again.
              </small>
              {report.candidates.map(({ text, relation, related }, i) => {
                const existing = claims.find((c) => c.id === related);
                return (
                  <div key={i}>
                    <label className="check">
                      <input
                        type="checkbox"
                        disabled={!["new", "corroborating"].includes(relation)}
                        checked={choices.includes(i)}
                        onChange={(e) => {
                          confirm(false);
                          choose(
                            e.target.checked
                              ? [...choices, i]
                              : choices.filter((n) => n !== i),
                          );
                        }}
                      />
                      <span>
                        <strong>{labels[relation]}</strong> · {text}
                      </span>
                    </label>
                    {existing && <small>Existing: {existing.claim_text}</small>}
                  </div>
                );
              })}
              <label className="check">
                <input
                  type="checkbox"
                  disabled={!choices.length}
                  checked={consent}
                  onChange={(e) => confirm(e.target.checked)}
                />
                I reviewed these excerpts for confidentiality and confirm they
                describe my own work in this role or project.
              </label>
              <small>
                Only the selected excerpts, source label, dates and reviewed
                text fingerprint are saved. New facts start private. Linking a
                source does not change existing wording or permissions.
              </small>
              <button
                disabled={
                  !scope || !choices.length || choices.length > 100 || !consent
                }
                onClick={() =>
                  runOnce("Saving evidence", async () => {
                    const saved = await api<Claim[]>("/support/accept", {
                      ...payload(),
                      digest: report.digest,
                      selected: choices,
                      confirmed: consent,
                    });
                    update(saved);
                    const remaining = topics(
                      scope!,
                      [...claims, ...saved],
                      roles,
                    );
                    lastSaved.current = `Saved ${saved.length} ${saved.length === 1 ? "excerpt" : "excerpts"} for ${scope!.employer_or_context}. ${remaining.length ? "Strengthen next: " + remaining.map((t) => t.replace("_", "-")).join(", ") + "." : ""} Check Use & limits before building.`;
                    advance(lastSaved.current);
                  })
                }
              >
                Save selected excerpts
              </button>
            </>
          )}
          <button
            className="secondary"
            onClick={() => advance("Skipped this file.")}
          >
            Skip this file
          </button>
        </>
      )}
      <button
        className="secondary"
        onClick={() => {
          if (
            !(current || paste) ||
            window.confirm("Discard the remaining document review?")
          )
            close(lastSaved.current);
        }}
      >
        Close document review
      </button>
    </fieldset>
  );
}

export function Citations({ claim, run, update }: Actions & { claim: Claim }) {
  const links = Object.entries(claim.experience?.sources ?? {});
  if (!links.length) return null;
  return (
    <details>
      <summary>Supporting excerpts ({links.length})</summary>
      {links.map(([digest, source]) => (
        <div className="stack" key={digest}>
          <strong>
            {source.filename} · {source.as_of ?? "Source date unknown"}
          </strong>
          <small>
            Linked {source.linked_at.slice(0, 10)}
            {source.as_of &&
            Date.now() - Date.parse(source.as_of) > 365 * 86400000
              ? " · Over a year old — check freshness"
              : ""}
          </small>
          <p>{source.quote}</p>
          {source.quote !== claim.claim_text && (
            <small>
              Wording differs. Verify the current fact against this excerpt.
            </small>
          )}
          <button
            className="secondary"
            onClick={() => {
              if (
                window.confirm(
                  "Unlink this excerpt? Removing the last source of a document-only fact makes it private and unconfirmed. Independently confirmed facts remain.",
                )
              )
                run("Removing supporting excerpt", async () =>
                  update([
                    await api<Claim>(
                      `/support/${claim.id}/${digest}`,
                      undefined,
                      "DELETE",
                    ),
                  ]),
                );
            }}
          >
            Unlink excerpt
          </button>
        </div>
      ))}
    </details>
  );
}
