import { useState, useRef, useLayoutEffect } from "react";
import {
  ArrowRight,
  Check,
  Plus,
  ShieldCheck,
  SlidersHorizontal,
  FileText,
  BadgeCheck,
  ChevronDown,
  Trash2,
} from "lucide-react";
import {
  api,
  ApiError,
  waitForExtraction,
  Claim,
  Contact,
  DocumentInfo,
  Data,
  docName,
  Preview,
  Profile,
  Run,
} from "./api";
import { useUnsaved } from "./hooks/useUnsaved";
import { CriteriaEditor } from "./CriteriaEditor";
import { Choices } from "./Choices";
import { adjacentOptions, roleAliases, roles, suggestions } from "./roles";
import { Trail } from "./Trail";
import { EvidenceQuestion, Limits, topics } from "./EvidenceQuestion";
import { Citations, readMaterial, SupportingImport } from "./SupportingImport";
import "./Experience.css";
import { prepareExtractionChime, playExtractionChime } from "./extractionChime";

type Props = {
  data: Data;
  patch: (data: Partial<Data>) => void;
  run: Run;
  next: () => void;
  panel?: string;
  active?: boolean;
  onExtracted?: () => void;
  navigate?: (path: string) => void;
};
const lines = (value: string) =>
  value
    .split("\n")
    .map((v) => v.trim())
    .filter(Boolean);
const list = (value: string) =>
  value
    .split(",")
    .map((v) => v.trim())
    .filter(Boolean);
const levels = [
  "intern",
  "junior",
  "intermediate",
  "senior",
  "lead",
  "principal",
  "executive",
];
function Hometown({
  initial,
  locations,
  cities,
}: {
  initial: string;
  locations: string[];
  cities: string[];
}) {
  const [town, setTown] = useState(initial);
  const [message, report] = useState("");
  const [finding, busy] = useState(false);
  const attempt = useRef(0);
  function choose(value: string) {
    attempt.current++;
    busy(false);
    setTown(value);
    report("");
  }
  function locate() {
    if (window.isSecureContext === false || !navigator.geolocation) {
      report(
        "Device location needs HTTPS or localhost. Select a preferred city or enter your hometown.",
      );
      return;
    }
    const id = ++attempt.current;
    busy(true);
    report("Finding the nearest Canadian city…");
    navigator.geolocation.getCurrentPosition(
      async ({ coords }) => {
        if (id !== attempt.current) return;
        try {
          const centres = await api<Record<string, [number, number]>>(
            "/profile/locations/centres",
          );
          if (id !== attempt.current) return;
          const rad = Math.PI / 180;
          let best = 50,
            city = "";
          for (const [label, [lat, lon]] of Object.entries(centres)) {
            const h =
              Math.sin(((lat - coords.latitude) * rad) / 2) ** 2 +
              Math.cos(lat * rad) *
                Math.cos(coords.latitude * rad) *
                Math.sin(((lon - coords.longitude) * rad) / 2) ** 2;
            const km = 12742 * Math.asin(Math.sqrt(h));
            if (km < best) {
              city = label;
              best = km;
            }
          }
          if (city && coords.accuracy <= 50000) {
            setTown(city);
            report("Nearest listed city. Check the match before saving.");
          } else
            report(
              "No reliable nearby match. Select a city or enter your hometown.",
            );
        } catch {
          if (id === attempt.current)
            report("City list unavailable. Enter your hometown manually.");
        } finally {
          if (id === attempt.current) busy(false);
        }
      },
      (error) => {
        if (id !== attempt.current) return;
        busy(false);
        report(
          error.code === 1
            ? "Location permission denied. Select a city or enter your hometown."
            : "Location unavailable. Try again or enter your hometown.",
        );
      },
      { timeout: 10000, maximumAge: 300000 },
    );
  }
  return (
    <div className="picker">
      <label>
        Hometown
        <input
          name="hometown"
          maxLength={150}
          list="canadian-cities"
          placeholder="Kitchener, ON"
          value={town}
          onChange={(e) => choose(e.target.value)}
        />
      </label>
      <datalist id="canadian-cities">
        {cities.map((c) => (
          <option key={c} value={c} />
        ))}
      </datalist>
      <div className="chips">
        <button
          type="button"
          className="secondary"
          disabled={finding}
          onClick={locate}
        >
          Use my location
        </button>
        {locations
          .filter((city) => cities.includes(city))
          .map((city) => (
            <button
              key={city}
              type="button"
              className="secondary"
              onClick={() => choose(city)}
            >
              Use {city}
            </button>
          ))}
      </div>
      <small role="status">
        {message ||
          "Shortlist matches your location in this browser. Only the city is saved."}
      </small>
    </div>
  );
}

