import { useId, useState } from "react";

export type Rate = { input_per_1m: string; output_per_1m: string };
export type Model = {
  id: string;
  display_name?: string;
  rate: Rate | null;
  source: string | null;
  modes: string[];
};
export type Selection = { id: string; mode: string };

export function ModelField({
  slot,
  plan,
  go,
  options,
  selection,
  change,
  rate,
  source,
  edit,
}: {
  plan?: boolean;
  go?: boolean;
  slot: "fast" | "deep";
  options: Model[];
  selection: Selection;
  change: (selection: Selection) => void;
  rate: Rate;
  source: string | null;
  edit: (value: Rate) => void;
}) {
  const id = useId();
  const [open, show] = useState(false);
  const [filter, search] = useState("");
  const [active, highlight] = useState(-1);
  const title = slot === "fast" ? "Fast" : "Deep";
  const matches = options.filter((m) =>
    m.id.toLowerCase().includes(filter.toLowerCase()),
  );
  const expanded = open && matches.length > 0;
  const modes = options.find((m) => m.id === selection.id)?.modes ?? [];
  const stale = selection.mode !== "default" && !modes.includes(selection.mode);
  function choose(value: string) {
    if (value !== selection.id) change({ id: value, mode: "default" });
    show(false);
    highlight(-1);
    search("");
  }
  return (
    <div className="stack model-field">
      <label>
        Model
        {plan ? (
          <select
            name={slot}
            required
            aria-label={title + " model"}
            value={
              options.some((m) => m.id === selection.id) ? selection.id : ""
            }
            onChange={(e) => choose(e.target.value)}
          >
            <option value="">
              {go ? "Choose a Go model" : "Choose a ChatGPT model"}
            </option>
            {options.map((m) => (
              <option key={m.id} value={m.id}>
                {m.display_name || m.id}
              </option>
            ))}
          </select>
        ) : (
          <div
            className="searchbox"
            onBlur={(e) => {
              if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
                show(false);
                highlight(-1);
              }
            }}
          >
            <input
              role="combobox"
              name={slot}
              aria-label={title + " model"}
              autoComplete="off"
              aria-autocomplete="list"
              aria-controls={id}
              aria-expanded={expanded}
              aria-activedescendant={
                expanded && matches[active] ? id + "-" + active : undefined
              }
              value={selection.id}
              required
              maxLength={128}
              placeholder="Search or enter a model ID"
              onFocus={(e) => {
                e.target.select();
                show(true);
                search("");
              }}
              onClick={() => show(true)}
              onChange={(e) => {
                const value = e.target.value.trim();
                change({ id: value, mode: "default" });
                search(value);
                show(true);
                highlight(-1);
              }}
              onKeyDown={(e) => {
                if (e.key === "Escape") {
                  show(false);
                  highlight(-1);
                }
                if (e.key === "Enter" && expanded) {
                  e.preventDefault();
                  if (matches[active]) choose(matches[active].id);
                  else if (matches.length === 1) choose(matches[0].id);
                  else show(false);
                }
                if (
                  (e.key === "ArrowDown" || e.key === "ArrowUp") &&
                  matches.length
                ) {
                  e.preventDefault();
                  show(true);
                  const i =
                    e.key === "ArrowDown"
                      ? (active + 1) % matches.length
                      : active <= 0
                        ? matches.length - 1
                        : active - 1;
                  highlight(i);
                  requestAnimationFrame(() =>
                    document
                      .getElementById(id + "-" + i)
                      ?.scrollIntoView?.({ block: "nearest" }),
                  );
                }
              }}
            />
            <ul
              role="listbox"
              aria-label={title + " models"}
              id={id}
              hidden={!expanded}
            >
              {expanded &&
                matches.map((m, i) => (
                  <li
                    id={id + "-" + i}
                    key={m.id}
                    role="option"
                    tabIndex={-1}
                    aria-selected={i === active}
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => choose(m.id)}
                  >
                    {m.id}
                    <small>
                      {m.rate
                        ? "$" +
                          m.rate.input_per_1m +
                          " in / $" +
                          m.rate.output_per_1m +
                          " out per 1M"
                        : "Price required"}
                    </small>
                  </li>
                ))}
            </ul>
          </div>
        )}
      </label>
      {!plan &&
        selection.id &&
        options.length > 0 &&
        !options.some((m) => m.id === selection.id) &&
        !open && (
          <small>Manual ID. This model was not in the current list.</small>
        )}
      <label>
        Thinking
        <select
          aria-label={title + " thinking"}
          name={slot + "Mode"}
          value={selection.mode}
          onChange={(e) => change({ ...selection, mode: e.target.value })}
        >
          <option value="default">Provider default</option>
          {stale && (
            <option disabled value={selection.mode}>
              {selection.mode} (unverified)
            </option>
          )}
          {modes.map((mode) => (
            <option key={mode} value={mode}>
              {mode === "none" ? "Off (none)" : mode}
            </option>
          ))}
        </select>
      </label>
      {stale && (
        <small>Refresh models or choose provider default before testing.</small>
      )}
      {plan ? (
        <small>
          {go ? "OpenCode Go" : "ChatGPT plan"} · Counts toward shared request
          and token limits.
        </small>
      ) : (
        <>
          {" "}
          <small aria-live="polite">
            {!selection.id
              ? "Select a model to load its base rates."
              : source
                ? source + " · USD per million tokens"
                : "Prices unavailable. Enter both rates in USD per million tokens."}
          </small>
          <div className="columns">
            {(["In", "Out"] as const).map((d) => {
              const field = d === "In" ? "input_per_1m" : "output_per_1m";
              return (
                <label key={d}>
                  {d === "In" ? "Input" : "Output"} USD
                  <input
                    type="number"
                    min="0"
                    step="any"
                    required
                    name={slot + d}
                    aria-label={slot + " " + d + " USD per million tokens"}
                    value={rate[field]}
                    onChange={(e) => edit({ ...rate, [field]: e.target.value })}
                  />
                </label>
              );
            })}
          </div>
        </>
      )}
    </div>
  );
}
