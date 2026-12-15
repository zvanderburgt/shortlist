import { useId, useRef, useState } from "react";
import { Plus, Search, X } from "lucide-react";

const families = [
  [
    "Full-Stack Developer",
    "Backend Developer",
    "Frontend Developer",
    "Software Engineer",
    "API Developer",
  ],
  [
    "Backend Developer",
    "Platform Engineer",
    "Integration Engineer",
    "Cloud Engineer",
    "DevOps Engineer",
    "Site Reliability Engineer",
  ],
  [
    "Data Analyst",
    "Business Analyst",
    "Data Engineer",
    "Analytics Engineer",
    "Data Scientist",
  ],
  [
    "AI Application Developer",
    "Machine Learning Engineer",
    "Data Scientist",
    "Backend Developer",
  ],
  [
    "Frontend Developer",
    "UX Designer",
    "Product Designer",
    "UI Developer",
    "Mobile Developer",
  ],
  ["Product Manager", "Project Manager", "Business Analyst", "Product Owner"],
  ["QA Engineer", "Test Automation Engineer", "Software Engineer"],
];
export const roles = [...new Set(families.flat())];
const fold = (s: string) =>
  s
    .toLowerCase()
    .normalize("NFD")
    .replace(/\p{M}/gu, "")
    .replace(/[^\p{L}\p{N}+#]/gu, "");
export function suggestions(targets: string[], chosen: string[]) {
  const exclude = new Set([...targets, ...chosen].map(fold));
  const matches = families.filter((group) =>
    targets.some((t) =>
      group.some((r) => {
        const stem = fold(r).replace(/developer$|engineer$/, "");
        return fold(t).includes(stem);
      }),
    ),
  );
  return [...new Set(matches.flat())]
    .filter((r) => !exclude.has(fold(r)))
    .slice(0, 6);
}

export function Choices({
  label,
  values,
  options,
  change,
  placeholder,
}: {
  label: string;
  values: string[];
  options: string[];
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
  const matches = options
    .filter((v) => !selected.has(fold(v)) && fold(v).includes(fold(q)))
    .slice(0, 7);
  const custom =
    q && !selected.has(fold(q)) && !matches.some((v) => fold(v) === fold(q));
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
      <div className="searchbox">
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
          onBlur={() => {
            show(false);
            setActive(-1);
          }}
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
              else if (q) add(matches.find((v) => fold(v) === fold(q)) || q);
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