function Preferences({
  docs,
  cities,
  profile,
  save,
}: {
  docs: DocumentInfo[];
  cities: string[];
  profile: Profile;
  save: (p: Partial<Profile>) => void;
}) {
  const [guided, setGuided] = useState(false);
  const [changed, markChanged] = useState(false);
  useUnsaved(changed);
  const [step, setStep] = useState(0);
  const p = profile.preferences;
  const [resumeContact, setResumeContact] = useState(
    p.resume_contact ?? "auto",
  );
  const [limited, limit] = useState(p.resume_sources != null);
  const contacts = docs.filter((d) => d.confirmed_at && d.has_contact);
  const [criteria, setCriteria] = useState(p.criteria ?? null);
  const [targets, setTargets] = useState(p.target_roles);
  const [targetMin, setTargetMin] = useState(
    String(p.target_salary_min_cad ?? ""),
  );
  const modes = ["remote", "hybrid", "onsite"];
  const [locations, setLocations] = useState(p.target_locations);
  const [adjacent, setAdjacent] = useState(
    Array.isArray(profile.expanded_roles.adjacent)
      ? profile.expanded_roles.adjacent
      : [],
  );
  const adjacentChoices = adjacentOptions(targets);
  const recommended = suggestions(targets, adjacent);
  return (
    <form
      className="stack"
      noValidate={guided}
      onChange={() => markChanged(true)}
      onSubmit={(e) => {
        e.preventDefault();
        if (guided) {
          const invalid = e.currentTarget.querySelector<HTMLInputElement>(
            step < 5
              ? `:scope > :not([hidden]) input:invalid`
              : "input:invalid",
          );
          if (invalid) {
            if (invalid.closest("[hidden]")) setGuided(false);
            requestAnimationFrame(() => invalid.reportValidity());
            return;
          }
        }
        if (guided && step < 5) {
          setStep(step + 1);
          return;
        }
        const f = new FormData(e.currentTarget);
        const min = levels.indexOf(String(f.get("min")));
        const max = levels.indexOf(String(f.get("max")));
        if (max >= 0 && min > max) {
          if (guided) setStep(3);
          const field =
            e.currentTarget.querySelector<HTMLSelectElement>("[name=max]")!;
          field.setCustomValidity(
            "Choose a maximum at or above the minimum seniority.",
          );
          requestAnimationFrame(() => field.reportValidity());
          return;
        }
        const get = (key: string) => String(f.get(key) || "").trim();
        const aliases: Record<string, string[]> = {};
        for (const line of lines(get("aliases"))) {
          const [name, ...rest] = line.split("=");
          if (name.trim()) aliases[name.trim()] = list(rest.join("="));
        }
        save({
          preferences: {
            ...p,
            resume_sources: f.has("limitSources")
              ? f.getAll("resumeSource").map(String)
              : null,
            resume_contact: resumeContact === "auto" ? null : resumeContact,
            criteria,
            target_roles: targets,
            target_locations: locations,
            hometown: get("hometown") || null,
            commute_radius: get("radius") ? Number(get("radius")) : null,
            commute_unit: get("unit") === "km" ? "km" : "minutes",
            work_modes: f.getAll("mode").map(String),
            min_salary_cad: get("salary") || null,
            require_salary: f.has("require_salary"),
            target_salary_min_cad: targetMin ? Number(targetMin) : null,
            target_salary_max_cad: get("targetMax")
              ? Number(get("targetMax"))
              : null,
            desired_seniority: f.getAll("desired").map(String),
            preferred_work_modes: f.getAll("preferred").map(String),
            avoid_roles: lines(get("avoid")),
            work_context: get("context"),
            canada_remote_ok: f.has("remote"),
            min_seniority: get("min") || null,
            max_seniority: get("max") || null,
            blocked_companies: list(get("blocked")),
            blocked_terms: list(get("terms")),
            dealbreakers: list(get("dealbreakers")),
          },
          expanded_roles: {
            ...profile.expanded_roles,
            adjacent,
          },
          skill_aliases: aliases,
        });
      }}
    >
      <div className="spread">
        <small role="status">
          {guided
            ? "Question " + (step + 1) + " of 6 · All questions are optional"
            : "Set the preferences that matter to you."}
        </small>
        <button
          className="secondary"
          type="button"
          onClick={() => setGuided(!guided)}
        >
          {guided ? "Show all preferences" : "Guide me through setup"}
        </button>
      </div>
      <div className="stack" hidden={guided && step !== 0}>
        <h3>What work would you like to do?</h3>
        <Choices
          label="Target roles"
          values={targets}
          options={roles}
          aliases={roleAliases}
          change={setTargets}
          placeholder="Try software developer, nurse, electrician…"
        />
        <small>
          Choose a match or press Enter to add a custom entry. Remove selections
          with ×.
        </small>
        <Choices
          label="Adjacent roles"
          values={adjacent}
          options={adjacentChoices}
          aliases={roleAliases}
          change={setAdjacent}
          placeholder={
            targets.length === 0
              ? "Add target roles first, or type a related role"
              : adjacentChoices.length > 0
                ? "Search related roles or add your own"
                : "Type a related role and press Enter"
          }
        />
        {recommended.length > 0 && (
          <div>
            <small>Suggested from your targets · select to include</small>
            <div className="chips">
              {recommended.map((r) => (
                <button
                  type="button"
                  className="secondary"
                  key={r}
                  onClick={() => setAdjacent([...adjacent, r])}
                >
                  <Plus size={14} />
                  {r}
                </button>
              ))}
            </div>
          </div>
        )}
        <label>
          Roles to exclude by title (one per line)
          <textarea name="avoid" defaultValue={p.avoid_roles?.join("\n")} />
        </label>
        <label>
          Preferred work context
          <textarea
            name="context"
            maxLength={2000}
            placeholder="I prefer small teams and hands-on technical work."
            defaultValue={p.work_context}
          />
        </label>
      </div>
      <div className="stack" hidden={guided && step !== 1}>
        <h3>Where could you commute?</h3>
        <Choices
          label="Preferred locations"
          values={locations}
          options={["Remote Canada", ...cities]}
          change={setLocations}
          placeholder="Search cities or add your own"
        />
        <div className="columns">
          <Hometown
            initial={p.hometown ?? ""}
            cities={cities}
            locations={locations}
          />
          <div className="columns">
            <div className="picker">
              <label>
                Commute radius
                <input
                  type="number"
                  name="radius"
                  aria-describedby="radius-hint"
                  min="0.1"
                  max="10000"
                  step="any"
                  placeholder="30"
                  defaultValue={p.commute_radius ?? ""}
                />
              </label>
              <small id="radius-hint">Enter 0.1–10,000 or leave blank.</small>
            </div>
            <label>
              Measure
              <select name="unit" defaultValue={p.commute_unit || "minutes"}>
                <option value="minutes">Driving minutes</option>
                <option value="km">Kilometres</option>
              </select>
            </label>
          </div>
        </div>
        <small>
          For hybrid and onsite jobs, Discovery checks your preferred cities and
          hometown. A radius also allows nearby cities in your home province,
          using straight-line kilometres or estimated driving minutes. Add other
          cities explicitly if you would commute or relocate there. Remote
          Canada applies to fully remote jobs, not office visits.
        </small>
      </div>
      <div className="stack" hidden={guided && step !== 2}>
        <h3>Which work arrangements suit you?</h3>
        <fieldset>
          <legend>Allowed arrangements (hard constraint)</legend>
          <div className="options">
            {modes.map((mode) => (
              <label key={mode}>
                <input
                  name="mode"
                  value={mode}
                  type="checkbox"
                  defaultChecked={p.work_modes.includes(mode)}
                />
                {mode}
              </label>
            ))}
          </div>
        </fieldset>
        <label className="check">
          <input
            type="checkbox"
            name="remote"
            defaultChecked={p.canada_remote_ok}
          />
          Include remote roles open to candidates across Canada
        </label>
        <fieldset>
          <legend>Preferred arrangements (not required)</legend>
          <div className="options">
            {modes.map((mode) => (
              <label key={mode}>
                <input
                  name="preferred"
                  value={mode}
                  type="checkbox"
                  defaultChecked={p.preferred_work_modes?.includes(mode)}
                />
                Prefer {mode}
              </label>
            ))}
          </div>
        </fieldset>
      </div>
      <div className="stack" hidden={guided && step !== 3}>
        <h3>What salary and seniority are you targeting?</h3>
        <strong>Hard constraints</strong>
        <label className="check">
          <input
            type="checkbox"
            name="require_salary"
            defaultChecked={p.require_salary}
          />
          Require a posted salary
        </label>
        <div className="columns">
          <label>
            Minimum annual salary (CAD)
            <input
              type="text"
              name="salary"
              placeholder="85,000 or 85.5K"
              defaultValue={p.min_salary_cad ?? ""}
            />
          </label>
          {(["min", "max"] as const).map((k) => (
            <label key={k}>
              {k === "min" ? "Minimum" : "Maximum"} seniority
              <select
                name={k}
                onChange={(e) =>
                  e.currentTarget.form
                    ?.querySelector<HTMLSelectElement>("[name=max]")
                    ?.setCustomValidity("")
                }
                defaultValue={
                  p[k === "min" ? "min_seniority" : "max_seniority"] ?? ""
                }
              >
                <option value="">Any</option>
                {levels.map((v) => (
                  <option key={v}>{v}</option>
                ))}
              </select>
            </label>
          ))}
        </div>
        <strong>Preferences (not required)</strong>
        <div className="columns">
          <label>
            Target annual salary from (CAD)
            <input
              type="number"
              min="0"
              max="2147483647"
              value={targetMin}
              onChange={(e) => setTargetMin(e.target.value)}
            />
          </label>
          <label>
            Target annual salary to (CAD)
            <input
              name="targetMax"
              type="number"
              min={targetMin || 0}
              max="2147483647"
              defaultValue={p.target_salary_max_cad ?? ""}
            />
          </label>
        </div>
        <fieldset>
          <legend>Desired seniority</legend>
          <div className="options">
            {levels.map((level) => (
              <label key={level}>
                <input
                  name="desired"
                  type="checkbox"
                  value={level}
                  defaultChecked={p.desired_seniority?.includes(level)}
                />
                {level}
              </label>
            ))}
          </div>
        </fieldset>
      </div>
      <div className="stack" hidden={guided && step !== 4}>
        <h3>What would rule out a job?</h3>
        <label>
          Blocked companies
          <input name="blocked" defaultValue={p.blocked_companies.join(", ")} />
        </label>
        <label>
          Blocked terms
          <input name="terms" defaultValue={p.blocked_terms.join(", ")} />
        </label>
        <label>
          Dealbreakers
          <input name="dealbreakers" defaultValue={p.dealbreakers.join(", ")} />
        </label>
      </div>
      <div className="stack" hidden={guided && step !== 5}>
        <details className="stack">
          <summary>Resume sources and contact details</summary>
          <p>
            By default, builds use verified entries and confirmed uploads.
            Choose specific documents to limit future builds.
          </p>
          <label className="check">
            <input
              type="checkbox"
              name="limitSources"
              checked={limited}
              onChange={(e) => limit(e.target.checked)}
            />
            Only use the sources checked below
          </label>
          <label className="check">
            <input
              type="checkbox"
              name="resumeSource"
              value="manual"
              disabled={!limited}
              defaultChecked={p.resume_sources?.includes("manual") ?? true}
            />
            Verified manual entries without a document
          </label>
          {docs.map((d) => (
            <label className="check" key={d.source_doc_id}>
              <input
                type="checkbox"
                disabled={!limited}
                name="resumeSource"
                value={d.source_doc_id}
                defaultChecked={p.resume_sources?.includes(d.source_doc_id)}
              />
              {docName(d)}
              {!d.confirmed_at && " · Local or unconfirmed"}
            </label>
          ))}
          <label>
            Default contact details
            <select
              name="resumeContact"
              value={resumeContact}
              onChange={(e) => setResumeContact(e.target.value)}
            >
              <option value="auto">Latest approved contact header</option>
              <option value="">No contact details</option>
              {resumeContact &&
                resumeContact !== "auto" &&
                !contacts.some((d) => d.source_doc_id === resumeContact) && (
                  <option value={resumeContact}>
                    Unavailable · choose another header
                  </option>
                )}
              {contacts.map((d) => (
                <option key={d.source_doc_id} value={d.source_doc_id}>
                  {docName(d)}
                </option>
              ))}
            </select>
          </label>
        </details>
        <h3>Which names describe the same skill?</h3>
        <label>
          Skill aliases
          <textarea
            name="aliases"
            placeholder="Postgres = PostgreSQL, PG"
            defaultValue={Object.entries(profile.skill_aliases)
              .map(([n, a]) => n + " = " + a.join(", "))
              .join("\n")}
          />
          <small>One group per line. Separate alternatives with commas.</small>
        </label>
      </div>
      <div hidden={guided && step !== 5}>
        <CriteriaEditor value={criteria} change={setCriteria} cities={cities} />
      </div>
      <div className="end">
        {guided && step > 0 && (
          <button
            type="button"
            className="secondary"
            onClick={() => setStep(step - 1)}
          >
            Back
          </button>
        )}
        <button>
          {guided && step < 5 ? "Next question" : "Save & continue"}{" "}
          <ArrowRight size={17} />
        </button>
      </div>
    </form>
  );
}

