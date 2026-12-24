import { useEffect, useRef, useState } from "react";
import { ArrowRight, ShieldCheck } from "lucide-react";
import { api, ApiError, Contact, Data, docName, Preview, Run } from "./api";
import {
  ExperienceSources,
  fileHelp,
  fileTypes,
  Note,
  readSource,
  Source,
} from "./ExperienceSources";
import { useUnsaved } from "./hooks/useUnsaved";

const destinations = {
  role: "Job",
  project: "Project",
  detail: "Detail or skill",
  multiple: "Multiple roles or documents",
};
type Destination = keyof typeof destinations;
type Path = "resume" | "describe" | "add";
type Scope = {
  authorization: string;
  provider: string | null;
  calls: number;
  characters: number;
  sources: { name: string; text: string; withheld: boolean }[];
  warnings: string[];
};
type Props = {
  data: Pick<Data, "claims" | "docs">;
  patch: (data: Partial<Data>) => void;
  run: Run;
  active: boolean;
  onProgress: (value: boolean) => void;
  additive: boolean;
  target?: string;
  initial?: Preview;
  cancel: () => void;
  done: (local: boolean, primary?: Preview) => void;
};
function PersonalDetails({
  draft,
  change,
}: {
  draft: Preview;
  change: (draft: Preview) => void;
}) {
  return (
    <>
      <div>
        <h3>Check personal details</h3>
        <p>
          Remove any remaining names, identifiers and private information.
          Contact details and education stay in Shortlist.{" "}
          {draft.warnings.join(" ")}
        </p>
      </div>
      <label>
        Redacted text
        <textarea
          rows={9}
          maxLength={200000}
          value={draft.redacted_text}
          onChange={(e) => change({ ...draft, redacted_text: e.target.value })}
        />
      </label>
      <details open>
        <summary>Local contact header</summary>
        <p>
          Check every field before using it on résumés. Remove anything picked
          up from private notes.
        </p>
        <div className="columns">
          {(Object.keys(draft.contact_header) as (keyof Contact)[]).map(
            (key) => {
              const value = draft.contact_header[key];
              return (
                <label key={key}>
                  {key.replace("_", " ")}
                  <textarea
                    rows={1}
                    value={
                      Array.isArray(value) ? value.join("\n") : (value ?? "")
                    }
                    onChange={(e) =>
                      change({
                        ...draft,
                        has_contact: false,
                        contact_header: {
                          ...draft.contact_header,
                          [key]:
                            key === "full_name"
                              ? e.target.value
                              : e.target.value.split("\n"),
                        },
                      })
                    }
                  />
                </label>
              );
            },
          )}
        </div>
        <label className="check">
          <input
            type="checkbox"
            checked={!!draft.has_contact}
            onChange={(e) =>
              change({ ...draft, has_contact: e.target.checked })
            }
          />
          Use these reviewed contact details on résumés
        </label>
      </details>
      {draft.confirmed_at && (
        <p className="warning">
          Saving changes to a confirmed source can affect which details are
          available for future builds.
        </p>
      )}
    </>
  );
}

