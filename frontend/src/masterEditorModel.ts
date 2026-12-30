import type { EvidenceUse } from "./api";

export type Entry = {
  id: string;
  claim_id: string | null;
  parent_id: string | null;
  category: string;
  kind: string | null;
  text: string;
  context: string;
  dates: string | null;
  status: "approved" | "private" | "excluded" | "pending" | "conflict";
  use: EvidenceUse;
  source: string;
  quote: string | null;
  previous: string | null;
  original?: string;
  derived?: boolean;
  removed?: boolean;
  ai: boolean;
  reason: string | null;
  can_clarify?: boolean;
  agent_report: boolean;
  action: "add" | "replace" | "remove" | "move";
  facts: string[];
  history: string[];
};
export type Workspace = {
  revision: string;
  blocks: Entry[];
  approved: number;
  pending: number;
  markdown: string;
  skipped?: Record<string, string>;
  merged?: Record<string, string>;
};
export type Decision = {
  id: string;
  action: "approve" | "reject" | "edit" | "dispute";
  use: EvidenceUse;
  attest?: boolean;
  edit_fact?: boolean;
  text?: string;
  context?: string;
  dates?: string | null;
};

export const permission = {
  resume: "Résumés, AI tailoring and matching",
  private: "Private record only",
  local: "Local matching only",
  matching: "Local and AI matching only",
};
export const needsReview = (entry: Entry) =>
  entry.status === "pending" || entry.status === "conflict";
export const canAsk = (entry: Entry) =>
  entry.status === "approved" &&
  !!entry.claim_id &&
  entry.use === "resume" &&
  entry.kind !== "heading" &&
  entry.kind !== "stack" &&
  entry.category !== "education";
export const narrative = (entry: Entry) =>
  entry.original !== undefined ||
  entry.previous !== null ||
  !!entry.derived ||
  entry.source === "Deep" ||
  (entry.status === "approved" && !entry.claim_id);
export const blockedUse = (entry: Entry) =>
  narrative(entry) && entry.use !== "resume";
export const canGroup = (entry: Entry) =>
  entry.status === "pending" &&
  !entry.agent_report &&
  !blockedUse(entry) &&
  entry.action !== "remove";

export function approvals(entries: Entry[]): Decision[] {
  return entries.map(({ id, use }) => ({ id, action: "approve", use }));
}

export function readyForApproval(
  byId: Map<string, Entry>,
  overrides: Record<string, EvidenceUse>,
  skipped: Record<string, string> = {},
) {
  const targets = new Set<string>();
  const alternatives = new Set<string>();
  for (const entry of byId.values()) {
    if (!needsReview(entry)) continue;
    const target = entry.claim_id ?? entry.id;
    if (targets.has(target)) alternatives.add(target);
    targets.add(target);
  }

  // The outline visits parents first. A skipped heading also blocks its subtree.
  const ready = new Set<string>();
  return [...byId.values()].filter((entry) => {
    const { id, parent_id, use } = entry;
    if (
      !canGroup(entry) ||
      skipped[id] ||
      alternatives.has(entry.claim_id ?? id) ||
      (overrides[id] && overrides[id] !== use)
    )
      return false;
    if (parent_id) {
      const parent = byId.get(parent_id);
      if (
        !parent ||
        (needsReview(parent) && !ready.has(parent_id)) ||
        (use === "resume" &&
          (parent.use !== "resume" || parent.status === "excluded"))
      )
        return false;
    }
    ready.add(id);
    return true;
  });
}

export const unchanged = (entry: Entry) =>
  canGroup(entry) &&
  !entry.ai &&
  entry.action === "add" &&
  entry.source === "resume" &&
  !entry.previous &&
  entry.text === entry.quote?.trim().replace(/^[-*•]\s+/, "");

export const describe = (entry: Entry) =>
  [entry.text, entry.context, entry.dates].filter(Boolean).join(" · ");

function sectionName(entry: Entry) {
  if (entry.kind === "summary") return "Career overview";
  switch (entry.category) {
    case "role":
      return "Experience";
    case "project":
      return "Projects";
    case "education":
      return "Education";
    case "skill":
      return "Skills";
    default:
      return "Other details";
  }
}