function Intake({
  data,
  patch,
  run,
  done,
}: Omit<Props, "next"> & { done: () => void }) {
  const [fileName, setFileName] = useState("");
  const [elapsed, setElapsed] = useState<number>();
  const [dirty, markDirty] = useState(false);
  const [draft, set] = useState<Preview>(),
    [confirmed, confirm] = useState(false);
  const [name, setName] = useState(""),
    [text, setText] = useState(""),
    [saved, setSaved] = useState(false);
  const [describe, setDescribe] = useState(false);
  const [notes, setNotes] = useState("");
  useUnsaved(dirty || !!text || !!name || !!notes);
  function change(value?: Preview, edited = false) {
    markDirty(edited);
    set(value);
    confirm(false);
    setSaved(false);
  }
  async function persist(d: Preview) {
    const latest = await api<Preview>(
      "/intake/documents/" + d.source_doc_id + "/redaction",
      {
        redacted_text: d.redacted_text,
        contact_header: d.contact_header,
        approve_contact: !!d.has_contact,
      },
      "PATCH",
    );
    change(latest);
    patch({
      docs: data.docs.map((doc) =>
        doc.source_doc_id === latest.source_doc_id ? latest : doc,
      ),
    });
    setSaved(true);
    return latest;
  }
  return (
    <div className="stack">
      {data.docs.length > 0 && (
        <label>
          Saved resumes and entries
          <select
            value={draft?.source_doc_id || ""}
            onChange={(e) => {
              const id = e.target.value;
              if (
                dirty &&
                !window.confirm("Discard unsaved redaction and contact edits?")
              )
                return;
              if (!id) change();
              else
                run("Opening resume", async () =>
                  change(await api<Preview>("/intake/documents/" + id)),
                );
            }}
          >
            <option value="">Add a new resume or description</option>
            {data.docs.map((d) => (
              <option key={d.source_doc_id} value={d.source_doc_id}>
                {docName(d)}
              </option>
            ))}
          </select>
        </label>
      )}
      {!draft ? (
        <form
          className="stack"
          onSubmit={(e) => {
            e.preventDefault();
            run("Removing contact details", async () => {
              const result = await api<Preview>("/intake/scrub-preview", {
                raw_text: describe ? notes : text,
                full_name: name || null,
                filename: describe
                  ? "Experience notes " + (data.docs.length + 1)
                  : fileName || "Resume " + (data.docs.length + 1),
              });
              change(result);
              patch({ docs: [result, ...data.docs] });
              if (describe) setNotes("");
              else {
                setText("");
                setFileName("");
              }
              setName("");
            });
          }}
        >
          <div
            className="experience-paths"
            role="group"
            aria-label="How to add experience"
          >
            <button
              className="secondary"
              type="button"
              aria-pressed={!describe}
              onClick={() => setDescribe(false)}
            >
              Upload or paste a resume
            </button>
            <span>or</span>
            <button
              className="secondary"
              type="button"
              aria-pressed={describe}
              onClick={() => setDescribe(true)}
            >
              Describe your experience
            </button>
          </div>
          {data.claims.length > 0 && (
            <p>
              New details are added for review. Your existing experience stays
              intact.
            </p>
          )}
          <label>
            Full name{describe && " (optional)"}
            <input
              required={!describe}
              value={name}
              maxLength={200}
              onChange={(e) => setName(e.target.value)}
              placeholder={
                describe
                  ? "If you mention your name, enter it here for redaction"
                  : "As it appears on your resume"
              }
            />
          </label>
          {!describe && !text && (
            <label>
              Import PDF or DOCX
              <input
                type="file"
                accept=".pdf,.docx,.md,.txt"
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  e.target.value = "";
                  if (!file) return;
                  run("Reading resume locally", async () => {
                    setText(await readMaterial(file));
                    setFileName(file.name.slice(0, 255));
                  });
                }}
              />
              <small>
                Markdown and plain text also accepted. Up to 5 MiB · Text PDFs
                up to 30 pages. Attach supporting files after confirming your
                roles in Experience &amp; Skills.
              </small>
            </label>
          )}
          {!describe && fileName && text && (
            <div className="inset">
              <strong>{fileName}</strong>
              <p>
                Check column order and missing text before previewing. Only the
                text you review is saved.
              </p>
              <button
                type="button"
                className="ghost"
                onClick={() => {
                  setFileName("");
                  setText("");
                }}
              >
                Clear import
              </button>
            </div>
          )}
          <label>
            {describe ? "Experience notes" : "Resume text"}
            <textarea
              rows={10}
              required
              maxLength={200000}
              value={describe ? notes : text}
              onChange={(e) => {
                if (describe) return setNotes(e.target.value);
                setText(e.target.value);
                if (!e.target.value) setFileName("");
              }}
              placeholder={
                describe
                  ? "Name the role, project and dates. What problem did you own? What did you change, why, and how did you check it worked? Include scale or outcomes only if known. Rough notes are fine."
                  : "Paste a regular resume or a detailed career document. Plain text is fine."
              }
            />
          </label>
          <p className="row">
            <ShieldCheck size={18} />
            Your original stays on this server. Previewing is free and local.
          </p>
          <div className="end">
            <button>
              Preview redactions <ArrowRight size={16} />
            </button>
          </div>
        </form>
      ) : (
        <>
          <div className="info">
            Remove any remaining personal details or identifiers. Only the
            edited text below goes to the model. {draft.warnings.join(" ")}
          </div>
          <label>
            Redacted text
            <textarea
              rows={10}
              value={draft.redacted_text}
              onChange={(e) =>
                change({ ...draft, redacted_text: e.target.value }, true)
              }
            />
          </label>
          <details open>
            <summary>
              Local contact header <ChevronDown size={16} />
            </summary>
            <p>
              Review every field. The scanner can pick up contact details from
              private notes. Remove anything you don’t want on your resume.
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
                          Array.isArray(value)
                            ? value.join("\n")
                            : (value ?? "")
                        }
                        onChange={(e) =>
                          change(
                            {
                              ...draft,
                              has_contact: false,
                              contact_header: {
                                ...draft.contact_header,
                                [key]:
                                  key === "full_name"
                                    ? e.target.value
                                    : e.target.value.split("\n"),
                              },
                            },
                            true,
                          )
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
                  change({ ...draft, has_contact: e.target.checked }, true)
                }
              />
              Use these reviewed contact details on resumes
            </label>
          </details>
          {data.highClaimLimits && (
            <p className="info">
              Shortlist reserves {data.highClaimLimits.tokens.toLocaleString()}{" "}
              tokens per attempt for DeepSeek reasoning and extracted details.
              Shortlist will wait up to {data.highClaimLimits.seconds} seconds.
              For faster extraction, choose Low under Settings → Models &amp;
              system → Model connection.
            </p>
          )}
          <label className="check">
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(e) => confirm(e.target.checked)}
            />
            I reviewed the redacted text and approve sending it to the Deep
            model.
          </label>
          {elapsed !== undefined && (
            <p role="status">
              Extracting experience with Deep · {elapsed}s. You can leave this
              page or close the tab. Your drafts will appear in Experience &
              Skills.
            </p>
          )}
          <div className="end">
            <button
              className="secondary"
              disabled={!draft.redacted_text.trim()}
              onClick={() =>
                run("Saving preview", async () => {
                  await persist(draft);
                })
              }
            >
              {saved ? "Saved locally" : "Save locally"}
            </button>
            <button
              disabled={!confirmed || !draft.redacted_text.trim()}
              onClick={() =>
                run("Extracting experience and skills", async () => {
                  const chime = prepareExtractionChime();
                  const latest = await persist(draft);
                  if (latest.redacted_text !== draft.redacted_text)
                    throw new ApiError(
                      409,
                      "Saved text changed. Review the latest preview before sending.",
                    );
                  const body = {
                    redacted_sha256: latest.redacted_sha256,
                    confirm_redaction_reviewed: true,
                  };
                  const confirmation = await api<{ confirmed_at: string }>(
                    "/intake/documents/" + latest.source_doc_id + "/confirm",
                    body,
                  );
                  patch({
                    docs: data.docs.map((d) =>
                      d.source_doc_id === latest.source_doc_id
                        ? { ...latest, confirmed_at: confirmation.confirmed_at }
                        : d,
                    ),
                  });
                  const { id } = await api<{ id: string }>(
                    "/intake/extractions",
                    {
                      ...body,
                      source_doc_id: latest.source_doc_id,
                    },
                  );
                  setElapsed(0);
                  try {
                    patch({ claims: await waitForExtraction(id, setElapsed) });
                    change();
                    done();
                    playExtractionChime(chime);
                  } finally {
                    setElapsed(undefined);
                  }
                })
              }
            >
              Extract experience & skills <ArrowRight size={16} />
            </button>
          </div>
        </>
      )}
    </div>
  );
}