export function ExperienceIntake({
  data,
  patch,
  run,
  active,
  onProgress,
  additive,
  target,
  initial,
  cancel,
  done,
}: Props) {
  const [path, choose] = useState<Path | undefined>(
    additive ? "add" : undefined,
  );
  const [destination, direct] = useState<Destination>(
    target ? "detail" : "multiple",
  );
  const [targetId, attach] = useState(target ?? "");
  const [text, write] = useState("");
  const [description, describe] = useState("");
  const [name, setName] = useState("");
  const [filename, setFilename] = useState("");
  const [sources, change] = useState<Source[]>([]);
  const [reading, setReading] = useState("");
  const [draft, setDraft] = useState(initial);
  const [editing, edit] = useState(!initial);
  const [dirty, mark] = useState(false);
  const [scope, show] = useState<Scope>();
  const [problem, report] = useState("");
  const [busy, wait] = useState(false);
  const heading = useRef<HTMLDivElement>(null);
  const describePath = path === "describe";
  const raw = describePath ? description : text;
  const hasWork = !!(
    text ||
    description ||
    name ||
    sources.length ||
    dirty ||
    reading
  );
  useUnsaved(hasWork);
  const started = hasWork || !!draft || (!!path && !additive);
  useEffect(() => onProgress(started), [started, onProgress]);
  const targets = data.claims.filter(
    (c) =>
      c.verified_by_user &&
      c.kind === "heading" &&
      ["role", "project"].includes(c.category),
  );
  const selected = targets.find((c) => c.id === targetId);
  const destinationLabel = selected
    ? selected.employer_or_context + " · " + selected.claim_text
    : destinations[destination];
  const invalid = sources.some((source) => !source.text.trim() || source.error);
  const disabled = busy || !!reading;
  const canSubmit =
    !invalid &&
    (!targetId || !!selected) &&
    (draft ? !!draft.redacted_text.trim() : sources.length > 0);
  useEffect(() => {
    if (!active) show(undefined);
  }, [active, scope]);
  useEffect(() => {
    if (active && (path || draft)) heading.current?.focus();
  }, [path, editing, !!scope, active]);

  function perform(label: string, action: () => Promise<void>) {
    if (disabled) return;
    report("");
    run(label, async () => {
      wait(true);
      try {
        await action();
      } finally {
        wait(false);
      }
    });
  }
  function remember(doc: Preview) {
    setDraft(doc);
    mark(false);
    edit(false);
    patch({
      docs: [
        doc,
        ...data.docs.filter((d) => d.source_doc_id !== doc.source_doc_id),
      ],
    });
  }
  function open(id: string) {
    if (dirty && !window.confirm("Discard unsaved personal detail edits?"))
      return;
    if (id)
      perform("Opening saved source", async () =>
        remember(await api<Preview>("/intake/documents/" + id)),
      );
    else {
      mark(false);
      setDraft(undefined);
      edit(true);
    }
  }
  async function persist() {
    if (!draft || !dirty) return draft;
    const latest = await api<Preview>(
      "/intake/documents/" + draft.source_doc_id + "/redaction",
      {
        redacted_text: draft.redacted_text,
        contact_header: draft.contact_header,
        approve_contact: !!draft.has_contact,
      },
      "PATCH",
    );
    remember(latest);
    if (latest.redacted_text !== draft.redacted_text)
      throw new ApiError(
        409,
        "Saved text changed. Check the latest redactions before continuing.",
      );
    return latest;
  }
  function submission(primary?: Preview) {
    const notes: Note[] = sources.map(({ filename, text, kind }) => ({
      filename,
      text,
      kind,
    }));
    return {
      source_doc_id: primary?.source_doc_id,
      redacted_sha256: primary?.redacted_sha256,
      notes,
      destination,
      target_id: targetId || undefined,
    };
  }
  function preview() {
    perform("Checking draft scope", async () => {
      const latest = await persist();
      try {
        show(await api<Scope>("/experience/preview", submission(latest)));
      } catch (error) {
        if (
          error instanceof ApiError &&
          [413, 428, 429, 503].includes(error.status)
        ) {
          report(
            error.message +
              " Narrow your selection or save locally without Deep.",
          );
          return;
        }
        throw error;
      }
    });
  }
  function create(local: boolean) {
    perform(local ? "Saving locally" : "Starting your draft", async () => {
      const primary = await persist();
      try {
        const body = { ...submission(primary), local };
        const review = scope ?? (await api<Scope>("/experience/preview", body));
        await api("/experience/sessions", {
          ...body,
          authorization: review.authorization,
        });
      } catch (error) {
        show(undefined);
        if (
          error instanceof ApiError &&
          [409, 413, 428, 429, 503].includes(error.status)
        ) {
          report(error.message + " Review the scope again or save locally.");
          return;
        }
        throw error;
      }
      done(local, primary);
    });
  }
  function back() {
    report("");
    if (scope) show(undefined);
    else if (!editing) edit(true);
    else if (!additive) choose(undefined);
    else if (
      !hasWork ||
      window.confirm(
        "Discard unsaved text and supporting documents? Saved sources will stay in Shortlist.",
      )
    )
      cancel();
  }
  const reviewSources = (
    <ExperienceSources
      sources={sources}
      change={change}
      destination={destinationLabel}
      reading={reading}
      setReading={setReading}
    />
  );
  const saved = data.docs.length > 0 && (
    <label>
      Saved résumés and entries
      <select
        value={draft?.source_doc_id ?? ""}
        onChange={(e) => open(e.target.value)}
      >
        <option value="">Use a new source</option>
        {data.docs.map((d) => (
          <option key={d.source_doc_id} value={d.source_doc_id}>
            {docName(d)}
          </option>
        ))}
      </select>
    </label>
  );
  const canDeep = !!scope?.provider && !!scope.authorization && scope.calls > 0;
  return (
    <div className="experience-intake" tabIndex={-1} ref={heading}>
      <fieldset className="stack" disabled={disabled}>
        {scope ? (
          <>
            <div>
              <h3>Review draft scope</h3>
              <p>Destination · {destinationLabel}</p>
              {canDeep ? (
                <p>
                  Deep will use {scope.provider} to organize, draft and verify
                  this material. Estimated usage · {scope.calls} requests for{" "}
                  {scope.characters.toLocaleString()} characters. Provider
                  charges may apply.
                </p>
              ) : (
                <p>
                  Deep is unavailable for this selection. Save locally to review
                  the original wording.
                </p>
              )}
            </div>
            {scope.warnings.map((warning, i) => (
              <p key={i} className="warning">
                {warning}
              </p>
            ))}
            {scope.sources.map((item, i) => (
              <details className="inset" key={i} open>
                <summary>
                  {item.name} ·{" "}
                  {item.withheld ? "Some or all text withheld" : "Included"}
                </summary>
                {item.text ? <pre>{item.text}</pre> : <p>No text to send.</p>}
              </details>
            ))}
            <p className="info">
              {canDeep &&
                "Create my draft authorizes Deep to use the passages shown above for this session. "}
              Shortlist temporarily stores selected material to finish the
              session and keeps proposed details and source excerpts for your
              review. Nothing is approved for résumés yet.
            </p>
            <div className="end">
              <button className="ghost" onClick={back}>
                Back
              </button>
              <button
                className={canDeep ? "secondary" : ""}
                onClick={() => create(true)}
              >
                Save locally
              </button>
              {canDeep && (
                <button onClick={() => create(false)}>
                  Create my draft <ArrowRight size={16} />
                </button>
              )}
            </div>
          </>
        ) : !editing ? (
          <>
            {draft && (
              <PersonalDetails
                draft={draft}
                change={(value) => {
                  setDraft(value);
                  mark(true);
                }}
              />
            )}
            {reviewSources}
            <p className="info">
              Checking the scope saves any edits to your primary source in
              Shortlist. Supporting documents are processed temporarily. Save
              locally keeps proposals and source excerpts in Shortlist without
              calling Deep. You can review them in the editor.
            </p>
            {!canSubmit && (
              <small>
                Fill in empty text or remove unreadable files before continuing.
              </small>
            )}
            <div className="end">
              <button className="ghost" onClick={back}>
                Back
              </button>
              <button
                className="secondary"
                disabled={!canSubmit}
                onClick={() => create(true)}
              >
                Save locally
              </button>
              <button disabled={!canSubmit} onClick={preview}>
                {sources.length ? "Review draft scope" : "Skip for now"}{" "}
                <ArrowRight size={16} />
              </button>
            </div>
          </>
        ) : !path ? (
          <>
            <h3>Do you have a résumé to start with?</h3>
            <div className="experience-paths">
              <button className="secondary" onClick={() => choose("resume")}>
                Yes, use my résumé <ArrowRight size={16} />
              </button>
              <span>or</span>
              <button className="secondary" onClick={() => choose("describe")}>
                No, start from scratch <ArrowRight size={16} />
              </button>
            </div>
            {saved}
          </>
        ) : (
          <>
            {additive ? (
              <>
                <p>
                  New material goes to the editor for review. Your approved
                  experience stays in place.
                </p>
                <div className="columns">
                  <label>
                    What are you adding?
                    <select
                      value={destination}
                      onChange={(e) => {
                        direct(e.target.value as Destination);
                        attach("");
                      }}
                    >
                      {Object.entries(destinations).map(([key, value]) => (
                        <option key={key} value={key}>
                          {value}
                        </option>
                      ))}
                    </select>
                  </label>
                  {destination === "detail" &&
                    (targets.length > 0 || targetId) && (
                      <label>
                        Add to
                        <select
                          value={targetId}
                          onChange={(e) => attach(e.target.value)}
                        >
                          <option value="">Standalone detail or skill</option>
                          {targetId && !selected && (
                            <option value={targetId}>
                              Unavailable · choose another destination
                            </option>
                          )}
                          {targets.map((c) => (
                            <option key={c.id} value={c.id}>
                              {c.employer_or_context} · {c.claim_text}
                            </option>
                          ))}
                        </select>
                      </label>
                    )}
                </div>
                {saved}
              </>
            ) : (
              <h3>
                {describePath
                  ? "Describe your experience"
                  : "Upload or paste a résumé"}
              </h3>
            )}
            {describePath && (
              <p>
                One project, role or ordinary paragraph is enough. Dates and job
                titles are optional.
              </p>
            )}
            <label>
              Full name{(describePath || additive) && " (optional)"}
              <input
                value={name}
                required={path === "resume"}
                maxLength={200}
                placeholder="For name redaction"
                onChange={(e) => setName(e.target.value)}
              />
            </label>
            {!describePath && !text && (
              <label>
                {additive ? "Upload a primary document" : "Import PDF or DOCX"}
                <input
                  type="file"
                  accept={fileTypes}
                  onChange={(e) => {
                    const file = e.target.files?.[0];
                    e.target.value = "";
                    if (!file) return;
                    perform("Reading document", async () => {
                      try {
                        write(await readSource(file));
                        setFilename(file.name.slice(0, 255));
                      } catch (error) {
                        if (error instanceof ApiError && error.status === 401)
                          throw error;
                        report(
                          (error instanceof ApiError
                            ? error.message
                            : "Couldn’t read this document.") +
                            " Paste the text or describe your experience.",
                        );
                      }
                    });
                  }}
                />
                <small>{fileHelp}</small>
              </label>
            )}
            {filename && !describePath && (
              <p>{filename} · Check column order and add any missing text.</p>
            )}
            <label>
              {describePath
                ? "Experience notes"
                : additive
                  ? "Experience or skill"
                  : "Resume text"}
              <textarea
                rows={8}
                maxLength={200000}
                value={raw}
                onChange={(e) => {
                  if (describePath) describe(e.target.value);
                  else {
                    write(e.target.value);
                    if (!e.target.value) setFilename("");
                  }
                }}
                placeholder={
                  path === "resume"
                    ? "Paste your résumé here."
                    : "What did you work on? What did you do and what changed?"
                }
              />
            </label>
            {additive && reviewSources}
            <p className="row">
              <ShieldCheck size={18} />
              Previewing saves the original primary text on your Shortlist
              server for redaction. It makes no model request. Supporting files
              stay separate.
            </p>
            {path === "resume" && (
              <small>
                Enter your name and résumé text to preview redactions.
              </small>
            )}
            {additive && (
              <small>
                Type or upload your experience, or include supporting files
                alone. For a local job or project, start a heading with #
                followed by a space and its title.
              </small>
            )}
            {invalid && (
              <small>Fill in empty text or remove unreadable files.</small>
            )}
            <div className="end">
              <button className="ghost" onClick={back}>
                {additive ? "Cancel" : "Back"}
              </button>
              {draft && (
                <button className="secondary" onClick={() => edit(false)}>
                  Return to personal details
                </button>
              )}
              <button
                disabled={
                  (!raw.trim() && !(additive && sources.length)) ||
                  invalid ||
                  (!!targetId && !selected) ||
                  (path === "resume" && !name.trim())
                }
                onClick={() => {
                  if (
                    dirty &&
                    !window.confirm(
                      "Discard unsaved redaction and contact edits?",
                    )
                  )
                    return;
                  if (!raw.trim()) {
                    setDraft(undefined);
                    mark(false);
                    edit(false);
                    return;
                  }
                  perform("Removing personal details", async () =>
                    remember(
                      await api<Preview>("/intake/scrub-preview", {
                        raw_text: raw,
                        full_name: name.trim() || null,
                        filename:
                          (!describePath && filename) ||
                          (path === "resume"
                            ? "Resume "
                            : "Experience notes ") +
                            (data.docs.length + 1),
                      }),
                    ),
                  );
                }}
              >
                Preview redactions <ArrowRight size={16} />
              </button>
            </div>
          </>
        )}
        {problem && (
          <div className="warning" role="alert">
            {problem}
          </div>
        )}
      </fieldset>
    </div>
  );
}
