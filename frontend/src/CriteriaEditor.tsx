import { useState } from "react";
import { Plus, Trash2 } from "lucide-react";
import { api, Criteria, CriteriaPreset, readable } from "./api";
import { Choices } from "./Choices";

type Library = { software: Criteria; personal: CriteriaPreset[] };
type Result = {
  decision: string;
  reason: string;
  reasons: string[];
  region_note: string | null;
  requirements: string[];
  stack_score: number | null;
  core: string[];
  adjacent: string[];
  gaps: string[];
};
const groups = [
  ["core", "Core skills"],
  ["adjacent", "Adjacent skills"],
  ["gaps", "Skills to track for gaps"],
  ["requirements", "Mandatory requirements I cannot meet"],
] as const;
const titles = [
  ["title_include", "Include titles matching any of these"],
  ["title_exclude", "Exclude titles matching any of these"],
  ["level_reject", "Exclude these levels"],
  ["level_bands", "Allow these level ranges"],
] as const;
const blank: Criteria = {
  version: 1,
  title_include: [],
  title_exclude: [],
  level_reject: [],
  level_bands: [],
  requirements: [],
  core: [],
  adjacent: [],
  gaps: [],
  allow_cities: [],
  match_min_core_hits: 2,
  match_min_score: 55,
};