function ExperienceForm({
  cancel,
  save,
}: {
  cancel: () => void;
  save: (entry: Record<string, FormDataEntryValue>) => void;
}) {
  const [job, setJob] = useState(true);
  const [dirty, markDirty] = useState(false);
  useUnsaved(dirty);
  return (
    <form
      className="stack inset"
      onChange={() => markDirty(true)}
      onSubmit={(e) => {
        e.preventDefault();
        save(Object.fromEntries(new FormData(e.currentTarget)));
      }}
    >
      <h3>Add job or project</h3>
      <div className="columns">
        <label>
          Entry type
          <select
            name="kind"
            value={job ? "job" : "project"}
            onChange={(e) => setJob(e.target.value === "job")}
          >
            <option value="job">Job</option>
            <option value="project">Project</option>
          </select>
        </label>
        <label>
          {job ? "Job title" : "Project name"}
          <input name="title" required maxLength={200} />
        </label>
        <label>
          {job ? "Employer" : "Employer (optional)"}
          <input name="employer" required={job} maxLength={200} />
        </label>
        <label>
          Dates (optional)
          <input
            name="date_range"
            maxLength={100}
            placeholder="May 2025 – Present"
          />
        </label>
      </div>
      <label>
        Responsibilities and results
        <textarea
          name="details"
          required
          rows={5}
          maxLength={100000}
          placeholder="Enter one accomplishment per line."
        />
      </label>
      <p>
        Write one resume-ready line per accomplishment. Include the problem,
        your decision and the result. Add separate lines for testing, scale or
        production support when relevant. Each line becomes a detail you can
        edit and confirm. This saves a separate source locally without sending
        anything to a model.
      </p>
      <div className="end">
        <button type="button" className="ghost" onClick={cancel}>
          Cancel
        </button>
        <button>Save details for review</button>
      </div>
    </form>
  );
}