function latest(entry: Entry) {
  if (/\b(present|current|now|ongoing)\b/i.test(entry.dates ?? ""))
    return Infinity;
  return Number(entry.dates?.match(/\b(?:19|20)\d{2}\b/g)?.at(-1) ?? 0);
}

export type Section = {
  id: string;
  name: string;
  label: string;
  entries: Entry[];
};

// A section owns one decision group. Nested projects stay with their role so
// the user can select both headings and the details in one transaction.
export function outline(blocks: Entry[]) {
  const byId = new Map(blocks.map((entry) => [entry.id, entry]));
  const groups = new Map<string, Section>();
  const children = new Map<string, Entry[]>();
  for (const entry of blocks) {
    if (!entry.parent_id) continue;
    const siblings = children.get(entry.parent_id) ?? [];
    siblings.push(entry);
    children.set(entry.parent_id, siblings);
  }
  const seen = new Set<string>();
  function append(entry: Entry, group: Section) {
    if (seen.has(entry.id)) return;
    seen.add(entry.id);
    group.entries.push(entry);
    for (const child of children.get(entry.id) ?? []) append(child, group);
  }
  function addRoot(entry: Entry) {
    const name = sectionName(entry);
    const heading = entry.kind === "heading";
    const id = heading ? entry.id : name;
    const group = groups.get(id) ?? {
      id,
      name,
      label: heading ? describe(entry) : name,
      entries: [],
    };
    groups.set(id, group);
    append(entry, group);
  }
  for (const entry of blocks)
    if (!entry.parent_id || !byId.has(entry.parent_id)) addRoot(entry);
  // Keep broken links visible, including a legacy cycle with no root.
  for (const entry of blocks) if (!seen.has(entry.id)) addRoot(entry);
  const order = [
    "Career overview",
    "Experience",
    "Projects",
    "Skills",
    "Education",
    "Other details",
  ];
  return [...groups.values()].sort(
    (a, b) =>
      order.indexOf(a.name) - order.indexOf(b.name) ||
      latest(b.entries[0]) - latest(a.entries[0]),
  );
}

export function missingParent(entries: Entry[], byId: Map<string, Entry>) {
  const selected = new Set(entries.map((entry) => entry.id));
  for (const entry of entries) {
    if (!entry.parent_id || selected.has(entry.parent_id)) continue;
    const parent = byId.get(entry.parent_id);
    if (!parent)
      return "The linked section is missing. Check the source and add it again.";
    if (needsReview(parent))
      return "Approve or select the parent section first · " + describe(parent);
  }
  return "";
}

// Align words and punctuation independently so a changed unit or number
// doesn't mark the whole sentence as new. Render the tokens as plain text.
export function differences(before: string, after: string) {
  const tokens = (text: string) =>
    text.match(/[\p{L}\p{M}\p{N}]+|\s+|[^\s]/gu) ?? [];
  const a = tokens(before),
    b = tokens(after);
  const common = Array.from(
    { length: a.length + 1 },
    () => new Uint16Array(b.length + 1),
  );
  for (let i = a.length - 1; i >= 0; i--)
    for (let j = b.length - 1; j >= 0; j--)
      common[i][j] =
        a[i] === b[j]
          ? 1 + common[i + 1][j + 1]
          : Math.max(common[i + 1][j], common[i][j + 1]);
  const original: { text: string; changed: boolean }[] = [];
  const proposed: typeof original = [];
  function push(list: typeof original, text: string, changed: boolean) {
    const last = list.at(-1);
    if (last?.changed === changed) last.text += text;
    else list.push({ text, changed });
  }
  let i = 0,
    j = 0;
  while (i < a.length || j < b.length) {
    if (a[i] === b[j]) {
      push(original, a[i++], false);
      push(proposed, b[j++], false);
    } else if (
      j === b.length ||
      (i < a.length && common[i + 1][j] >= common[i][j + 1])
    ) {
      push(original, a[i++], true);
    } else push(proposed, b[j++], true);
  }
  return { original, proposed };
}
