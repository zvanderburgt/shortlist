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
  early_start_confirmed?: boolean;
  agent_report: boolean;
  action: "add" | "replace" | "remove" | "move";
  facts: string[];
  blocking_facts?: { id: string | null; reason: string }[];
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
  confirm_early_start?: boolean;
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
// Preview the server's chronology check while the owner edits the date field.
// Compare months only when both dates include one.
function period(text: string) {
  const months = "jan feb mar apr may jun jul aug sep oct nov dec".split(" ");
  const dates = Array.from(
    text.toLowerCase().matchAll(/([a-z]*)\s*((?:19|20)\d\d)(?:-(\d\d)\b)?/g),
    ([, month, year, number]) => ({
      year: Number(year),
      month: number ? Number(number) : months.indexOf(month.slice(0, 3)) + 1,
    }),
  );
  return {
    start: dates[0],
    end: dates.at(-1),
    hasEndDate: dates.length > 1,
    open: /\b(present|current|now|ongoing)\b/i.test(text),
  };
}

export function projectDateIssue(entry: Entry, role?: Entry) {
  if (
    entry.kind !== "heading" ||
    entry.category !== "project" ||
    role?.category !== "role" ||
    !entry.dates ||
    !role.dates
  )
    return;
  const p = period(entry.dates);
  const r = period(role.dates);
  if (!p.end || !r.end) return;
  function earlier(a: typeof p.start, b: typeof p.start) {
    return (
      a.year < b.year ||
      (a.year === b.year && a.month > 0 && b.month > 0 && a.month < b.month)
    );
  }
  if (
    earlier(p.end, p.start) ||
    earlier(r.end, r.start) ||
    (p.hasEndDate && earlier(p.end, r.start)) ||
    (!r.open && (p.open || earlier(r.end, p.end)))
  )
    return "invalid";
  if (earlier(p.start, r.start) && !entry.early_start_confirmed)
    return "early_start";
}

const canApproveDirectly = (entry: Entry, byId: Map<string, Entry>) =>
  entry.status === "pending" &&
  !entry.agent_report &&
  !blockedUse(entry) &&
  !projectDateIssue(entry, byId.get(entry.parent_id ?? ""));

export const canGroup = (entry: Entry, byId: Map<string, Entry>) =>
  canApproveDirectly(entry, byId) && entry.action !== "remove";

// A batch can approve a parent and its children together. Individual review
// must wait for the saved parent and any cited facts to clear first.
export function reviewQueue(
  pending: Entry[],
  byId: Map<string, Entry>,
  overrides: Record<string, EvidenceUse>,
  skipped: Record<string, string> = {},
) {
  const independent = pending.filter((entry) => {
    if (entry.blocking_facts?.length || blockedUse(entry)) return false;
    if (!entry.parent_id) return true;
    const parent = byId.get(entry.parent_id);
    if (!parent || needsReview(parent)) return false;
    return (
      (overrides[entry.id] ?? entry.use) !== "resume" ||
      (parent.use === "resume" && parent.status !== "excluded")
    );
  });
  const direct = independent.filter(
    (entry) => !skipped[entry.id] && canApproveDirectly(entry, byId),
  );
  return direct.length ? direct : independent;
}

// Both navigation paths choose from the current queue, even if saving
// changed the order or unlocked a suggestion that wasn't eligible before.
export function nextReview(
  blocks: Entry[],
  queue: Entry[],
  after: string,
  origin?: Entry,
) {
  const available = new Set(queue.map((entry) => entry.id));
  if (origin) {
    if (available.has(origin.id)) return { id: origin.id };
    const linked = origin.blocking_facts?.find(
      ({ id }) => id && available.has(id),
    );
    if (linked?.id) return { id: linked.id, from: origin.id };
  }
  const start = blocks.findIndex((entry) => entry.id === after) + 1;
  const next =
    blocks.slice(start).find((entry) => available.has(entry.id)) ?? queue[0];
  return next && { id: next.id };
}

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
  const candidates = [...byId.values()].filter((entry) => {
    const { id, parent_id, use } = entry;
    if (
      !canGroup(entry, byId) ||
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
  // Overviews appear before their sources, but the server approves facts first.
  return candidates.filter(
    (entry) =>
      !entry.blocking_facts?.some(
        ({ id }) => !id || !ready.has(id) || byId.get(id)?.use !== "resume",
      ),
  );
}

export const unchanged = (entry: Entry, byId: Map<string, Entry>) =>
  canGroup(entry, byId) &&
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