type DeleteSelection = { label: string; items: Claim[] };

function DeleteClaimsDialog({
  selection,
  cancel,
  confirm,
}: {
  selection: DeleteSelection;
  cancel: () => void;
  confirm: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const panel = dialog.current!;
    panel.showModal();
    panel.querySelector("button")?.focus();
    return () => panel.close();
  }, []);
  const { label, items } = selection;
  const verified = items.filter((c) => c.verified_by_user).length;
  const count = items.length === 1 ? "1 detail" : items.length + " details";
  return (
    <dialog
      ref={dialog}
      className="card delete-claims"
      aria-labelledby="delete-claims-title"
      aria-describedby="delete-claims-context delete-claims-warning"
      onCancel={cancel}
    >
      <div className="title">
        <Trash2 size={20} aria-hidden="true" />
        <h2 id="delete-claims-title">Delete {count}?</h2>
      </div>
      <p id="delete-claims-context">
        <strong>{label}</strong>
        <br />
        {verified} confirmed · {items.length - verified} need
        {items.length - verified === 1 ? "s" : ""} review
      </p>
      <ul className="inset" aria-label="Details to delete">
        {items.map((item) => (
          <li key={item.id}>{item.claim_text}</li>
        ))}
      </ul>
      <p id="delete-claims-warning">
        This cannot be undone. Your saved sources will stay intact.
        {verified > 0 &&
          " You won’t be able to export drafts that rely on deleted details."}
      </p>
      <div className="end">
        <button type="button" className="ghost" onClick={cancel}>
          Cancel
        </button>
        <button
          type="button"
          className="secondary danger-text"
          onClick={confirm}
        >
          Delete {count}
        </button>
      </div>
    </dialog>
  );
}