export function CriteriaEditor({
  value,
  change,
  cities,
}: {
  value: Criteria | null;
  change: (next: Criteria | null) => void;
  cities: string[];
}) {
  const [library, setLibrary] = useState<Library>();
  const [selected, select] = useState("software");
  const [editing, edit] = useState<CriteriaPreset>();
  const [name, setName] = useState("");
  const [draft, setDraft] = useState(value);
  const [pending, wait] = useState(false);
  const [error, fail] = useState("");
  const [message, notify] = useState("");
  const [deleting, confirm] = useState(false);
  const [sample, setSample] = useState({
    title: "",
    company: "",
    description: "",
    location: "",
  });
  const [result, show] = useState<Result>();
  const path = "/profile/presets";

  async function perform(action: () => Promise<void>) {
    wait(true);
    fail("");
    notify("");
    try {
      await action();
    } catch (e) {
      fail(e instanceof Error ? e.message : "Please retry.");
    } finally {
      wait(false);
    }
  }
  function reload() {
    void perform(async () => {
      setLibrary(await api<Library>(path));
      select("software");
      edit(undefined);
      confirm(false);
    });
  }
  function load() {
    const preset = library?.personal.find((p) => p.id === selected);
    const next =
      preset?.criteria ?? (selected === "software" ? library?.software : blank);
    if (!next) return;
    setDraft(next);
    change(next);
    setName(preset?.name ?? "");
    edit(preset);
    confirm(false);
    show(undefined);
    fail("");
    notify("Loaded an editable copy. Save your profile to use these rules.");
  }
  function update(patch: Partial<Criteria>) {
    if (!draft) return;
    const next = { ...draft, ...patch };
    setDraft(next);
    if (value) change(next);
    show(undefined);
    notify("");
    fail("");
    confirm(false);
  }
  function save(existing?: CriteriaPreset) {
    if (!library || !draft) return;
    void perform(async () => {
      const saved = await api<CriteriaPreset>(
        existing ? path + "/" + existing.id : path,
        { name, criteria: draft, revision: existing?.revision },
        existing ? "PUT" : "POST",
      );
      setLibrary({
        ...library,
        personal: [...library.personal.filter((p) => p.id !== saved.id), saved],
      });
      edit(saved);
      select(saved.id);
      setName(saved.name);
      confirm(false);
      notify("Preset saved. Save your profile separately to apply changes.");
    });
  }
  function remove() {
    if (!editing || !library) return;
    void perform(async () => {
      await api(
        path + "/" + editing.id + "?revision=" + editing.revision,
        undefined,
        "DELETE",
      );
      setLibrary({
        ...library,
        personal: library.personal.filter((p) => p.id !== editing.id),
      });
      select("software");
      edit(undefined);
      confirm(false);
      setName("");
      notify("Preset deleted. Your current rules are unchanged.");
    });
  }
  return (
    <details
      className="inset"
      onToggle={(e) => {
        if (e.currentTarget.open && !library && !pending) reload();
      }}
    >
      <summary>Discovery criteria · {value ? "Enabled" : "Off"}</summary>
      <div className="stack">
        <p>
          Save your profile to apply these rules on the next discovery run and
          see warnings before manual scoring. Presets only contain the rules
          below.
        </p>
        <fieldset
          className="stack"
          disabled={pending}
          onKeyDown={(event) => {
            if (
              event.key === "Enter" &&
              event.target instanceof HTMLInputElement
            )
              event.preventDefault();
          }}
        >
          {library && (
            <div className="stack">
              <label>
                Criteria preset
                <select
                  value={selected}
                  onChange={(e) => select(e.target.value)}
                >
                  <option value="software">Software development</option>
                  <option value="custom">Start from scratch</option>
                  {library.personal.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name} · Personal
                    </option>
                  ))}
                </select>
              </label>
              <div className="row">
                <button type="button" className="secondary" onClick={load}>
                  Load preset
                </button>
                <small>Loading replaces unsaved rule edits.</small>
              </div>
            </div>
          )}
          {error && (
            <button type="button" className="secondary" onClick={reload}>
              Reload presets
            </button>
          )}
          {draft && (
            <>
              <label className="check">
                <input
                  type="checkbox"
                  checked={!!value}
                  onChange={(e) => change(e.target.checked ? draft : null)}
                />
                Use these criteria when I save my profile
              </label>
              <p>
                Patterns are case-insensitive regular expressions. Use plain
                words or wrap a whole word in <code>\b</code> on each side.
                Lookaround and backreferences are unsupported.
              </p>
              <details>
                <summary>Titles and seniority</summary>
                <p>
                  Enter one pattern per line. An empty include list allows any
                  title.
                </p>
                <div className="columns">
                  {titles.map(([key, label]) => (
                    <label key={key}>
                      {label}
                      <textarea
                        rows={4}
                        spellCheck={false}
                        value={draft[key].join("\n")}
                        onChange={(e) =>
                          update({ [key]: e.target.value.split("\n") })
                        }
                        onBlur={() =>
                          update({
                            [key]: draft[key]
                              .map((s) => s.trim())
                              .filter(Boolean),
                          })
                        }
                      />
                    </label>
                  ))}
                </div>
              </details>
              {groups.map(([key, label]) => (
                <details key={key}>
                  <summary>
                    {label} ({draft[key].length})
                  </summary>
                  <div className="stack">
                    {draft[key].map((rule, i) => (
                      <div className="criteria-rule" key={i}>
                        {(["name", "pattern"] as const).map((field) => (
                          <label key={field}>
                            {field === "name" ? "Name" : "Pattern"} {i + 1}
                            <input
                              value={rule[field]}
                              spellCheck={false}
                              maxLength={field === "name" ? 80 : 320}
                              onChange={(e) =>
                                update({
                                  [key]: draft[key].map((r, j) =>
                                    i === j
                                      ? { ...r, [field]: e.target.value }
                                      : r,
                                  ),
                                })
                              }
                            />
                          </label>
                        ))}
                        <button
                          type="button"
                          className="ghost"
                          aria-label={"Remove " + label + " " + (i + 1)}
                          onClick={() =>
                            update({
                              [key]: draft[key].filter((_, j) => j !== i),
                            })
                          }
                        >
                          <Trash2 size={16} />
                        </button>
                      </div>
                    ))}
                    <button
                      type="button"
                      className="secondary"
                      onClick={() =>
                        update({
                          [key]: [...draft[key], { name: "", pattern: "" }],
                        })
                      }
                    >
                      <Plus size={16} /> Add rule
                    </button>
                  </div>
                </details>
              ))}
              <Choices
                label="Allowed commute cities"
                options={cities}
                values={draft.allow_cities}
                change={(allow_cities) => update({ allow_cities })}
                placeholder="Add a city or leave empty"
              />
              <small>
                Adding cities restricts named in-person locations. Remote
                eligibility is checked separately.
              </small>
              <div className="columns">
                <label>
                  Minimum core hits for Match
                  <input
                    type="number"
                    value={draft.match_min_core_hits || ""}
                    onChange={(e) =>
                      update({ match_min_core_hits: Number(e.target.value) })
                    }
                  />
                </label>
                <label>
                  Minimum stack score for Match
                  <input
                    type="number"
                    value={draft.match_min_score}
                    onChange={(e) =>
                      update({ match_min_score: Number(e.target.value) })
                    }
                  />
                </label>
              </div>
              <small>
                At least two distinct core skills are required. One hit always
                goes to Watch after eligibility checks.
              </small>
              <details onChange={() => show(undefined)}>
                <summary>Try a posting</summary>
                <p>
                  Uses these rules, your last saved preferences and verified
                  claims. No job is saved or sent to a model.
                </p>
                <div className="stack">
                  <div className="columns">
                    {(["title", "company", "location"] as const).map(
                      (field) => (
                        <label key={field}>
                          Sample {field}
                          <input
                            value={sample[field]}
                            onChange={(e) =>
                              setSample({ ...sample, [field]: e.target.value })
                            }
                          />
                        </label>
                      ),
                    )}
                  </div>
                  <label>
                    Sample description
                    <textarea
                      rows={4}
                      value={sample.description}
                      onChange={(e) =>
                        setSample({ ...sample, description: e.target.value })
                      }
                    />
                  </label>
                  <button
                    type="button"
                    className="secondary"
                    onClick={() =>
                      void perform(async () => {
                        show(
                          await api<Result>("/profile/criteria/preview", {
                            criteria: draft,
                            posting: {
                              ...sample,
                              location: sample.location.trim() || null,
                            },
                          }),
                        );
                      })
                    }
                  >
                    Preview decision
                  </button>
                  {result && (
                    <div role="status" className="info">
                      <strong>
                        {result.decision.toUpperCase()} ·{" "}
                        {readable(result.reason)}
                      </strong>
                      {result.reasons.slice(1).map((reason) => (
                        <p key={reason}>{readable(reason)}</p>
                      ))}
                      {result.requirements.map((reason) => (
                        <p key={reason}>{reason}</p>
                      ))}
                      {result.region_note && (
                        <p>{readable(result.region_note)}</p>
                      )}
                      {result.stack_score != null && (
                        <>
                          <p>Stack score {result.stack_score}/100</p>
                          <p>Core · {result.core.join(", ") || "None"}</p>
                          <p>
                            Adjacent · {result.adjacent.join(", ") || "None"}
                          </p>
                          <p>Gaps · {result.gaps.join(", ") || "None"}</p>
                        </>
                      )}
                    </div>
                  )}
                </div>
              </details>
              <label>
                Preset name
                <input
                  maxLength={80}
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                />
              </label>
              <div className="end">
                <button
                  type="button"
                  className="secondary"
                  disabled={!library || !name.trim()}
                  onClick={() => save()}
                >
                  Save as new preset
                </button>
                {editing && (
                  <>
                    <button
                      type="button"
                      className="secondary"
                      onClick={() => save(editing)}
                    >
                      Update {editing.name}
                    </button>
                    <button
                      type="button"
                      className={deleting ? "ghost" : "secondary danger-text"}
                      onClick={() => confirm(!deleting)}
                    >
                      {deleting ? "Cancel deletion" : "Delete preset"}
                    </button>
                    {deleting && (
                      <>
                        <p>
                          Deleting this preset can’t be undone. Your current
                          rules won’t change.
                        </p>
                        <button
                          type="button"
                          className="secondary danger-text"
                          onClick={remove}
                        >
                          Confirm deletion of {editing.name}
                        </button>
                      </>
                    )}
                  </>
                )}
              </div>
            </>
          )}
        </fieldset>
        {pending && <small role="status">Working…</small>}
        {message && <p role="status">{message}</p>}
        {error && (
          <p role="alert" className="warning">
            {error}
          </p>
        )}
      </div>
    </details>
  );
}
