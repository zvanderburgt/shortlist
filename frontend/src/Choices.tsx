import { useId, useRef, useState } from "react";
import { Plus, Search, X } from "lucide-react";

import { fold } from "./roles";

const MAX_CHOICES = 20;

const wordsOf = (s: string) =>
  s
    .toLowerCase()
    .split(/[\s/,-]+/)
    .map(fold)
    .filter(Boolean);

export function Choices({
  label,
  values,
  options,
  aliases,
  change,
  placeholder,
}: {
  label: string;
  values: string[];
  options: string[];
  aliases?: ReadonlyMap<string, readonly string[]>;
  change: (items: string[]) => void;
  placeholder: string;
}) {
  const id = useId(),
    ref = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState(""),
    [active, setActive] = useState(-1),
    [open, show] = useState(false);
  const selected = new Set(values.map(fold));
  const q = query.trim();
  const queryKey = fold(q);
  const tokens = wordsOf(q);
  const aliasTargets = new Set(aliases?.get(queryKey) ?? []);

  function matchRank(option: string): number {
    if (!queryKey) return 0;
    const key = fold(option);
    if (key === queryKey) return 0;
    if (aliasTargets.has(key)) return 1;
    if (key.startsWith(queryKey)) return 2;
    const words = wordsOf(option);
    if (
      tokens.length > 0 &&
      tokens.every((t) => words.some((w) => w.startsWith(t)))
    )
      return 3;
    if (key.includes(queryKey)) return 4;
    if (
      tokens.length > 1 &&
      tokens.every((t) => words.some((w) => w.includes(t)) || key.includes(t))
    )
      return 5;
    return -1;
  }

  const ranked = options
    .filter((v) => !selected.has(fold(v)))
    .map((v) => ({ value: v, rank: matchRank(v) }))
    .filter((item) => item.rank >= 0);
  if (queryKey) ranked.sort((a, b) => a.rank - b.rank);
  const matches = ranked.slice(0, MAX_CHOICES).map((item) => item.value);
  const exactOption = queryKey
    ? options.find((v) => fold(v) === queryKey)
    : undefined;
  const custom = Boolean(q && !selected.has(queryKey) && !exactOption);
  const choices = custom ? [...matches, q] : matches;
  const expanded = open && !!choices.length;
  function add(value: string) {
    if (value && !selected.has(fold(value))) change([...values, value]);
    setQuery("");
    setActive(-1);
    ref.current?.focus();
    show(false);
  }
  return (
    <div className="picker">
      <label htmlFor={id}>{label}</label>
      <div
        className="searchbox"
        onBlur={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
            show(false);
            setActive(-1);
          }
        }}
      >
        <Search size={16} />
        <input
          id={id}
          ref={ref}
          type="text"
          role="combobox"
          autoComplete="off"
          aria-autocomplete="list"
          aria-expanded={expanded}
          aria-controls={id + "-list"}
          aria-activedescendant={
            expanded && choices[active] ? id + "-" + active : undefined
          }
          value={query}
          placeholder={placeholder}
          onFocus={() => show(true)}
          onClick={() => show(true)}
          onChange={(e) => {
            setQuery(e.target.value);
            show(true);
            setActive(-1);
          }}
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing) return;
            if (e.key === "Escape") {
              show(false);
              setActive(-1);
              return;
            }
            if (e.key === "Enter") {
              e.preventDefault();
              if (expanded && choices[active]) add(choices[active]);
              else if (q) add(exactOption || q);
            }
            if (
              (e.key === "ArrowDown" || e.key === "ArrowUp") &&
              choices.length
            ) {
              e.preventDefault();
              show(true);
              const index =
                e.key === "ArrowDown"
                  ? (active + 1) % choices.length
                  : active <= 0
                    ? choices.length - 1
                    : active - 1;
              setActive(index);
              requestAnimationFrame(() =>
                document
                  .getElementById(id + "-" + index)
                  ?.scrollIntoView?.({ block: "nearest" }),
              );
            }
          }}
        />
        <button
          type="button"
          className="ghost"
          aria-label={"Add to " + label}
          disabled={!q || selected.has(fold(q))}
          onClick={() => add(q)}
        >
          <Plus size={17} />
        </button>
        <ul
          id={id + "-list"}
          hidden={!expanded}
          role="listbox"
          aria-label={label}
        >
          {choices.map((v, i) => (
            <li
              id={id + "-" + i}
              key={v}
              role="option"
              tabIndex={-1}
              aria-selected={i === active}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => add(v)}
            >
              {custom && i === choices.length - 1 ? "Add “" + v + "”" : v}
            </li>
          ))}
        </ul>
      </div>
      <div className="chips" aria-live="polite">
        {values.map((v, i) => (
          <button
            type="button"
            key={v + i}
            aria-label={"Remove " + v}
            onClick={() => change(values.filter((_, index) => index !== i))}
          >
            {v}
            <X size={13} />
          </button>
        ))}
      </div>
    </div>
  );
}