function Claims({
  data,
  patch,
  run,
  next,
  active,
  addMore,
}: Props & { addMore: () => void }) {
  const [adding, setAdding] = useState(false);
  const [deletion, setDeletion] = useState<DeleteSelection | null>(null);
  function applyGroup(items: Claim[], deleting: boolean) {
    const targets = deleting ? items : items.filter((c) => !c.verified_by_user);
    const ids = new Set(targets.map((c) => c.id));
    const body = {
      claim_ids: [...ids],
      updated_at: Object.fromEntries(targets.map((c) => [c.id, c.updated_at])),
    };
    run(deleting ? "Deleting details" : "Confirming details", async () => {
      if (deleting) {
        await api("/claims/delete-bulk", body);
        patch({ claims: data.claims.filter((c) => !ids.has(c.id)) });
      } else {
        const result = await api<{ claims: Claim[] }>("/claims/verify-bulk", {
          ...body,
          verified: true,
        });
        const updated = new Map(result.claims.map((c) => [c.id, c]));
        patch({ claims: data.claims.map((c) => updated.get(c.id) ?? c) });
      }
    });
  }
  const [editing, edit] = useState<Claim | null>();
  const [related, setRelated] = useState<Claim>();
  const editor = useRef<HTMLFormElement>(null);
  const [unsaved, markUnsaved] = useState(false);
  const [support, setSupport] = useState<string>();
  const [session, start] = useState<{ id: string; topic: string }[]>([]);
  const [step, advance] = useState(0);
  const [answer, setAnswer] = useState("");
  const [notice, setNotice] = useState("");
  const prompt = useRef<HTMLHeadingElement>(null);
  const scope = data.claims.find(
    (c) =>
      c.id === session[step]?.id &&
      ["role", "project"].includes(c.category) &&
      c.verified_by_user &&
      (!c.parent_id ||
        data.claims.some((p) => p.id === c.parent_id && p.verified_by_user)),
  );
  const question = scope ? session[step] : undefined;
  useLayoutEffect(() => {
    if (question) prompt.current?.focus();
    else if (session[step]) {
      start([]);
      setAnswer("");
      setNotice("Experience changed. Start a new session to continue.");
    }
  }, [question, session, step]);
  useUnsaved((unsaved && editing !== undefined) || !!(question && answer));
  function update(changed: Claim[]) {
    const replacements = new Map(changed.map((c) => [c.id, c]));
    patch({
      claims: [
        ...data.claims.map((c) => replacements.get(c.id) ?? c),
        ...changed.filter((c) => !data.claims.some((old) => old.id === c.id)),
      ],
    });
  }
  function strengthen(entries: Claim[]) {
    const next = entries
      .flatMap((c) =>
        topics(c, data.claims, data.profile.preferences.target_roles ?? []).map(
          (topic, i) => ({ id: c.id, topic, i }),
        ),
      )
      .sort((a, b) => a.i - b.i)
      .slice(0, 3);
    setNotice(
      next.length
        ? ""
        : "No suggested questions. Reopen a question under Use & limits or add a detail.",
    );
    start(next);
    advance(0);
    setAnswer("");
  }
  useLayoutEffect(() => {
    markUnsaved(false);
    if (editing !== undefined) editor.current?.querySelector("input")?.focus();
  }, [editing]);
  const [onlyDrafts, filter] = useState(false);
  const [showCopies, toggleCopies] = useState(false);
  const reviewKey = (c: Claim) =>
    c.review_key && JSON.stringify([c.parent_id, c.kind, c.review_key]);
  const seen = new Set(
    data.claims
      .filter((c) => c.verified_by_user)
      .map(reviewKey)
      .filter(Boolean),
  );
  const copies = new Set<string>();
  for (const c of data.claims) {
    if (c.verified_by_user || !c.review_key) continue;
    const key = reviewKey(c);
    if (seen.has(key)) copies.add(c.id);
    seen.add(key);
  }
  const verified = data.claims.filter((c) => c.verified_by_user).length;
  const visible = data.claims.filter((c) => showCopies || !copies.has(c.id));
  const sections = [
    "Work experience",
    "Independent projects",
    "Technical skills",
    "Education",
    "Metrics",
    "Other experience",
  ];
  const headings = new Map(
    data.claims.filter((c) => c.kind === "heading").map((c) => [c.id, c]),
  );
  const sources = new Map(data.docs.map((d) => [d.source_doc_id, docName(d)]));
  const scopes = data.claims.filter(
    (c) =>
      c.verified_by_user &&
      (c.kind === "heading" ||
        (!c.parent_id && !c.experience?.anchor && c.kind !== "stack")) &&
      ["role", "project"].includes(c.category) &&
      (!c.parent_id || headings.get(c.parent_id)?.verified_by_user),
  );
  if (support !== undefined)
    return (
      <SupportingImport
        scopes={scopes}
        claims={data.claims}
        roles={data.profile.preferences.target_roles ?? []}
        initial={support}
        close={(message) => {
          setSupport(undefined);
          setNotice(message);
        }}
        run={run}
        update={update}
      />
    );
  type Group = { label: string; heading?: Claim; claims: Claim[] };
  const resume = sections.map(() => new Map<string, Map<string, Group>>());
  for (const c of visible) {
    if (onlyDrafts && c.verified_by_user) continue;
    const heading = c.kind === "heading" ? c : headings.get(c.parent_id ?? "");
    const parent = headings.get(heading?.parent_id ?? "");
    const role = parent?.category === "role" ? parent : undefined;
    const category = (role ?? heading ?? c).category;
    const section =
      resume[
        (
          { role: 0, project: 1, skill: 2, education: 3, metric: 4 } as Record<
            string,
            number
          >
        )[category] ?? 5
      ];
    const label =
      heading?.employer_or_context || c.review_group || c.employer_or_context;
    const key = heading?.id ?? "legacy:" + label;
    const root = role?.id ?? key;
    if (!section.has(root)) section.set(root, new Map());
    const groups = section.get(root)!;
    if (!groups.has(key)) groups.set(key, { label, heading, claims: [] });
    const items = groups.get(key)!.claims;
    if (c === heading) items.unshift(c);
    else items.push(c);
  }
  return (
    <div className="stack">
      <div className="spread">
        <div className="row">
          <label className="check">
            <input
              type="checkbox"
              checked={onlyDrafts}
              onChange={(e) => filter(e.target.checked)}
            />
            Needs review ({visible.length - verified})
          </label>
          {copies.size > 0 && (
            <label className="check">
              <input
                type="checkbox"
                checked={showCopies}
                onChange={(e) => toggleCopies(e.target.checked)}
              />
              Show duplicate details ({copies.size})
            </label>
          )}
        </div>
        <div className="row">
          <button
            className="secondary"
            disabled={adding || editing !== undefined}
            onClick={addMore}
          >
            <Plus size={15} /> Add more experience
          </button>
          <button
            className="secondary"
            disabled={adding || editing !== undefined}
            onClick={() => setAdding(true)}
          >
            <Plus size={15} />
            Add job or project
          </button>
          <button
            className="secondary"
            disabled={adding || editing !== undefined}
            onClick={() => {
              setRelated(undefined);
              edit(null);
            }}
          >
            <Plus size={15} />
            Add detail
          </button>
        </div>
      </div>
      <span role="status">{notice}</span>
      {scopes.length > 0 && !question && (
        <button
          className="secondary"
          disabled={adding || editing !== undefined}
          onClick={() => setSupport("")}
        >
          Import supporting documents
        </button>
      )}
      {scopes.length > 0 && !question && (
        <button
          className="secondary"
          disabled={adding || editing !== undefined}
          onClick={() => strengthen(scopes)}
        >
          Strengthen my profile
        </button>
      )}
      {question && scope && (
        <section className="stack guided">
          <h3 tabIndex={-1} ref={prompt}>
            Optional · Question {step + 1} of {session.length}
          </h3>
          {scope.kind === "heading" && (
            <ul>
              {data.claims
                .filter(
                  (c) =>
                    c.parent_id === scope.id &&
                    c.verified_by_user &&
                    c.kind !== "heading",
                )
                .slice(0, 3)
                .map((c) => (
                  <li key={c.id}>{c.claim_text}</li>
                ))}
            </ul>
          )}
          <EvidenceQuestion
            key={step}
            scope={scope}
            source={scope}
            topic={question.topic}
            answer={answer}
            setAnswer={setAnswer}
            run={run}
            update={update}
            done={() => {
              setNotice("Saved. Review decisions under Use & limits.");
              advance(step + 1);
            }}
          />
          <button
            className="secondary"
            onClick={() => {
              if (!answer || window.confirm("Discard your unsaved answer?")) {
                start([]);
                setAnswer("");
              }
            }}
          >
            Done for now
          </button>
        </section>
      )}
      {adding && (
        <ExperienceForm
          cancel={() => setAdding(false)}
          save={(entry) =>
            run("Saving experience", async () => {
              const result = await api<{
                document: DocumentInfo;
                claims: Claim[];
              }>("/claims/experience", entry);
              patch({
                claims: [...result.claims, ...data.claims],
                docs: [result.document, ...data.docs],
              });
              setAdding(false);
            })
          }
        />
      )}
      {editing !== undefined && (
        <form
          className="stack inset"
          ref={editor}
          onChange={() => markUnsaved(true)}
          key={editing?.id ?? "new"}
          onSubmit={(e) => {
            e.preventDefault();
            const f = Object.fromEntries(new FormData(e.currentTarget));
            const confirm =
              (e.nativeEvent as SubmitEvent).submitter?.getAttribute(
                "value",
              ) === "confirm";
            run("Saving detail", async () => {
              const result = await api<Claim>(
                "/claims" + (editing ? "/" + editing.id : ""),
                {
                  ...f,
                  ...(!editing && related && { parent_id: related.id }),
                  date_range: f.date_range || null,
                  verified_by_user: confirm,
                },
                editing ? "PATCH" : "POST",
              );
              patch({
                claims: editing
                  ? data.claims.map((c) => (c.id === result.id ? result : c))
                  : [result, ...data.claims],
              });
              edit(undefined);
            });
          }}
        >
          {!editing && related && (
            <label>
              Detail for {related.claim_text}
              <select name="kind">
                <option value="bullet">Accomplishment</option>
                {related.category === "project" && (
                  <option value="stack">Project stack</option>
                )}
              </select>
            </label>
          )}
          <label>
            Employer or context
            <input
              required
              name="employer_or_context"
              defaultValue={(editing ?? related)?.employer_or_context}
              readOnly={!editing && !!related}
            />
          </label>
          <div className="columns">
            <label>
              Category
              <select
                name="category"
                defaultValue={(editing ?? related)?.category}
              >
                {(!editing && related
                  ? [related.category]
                  : ["role", "project", "skill", "education", "metric"]
                ).map((k) => (
                  <option key={k}>{k}</option>
                ))}
              </select>
            </label>
            <label>
              Date range
              <input
                name="date_range"
                defaultValue={(editing ?? related)?.date_range ?? ""}
                readOnly={!editing && !!related}
              />
            </label>
          </div>
          <label>
            Experience or skill
            <textarea
              name="claim_text"
              required
              defaultValue={editing?.claim_text}
            />
          </label>
          <div className="end">
            <button
              type="button"
              className="ghost"
              onClick={() => edit(undefined)}
            >
              Cancel
            </button>
            <button>Save for review</button>
            {editing && <button value="confirm">Save &amp; confirm</button>}
          </div>
        </form>
      )}
      {!data.claims.length && (
        <p>
          Upload a resume, describe your experience or add a detail. Confirm
          what’s accurate to use it for matching and tailoring.
        </p>
      )}
      {resume.map(
        (section, index) =>
          section.size > 0 && (
            <section className="experience-section stack" key={sections[index]}>
              <h3>{sections[index]}</h3>
              {[...section].map(([root, groups]) => {
                const role = headings.get(root);
                return (
                  <div className="stack" key={root}>
                    {role && !groups.has(root) && (
                      <strong>
                        {role.employer_or_context} · {role.claim_text}
                      </strong>
                    )}
                    {[...groups]
                      .sort(
                        ([a], [b]) => Number(b === root) - Number(a === root),
                      )
                      .map(([key, group]) => renderGroup(root, key, group))}
                  </div>
                );
              })}
            </section>
          ),
      )}
      {active && deletion && (
        <DeleteClaimsDialog
          selection={deletion}
          cancel={() => setDeletion(null)}
          confirm={() => {
            setDeletion(null);
            applyGroup(deletion.items, true);
          }}
        />
      )}
      {verified > 0 && (
        <div className="end">
          <button onClick={next}>
            Go to jobs <ArrowRight size={16} />
          </button>
        </div>
      )}
    </div>
  );

  function renderGroup(
    root: string,
    key: string,
    { label, heading, claims }: Group,
  ) {
    return (
      <details
        open
        className={
          key === root ? "claim-group" : "claim-group experience-project"
        }
        key={key}
      >
        <summary>
          <span>
            {label}
            {heading && !claims.includes(heading) && ` · ${heading.claim_text}`}
          </span>
          <span>
            {claims.length} {claims.length === 1 ? "detail" : "details"}
          </span>
        </summary>
        <div className="stack">
          <div className="spread">
            <small>Actions apply to visible details only.</small>
            <div className="end">
              {heading && ["project", "role"].includes(heading.category) && (
                <button
                  className="secondary"
                  disabled={adding || editing !== undefined}
                  onClick={() => {
                    setRelated(heading);
                    edit(null);
                  }}
                >
                  Add {heading.category} detail
                </button>
              )}
              <button
                className="secondary"
                disabled={
                  editing !== undefined ||
                  !claims.some((c) => !c.verified_by_user)
                }
                onClick={() => applyGroup(claims, false)}
              >
                Confirm all ({claims.filter((c) => !c.verified_by_user).length})
              </button>
              <button
                className="secondary danger-text"
                disabled={editing !== undefined}
                onClick={() => setDeletion({ label, items: claims })}
              >
                <Trash2 size={15} /> Delete group ({claims.length})
              </button>
            </div>
          </div>
          {claims.map((c) => (
            <article className="inset stack" key={c.id}>
              <div className="spread">
                <strong>
                  {c.category}
                  {c.kind && ` · ${c.kind}`} · {c.date_range || "No dates"}
                </strong>
                <span className="tag">
                  {c.verified_by_user
                    ? "Confirmed"
                    : copies.has(c.id)
                      ? "Duplicate detail"
                      : "Needs review"}
                </span>
              </div>
              {label !== c.employer_or_context && (
                <small>Saved context · {c.employer_or_context}</small>
              )}
              {c.kind === "heading" ? (
                <h4>{c.claim_text}</h4>
              ) : (
                <div>{c.claim_text}</div>
              )}
              {scopes.includes(c) && (
                <button
                  className="secondary"
                  disabled={!!question || adding || editing !== undefined}
                  onClick={() => strengthen([c])}
                >
                  Strengthen this {c.category}
                </button>
              )}
              {scopes.includes(c) && (
                <button
                  className="secondary"
                  disabled={!!question || adding || editing !== undefined}
                  onClick={() => setSupport(c.id)}
                >
                  Attach documents
                </button>
              )}
              <Citations claim={c} run={run} update={update} />
              <Limits claim={c} run={run} update={update} />
              {(c.provenance ||
                c.as_of ||
                sources.has(c.source_doc_id ?? "")) && (
                <small>
                  {[
                    sources.get(c.source_doc_id ?? ""),
                    c.provenance?.replaceAll("_", " "),
                    c.as_of && `as of ${c.as_of}`,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </small>
              )}
              {c.kind === "heading" && !c.date_range && (
                <small>
                  When did this {c.category} start and end? Edit to add dates,
                  or leave them open if unknown.
                </small>
              )}
              {c.kind === "heading" &&
                c.category === "project" &&
                !data.claims.some(
                  (item) => item.parent_id === c.id && item.kind === "stack",
                ) && (
                  <small>
                    Which tools did you use on this project? Choose Add project
                    detail to record the stack.
                  </small>
                )}
              <div className="end">
                <button
                  aria-label={"Delete " + c.claim_text}
                  className="secondary danger-text icon-btn"
                  disabled={editing !== undefined}
                  onClick={() => setDeletion({ label, items: [c] })}
                >
                  <Trash2 size={16} />
                </button>
                <button
                  className="secondary"
                  disabled={adding || editing !== undefined}
                  onClick={() => edit(c)}
                >
                  Edit
                </button>
                <button
                  onClick={() =>
                    run("Updating confirmation", async () => {
                      const updated = await api<Claim>(
                        "/claims/" + c.id + "/verify",
                        { verified: !c.verified_by_user },
                      );
                      patch({
                        claims: data.claims.map((v) =>
                          v.id === c.id ? updated : v,
                        ),
                      });
                    })
                  }
                >
                  {c.verified_by_user ? "Mark for review" : "Confirm"}
                </button>
              </div>
            </article>
          ))}
        </div>
      </details>
    );
  }
}

export function ProfilePage(props: Props) {
  const { data, patch, run } = props;
  const panels = ["preferences", "import", "skills"];
  const [localStep, setStep] = useState(
    data.claims.length
      ? 2
      : data.docs.length || data.profile.version > 1
        ? 1
        : 0,
  );
  const count = data.claims.filter((c) => c.verified_by_user).length;
  const steps = ["Job Preferences", "Add Experience", "Experience & Skills"];
  const step =
    props.panel && panels.includes(props.panel)
      ? panels.indexOf(props.panel)
      : localStep;
  const go = (i: number) => {
    if (props.navigate) return props.navigate("/experience/" + panels[i]);
    setStep(i);
    window.scrollTo(0, 0);
  };
  const Icon = [SlidersHorizontal, FileText, BadgeCheck][step];
  return (
    <div className="stack">
      <div className="hero">
        <Trail />
        <div>
          <span className="eyebrow">YOUR PROFILE</span>
          <h2>
            {count
              ? count + " confirmed detail" + (count === 1 ? "" : "s")
              : "Build your profile"}
          </h2>
          <p>
            {count
              ? "Keep your experience up to date for better matches."
              : "Set your preferences, upload a resume or describe your work, then confirm your experience."}
          </p>
        </div>
      </div>
      <div className="steps">
        {steps.map((s, i) => (
          <button
            key={s}
            aria-current={step === i ? "step" : undefined}
            onClick={() => go(i)}
          >
            <span>
              {[data.profile.version > 1, data.docs.length, count][i] ? (
                <Check size={15} />
              ) : (
                i + 1
              )}
            </span>
            {s}
          </button>
        ))}
      </div>
      <section className="card stack" id="profile-panel">
        <div className="title">
          <Icon size={21} />
          <h2>{steps[step]}</h2>
        </div>
        <div hidden={step !== 0}>
          <Preferences
            docs={data.docs}
            cities={data.locations}
            key={data.profile.version}
            profile={data.profile}
            save={(payload) =>
              run("Saving preferences", async () => {
                patch({
                  profile: await api<Profile>("/profile", payload, "PUT"),
                });
                go(1);
              })
            }
          />
        </div>
        <div hidden={step !== 1}>
          <Intake
            data={data}
            patch={patch}
            run={run}
            done={() => {
              props.onExtracted?.();
              go(2);
            }}
          />
        </div>
        <div hidden={step !== 2}>
          <Claims
            {...props}
            addMore={() => go(1)}
            active={props.active !== false && step === 2}
          />
        </div>
      </section>
    </div>
  );
}
