import { useRef, useState } from "react";
import { BatchReview } from "./BatchReview";
import { BatchPreview, stem, wikiTargets } from "./supportBatch";
import {
  api,
  ApiError,
  Claim,
  EvidenceUse,
  Run,
  SupportKind,
  SupportPreview,
} from "./api";
import { useUnsaved } from "./hooks/useUnsaved";
import { topics, Usage } from "./EvidenceQuestion";

type Project = { title: string; date_range: string; text: string };
type FilePreview = BatchPreview & {
  filename: string;
  source_kind: SupportKind | "excluded";
  projects: Project[];
  supersedes: string;
  links: string[];
  as_of: string;
};
type Relation =
  | "new"
  | "duplicate"
  | "corroborating"
  | "conflict"
  | "clarify"
  | "restricted"
  | "replace"
  | "restore";
type Report = {
  digest: string;
  candidates: {
    text: string;
    relation: Relation;
    related: string | null;
    project?: number | null;
  }[];
  projects: (string | null)[];
  replacing: number;
};
const labels: Record<Relation, string> = {
  new: "New fact",
  duplicate: "Already linked",
  corroborating: "Additional source",
  conflict: "Possible conflict",
  clarify: "Needs clarification",
  restricted: "Excluded by this source",
  replace: "Correct disputed figure",
  restore: "Reconfirm withdrawn fact",
};
const max = 200000;
// A reference is only a name in this batch. No paths, recursive expansion or fetch.
export function references(text: string, names: string[]) {
  const targets = new Set(wikiTargets(text));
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
  const [grouped, setGrouped] = useState(false);
  const [report, review] = useState<Report>();
  const [choices, choose] = useState<number[]>([]);
  const [consent, confirm] = useState(false);
  const [use, permit] = useState<EvidenceUse>("private");
  const [independent, attest] = useState(false);
  const [corrected, correct] = useState<number[]>([]);
  const [notice, announce] = useState("");
  const lastSaved = useRef("");
  const status = useRef<HTMLParagraphElement>(null);
  const batch = useRef<string[]>([]);
  const [busy, wait] = useState(false);
  const current = queue[0];
  const scope = scopes.find((c) => c.id === scopeId);
  const versions = new Map(
    claims.flatMap((c) => Object.entries(c.experience?.sources ?? {})),
  );
  const canAddProject =
    scope?.category === "role" && scope.kind === "heading" && !scope.parent_id;
  const mapped = choices.some((i) => report?.candidates[i]?.project != null);
  const disputed = choices.some(
    (i) =>
      report?.candidates[i]?.relation === "replace" && !corrected.includes(i),
  );
  useUnsaved(!!(current || paste));
  function reset() {
    review(undefined);
    choose([]);
    confirm(false);
    permit("private");
    attest(false);
    correct([]);
  }
  function change(part: Partial<FilePreview>) {
    setQueue([{ ...current, ...part }, ...queue.slice(1)]);
    reset();
  }
  function editProject(index: number, part: Partial<Project>) {
    change({
      projects: current.projects.map((p, i) =>
        i === index ? { ...p, ...part } : p,
      ),
    });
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
          const preview = await api<SupportPreview>("/support/preview", {
            text,
            filename,
          });
          const mappings = preview.mappings ?? [];
          previews.push({
            ...preview,
            mappings,
            name: filename,
            filename: "Supporting notes",
            source_kind: "project_notes",
            projects: [],
            supersedes: "",
            as_of: "",
            links: references(
              [
                preview.text,
                ...mappings.flatMap((m) => [m.reference, m.project]),
              ].join("\n"),
              names,
            ),
          });
        } catch (error) {
          if (error instanceof ApiError)
            throw new ApiError(error.status, `${filename}: ${error.message}`);
          throw error;
        }
      }
      batch.current = names;
      setQueue(previews);
      setGrouped(previews.length > 1);
      write("");
      announce(
        previews.length > 1
          ? "Nothing is saved until you approve."
          : "Review the file before saving.",
      );
    });
  }
  function payload() {
    return {
      scope_id: scopeId,
      filename: current.filename.trim(),
      source_kind: current.source_kind,
      source_hash: current.source_hash,
      restrictions: current.restrictions,
      supersedes: current.supersedes || null,
      projects: current.projects.map((p) => ({
        title: p.title.trim(),
        date_range: p.date_range.trim() || null,
        text: p.text.trim(),
      })),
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
      ) : grouped ? (
        <BatchReview
          files={queue}
          scopes={scopes}
          claims={claims}
          initial={scopeId}
          run={runOnce}
          individual={() => {
            setGrouped(false);
            announce("Review each file separately.");
          }}
          saved={(items, count) => {
            update(items);
            lastSaved.current = `Saved ${count} approved facts.`;
            setQueue([]);
            announce(lastSaved.current);
            setGrouped(false);
            attach("");
          }}
        />
      ) : (
        <>
          <strong>
            {current.name} · {queue.length} remaining
          </strong>
          <label>
            Source type
            <select
              value={current.source_kind}
              onChange={(e) =>
                change({
                  source_kind: e.target.value as FilePreview["source_kind"],
                })
              }
            >
              <option value="project_notes">Project evidence</option>
              <option value="master_resume">Master résumé</option>
              <option value="owner_correction">My corrections</option>
              <option value="excluded">
                Previous application, posting, generated draft or log
              </option>
            </select>
          </label>
          {current.blocked || current.source_kind === "excluded" ? (
            <p role="alert">
              Applications, job postings, generated drafts and logs cannot
              support experience. Skip this file.
            </p>
          ) : (
            <>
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
              {current.mappings.length > 0 && (
                <details open>
                  <summary>
                    Private mapping suggestions ({current.mappings.length})
                  </summary>
                  <small>
                    Use these hints to choose a role and write public wording.
                    Private names, links and corrections stay out of saved
                    excerpts unless you copy them.
                  </small>
                  <ul>
                    {current.mappings.map((m, i) => (
                      <li key={i}>
                        {[m.role, m.project, m.reference]
                          .filter(Boolean)
                          .join(" · ")}
                        {m.correction && (
                          <p>Suggested correction · {m.correction}</p>
                        )}
                        {m.fact && <p>Proposed fact · {m.fact}</p>}
                        {m.fact && !m.fact.includes("[REDACTED_") && (
                          <button
                            className="secondary"
                            onClick={() =>
                              change({
                                text: [current.text, m.fact]
                                  .filter(Boolean)
                                  .join("\n"),
                              })
                            }
                          >
                            Add fact to review
                          </button>
                        )}
                      </li>
                    ))}
                  </ul>
                </details>
              )}
              {!!current.questions && (
                <small>
                  {current.questions} open questions left unresolved. Confirm
                  missing details before using them.
                </small>
              )}
              {!!current.restrictions?.length && (
                <small>
                  {current.restrictions.length} source restrictions will be
                  checked against this file.
                </small>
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
              {versions.size > 0 && (
                <label>
                  Source version
                  <select
                    value={current.supersedes}
                    onChange={(e) => change({ supersedes: e.target.value })}
                  >
                    <option value="">
                      Add evidence and keep earlier versions
                    </option>
                    {Array.from(versions, ([id, s]) => (
                      <option key={id} value={id}>
                        Replace {s.filename} ·{" "}
                        {s.as_of ?? s.linked_at.slice(0, 10)} · {id.slice(0, 8)}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              <p className="warning">
                {current.masked} redaction markers. Remove customer names,
                credentials, private figures and unrelated work from the text
                and label. Automatic checks can miss them. Keep one complete
                fact per line. Headings, private sections, code blocks, tables,
                wiki-link lines and marked lines are not candidates.
              </p>
              <label>
                Review redacted text
                <textarea
                  rows={current.projects.length ? 3 : 6}
                  maxLength={max}
                  value={current.text}
                  onChange={(e) => change({ text: e.target.value })}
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
                      text: scan.text,
                      masked: scan.masked,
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
              {current.projects.map((p, i) => (
                <fieldset key={i} className="stack inset">
                  <legend>Project {i + 1}</legend>
                  <div className="columns">
                    <label>
                      Public project title
                      <input
                        maxLength={160}
                        value={p.title}
                        onChange={(e) =>
                          editProject(i, { title: e.target.value })
                        }
                      />
                    </label>
                    <label>
                      Project dates (optional)
                      <input
                        maxLength={100}
                        value={p.date_range}
                        onChange={(e) =>
                          editProject(i, { date_range: e.target.value })
                        }
                      />
                    </label>
                  </div>
                  <label>
                    Public facts and corrections
                    <textarea
                      rows={4}
                      maxLength={max}
                      value={p.text}
                      onChange={(e) => editProject(i, { text: e.target.value })}
                    />
                  </label>
                  <button
                    className="secondary"
                    onClick={() =>
                      change({
                        projects: current.projects.filter((_, j) => j !== i),
                        text: [current.text, p.text].filter(Boolean).join("\n"),
                      })
                    }
                  >
                    Move facts back and remove project
                  </button>
                </fieldset>
              ))}
              {canAddProject && (
                <button
                  className="secondary"
                  onClick={() =>
                    change({
                      projects: [
                        ...current.projects,
                        { title: "", date_range: "", text: current.text },
                      ],
                      text: "",
                    })
                  }
                >
                  Move reviewed text to a project under this role
                </button>
              )}
              {!canAddProject && (
                <small>
                  Choose a confirmed role heading to add a new project.
                </small>
              )}
              <button
                disabled={
                  !scope ||
                  !current.filename.trim() ||
                  (!current.text.trim() && !current.projects.length) ||
                  (!!current.projects.length && !canAddProject) ||
                  current.projects.some(
                    (p) => !p.title.trim() || !p.text.trim(),
                  )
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
                  No eligible excerpts. Check for marked lines, wiki links or
                  lines over 4,000 characters.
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
                    differences, check dates, units and ownership. Resolve
                    conflicts in Experience &amp; Skills or clarify the source
                    before comparing again.
                  </small>
                  {!!report.replacing && (
                    <p className="warning">
                      Saving will withdraw the chosen version from all{" "}
                      {report.replacing} linked records, including those outside
                      this role. Facts that lose their only support will become
                      private and unconfirmed.
                    </p>
                  )}
                  {report.candidates.map(
                    ({ text, relation, related, project }, i) => {
                      const existing = claims.find((c) => c.id === related);
                      return (
                        <div key={i}>
                          <label className="check">
                            <input
                              type="checkbox"
                              disabled={
                                ![
                                  "new",
                                  "corroborating",
                                  "replace",
                                  "restore",
                                ].includes(relation)
                              }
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
                              {project != null && (
                                <small>
                                  {" "}
                                  ·{" "}
                                  {report.projects[project]
                                    ? "Existing project"
                                    : "New project"}{" "}
                                  · {current.projects[project].title}
                                </small>
                              )}
                            </span>
                          </label>
                          {existing && (
                            <small>Existing: {existing.claim_text}</small>
                          )}
                          {choices.includes(i) &&
                            (relation === "replace" ||
                              (relation === "new" &&
                                current.source_kind !==
                                  "owner_correction")) && (
                              <label className="check">
                                <input
                                  type="checkbox"
                                  checked={corrected.includes(i)}
                                  onChange={(e) => {
                                    confirm(false);
                                    correct(
                                      e.target.checked
                                        ? [...corrected, i]
                                        : corrected.filter((n) => n !== i),
                                    );
                                  }}
                                />
                                {relation === "replace"
                                  ? "Replace the existing figure with this corrected wording"
                                  : "Record this wording as my correction"}
                              </label>
                            )}
                        </div>
                      );
                    },
                  )}
                  {choices.some(
                    (i) => report.candidates[i].relation !== "corroborating",
                  ) && (
                    <>
                      <Usage
                        value={use}
                        change={(value) => {
                          permit(value);
                          confirm(false);
                        }}
                      />
                      <small>
                        Applies to new, corrected or reconfirmed facts and new
                        project headings. Existing exclusions and parent
                        permissions still apply.
                      </small>
                    </>
                  )}
                  <label className="check">
                    <input
                      type="checkbox"
                      disabled={!choices.length}
                      checked={independent}
                      onChange={(e) => {
                        attest(e.target.checked);
                        confirm(false);
                      }}
                    />
                    I can verify the selected facts and their project headings
                    independently, even if I withdraw this source.
                  </label>
                  <label className="check">
                    <input
                      type="checkbox"
                      disabled={!choices.length || disputed}
                      checked={consent}
                      onChange={(e) => confirm(e.target.checked)}
                    />
                    I reviewed these excerpts for confidentiality and confirm
                    they describe my own work in this role or project.{" "}
                    {mapped &&
                      "I approve the selected project headings under this role."}
                    {use === "resume" &&
                      " I approve the public wording for résumé use."}
                    {current.supersedes &&
                      " I approve withdrawing the earlier version everywhere."}
                  </label>
                  <small>
                    Only approved wording, source and permission details, dates
                    and fingerprints are saved. Corrections alone do not
                    establish independent support.
                  </small>
                  <button
                    disabled={
                      !scope ||
                      !choices.length ||
                      choices.length > 100 ||
                      disputed ||
                      !consent
                    }
                    onClick={() =>
                      runOnce("Saving evidence", async () => {
                        const saved = await api<Claim[]>("/support/accept", {
                          ...payload(),
                          digest: report.digest,
                          selected: choices,
                          confirmed: consent,
                          confirm_projects: mapped && consent,
                          use,
                          independent,
                          corrected: corrected.filter((i) =>
                            choices.includes(i),
                          ),
                        });
                        update(saved);
                        const remaining = topics(
                          scope!,
                          [...claims, ...saved],
                          roles,
                        );
                        lastSaved.current = `Saved ${choices.length} ${choices.length === 1 ? "excerpt" : "excerpts"} for ${scope!.employer_or_context}. ${remaining.length ? "Strengthen next with " + remaining.map((t) => t.replace("_", "-")).join(", ") + "." : ""}`;
                        advance(lastSaved.current);
                      })
                    }
                  >
                    Save selected excerpts
                  </button>
                </>
              )}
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
            {"document" in source &&
              typeof source.document === "string" &&
              `File ${source.document.slice(0, 8)} · `}
            Version {digest.slice(0, 8)} ·{" "}
            {source.source_kind?.replaceAll("_", " ") ?? "supporting evidence"}
            {"ownership" in source &&
              (source.ownership === "shared"
                ? " · Shared work"
                : " · Individual work")}
            {claim.experience?.independent && " · Independently confirmed"}
          </small>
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
          <button
            className="secondary"
            onClick={() => {
              if (
                window.confirm(
                  "Withdraw this source version from every linked role, project and fact? Records without other support or independent confirmation become private and unconfirmed. Existing downloads cannot be recalled.",
                )
              ) {
                run("Withdrawing source version", async () =>
                  update(
                    await api<Claim[]>(
                      `/support/versions/${digest}`,
                      undefined,
                      "DELETE",
                    ),
                  ),
                );
              }
            }}
          >
            Withdraw this version everywhere
          </button>
        </div>
      ))}
    </details>
  );
}
