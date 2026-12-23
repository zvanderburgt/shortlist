import type { Claim, EvidenceUse, SupportMapping, SupportPreview } from "./api";

type Hint = SupportMapping & {
  date_range?: string;
  as_of?: string;
  ownership?: "individual" | "shared";
};

export type BatchPreview = SupportPreview & {
  name: string;
  batch?: { facts: string[]; hints: Hint[]; links?: Hint[] };
};

export const stem = (name: string) =>
  name
    .trim()
    .replace(/\.(md|txt|pdf|docx)$/i, "")
    .toLowerCase();

export function wikiTargets(text: string) {
  return Array.from(text.matchAll(/\[\[([^\]\n]+)\]\]/g), (m) =>
    m[1].split(/[|#]/)[0].trim(),
  ).filter(Boolean);
}

const distinct = (values: (string | undefined)[]) => [
  ...new Set(values.filter((v): v is string => !!v)),
];

function suggestedScope(
  scopes: Claim[],
  roles: string[],
  projects: string[],
  fallback: string,
) {
  const matches = (c: Claim, value: string) =>
    [
      c.employer_or_context,
      c.claim_text,
      c.employer_or_context.split(" · ").at(-1)!,
    ].some((label) => stem(label) === value);
  const parents = scopes.filter(
    (c) => c.category === "role" && roles.every((name) => matches(c, name)),
  );
  const candidates = projects.length
    ? scopes.filter(
        (c) =>
          c.category === "project" &&
          projects.every((name) => matches(c, name)) &&
          (!roles.length || parents.some((p) => p.id === c.parent_id)),
      )
    : parents;
  if (!projects.length && !roles.length) return fallback;
  if (
    !candidates.length &&
    projects.length === 1 &&
    roles.length &&
    parents.length === 1
  )
    return parents[0].id;
  return candidates.length === 1 ? candidates[0].id : "";
}

export function prepareBatch(
  files: BatchPreview[],
  scopes: Claim[],
  initial: string,
) {
  const mappings = files.flatMap((file) =>
    [...file.mappings, ...(file.batch?.links ?? [])].map((hint) => ({
      hint,
      targets: wikiTargets(hint.reference || hint.project || "").map(stem),
      restrictions: file.restrictions,
    })),
  );
  return files.flatMap((file, index) => {
    if (
      file.blocked ||
      !file.batch ||
      (!file.batch.facts.length && !file.restrictions.length)
    )
      return [];
    const name = stem(file.name);
    const links = mappings.filter((m) => m.targets.includes(name));
    const ambiguous = files.filter((f) => stem(f.name) === name).length > 1;
    const hints: Hint[] = [...file.batch.hints, ...links.map((m) => m.hint)];
    const roles = distinct(hints.map((h) => h.role?.toLowerCase()));
    const projects = distinct(
      hints.flatMap((h) => {
        if (!h.project) return [];
        const targets = wikiTargets(h.project);
        return targets.length ? targets.map(stem) : [stem(h.project)];
      }),
    );
    const dates = distinct(hints.map((h) => h.date_range));
    const owners = distinct(hints.map((h) => h.ownership));
    const asOf = distinct(hints.map((h) => h.as_of));
    const match = suggestedScope(scopes, roles, projects, initial);
    const scopeId = ambiguous ? "" : match;
    const needsProject =
      projects.length &&
      scopes.some((c) => c.id === scopeId && c.category === "role");
    // A note with only restrictions must have an explicit, unambiguous
    // destination. The initial selection alone cannot assign its rules.
    if (
      !file.batch.facts.length &&
      (!scopeId || needsProject || !(roles.length || projects.length))
    )
      return [];
    return [
      {
        index,
        file,
        scopeId,
        title: "",
        hint: distinct(hints.flatMap((h) => [h.role, h.project])).join(" · "),
        warning: ambiguous
          ? "Ambiguous filename"
          : needsProject
            ? "Role matched. Check the project or enter a public title"
            : !match && (roles.length || projects.length)
              ? "No unique role or project match"
              : "",
        dates,
        dateRange: dates.length === 1 ? dates[0] : "",
        asOf: asOf.length === 1 ? asOf[0] : "",
        ownership: owners.length === 1 ? owners[0] : "",
        use: "private" as EvidenceUse,
        restrictions: distinct([
          ...file.restrictions,
          ...links.flatMap((m) => m.restrictions),
        ]),
        facts: file.batch.facts.map((excerpt) => ({
          excerpt,
          text: excerpt,
          selected: false,
          contributionConfirmed: false,
        })),
      },
    ];
  });
}

export type BatchRow = ReturnType<typeof prepareBatch>[number];

function target(row: BatchRow, scopes: Claim[]) {
  const title = row.title.trim();
  const scope = scopes.find((c) => c.id === row.scopeId);
  return title
    ? scopes.find(
        (c) =>
          c.parent_id === row.scopeId &&
          c.employer_or_context.toLowerCase() ===
            `${scope?.employer_or_context} · ${title}`.toLowerCase(),
      )
    : scope;
}

export function headingWarning(
  row: BatchRow,
  selected: BatchRow[],
  scopes: Claim[],
) {
  const title = row.title.trim();
  const dates = row.dateRange.trim();
  const heading = target(row, scopes);
  if (row.dates.length > 1 && !dates)
    return `Conflicting dates · ${row.dates.join(" / ")}. Check the dates before comparing.`;
  if (heading && dates && dates !== heading.date_range)
    return `Conflicting dates · The saved heading has ${heading.date_range || "no dates"}. Update the heading first or clear this field to keep the saved dates.`;
  if (!title || !row.scopeId) return "";
  if (heading)
    return !heading.employer_or_context.endsWith(` · ${title}`)
      ? "Check the capitalization or choose the existing project under Attach to."
      : "";
  for (const peer of selected) {
    if (
      peer.scopeId !== row.scopeId ||
      peer.title.trim().toLowerCase() !== title.toLowerCase()
    )
      continue;
    if (peer.title.trim() !== title)
      return `Match the project title and capitalization in ${peer.file.name}.`;
    if (peer.dateRange.trim() !== dates)
      return `Conflicting dates · Use the same dates in ${peer.file.name} or leave both blank.`;
    if (peer.use !== row.use)
      return `Choose the same permission for this new project as in ${peer.file.name}.`;
  }
  return "";
}

// Deselecting a peer's last fact must not drop a rule from a mapped note.
export function applicableRestrictions(
  row: BatchRow,
  rows: BatchRow[],
  scopes: Claim[],
) {
  const heading = target(row, scopes);
  const parent = row.title.trim() ? row.scopeId : heading?.parent_id;
  return distinct(
    rows.flatMap((peer) => {
      if (row === peer) return peer.restrictions;
      if (!row.scopeId || !peer.scopeId || !peer.restrictions.length) return [];
      const other = target(peer, scopes);
      if (other && (other.id === heading?.id || other.id === parent))
        return peer.restrictions;
      if (
        row.scopeId === peer.scopeId &&
        row.title.trim().toLowerCase() === peer.title.trim().toLowerCase()
      )
        return peer.restrictions;
      return [];
    }),
  );
}

export function selectedSource(row: BatchRow, restrictions = row.restrictions) {
  return {
    scope_id: row.scopeId,
    title: row.title.trim() || null,
    date_range: row.dateRange.trim() || null,
    as_of: row.asOf || null,
    source_hash: row.file.source_hash,
    ownership: row.ownership,
    use: row.use,
    restrictions,
    facts: row.facts
      .filter((f) => f.selected)
      .map((f) => ({
        text: f.text.trim(),
        edited: f.text.trim() !== f.excerpt,
        ...(row.ownership === "shared" && f.contributionConfirmed
          ? { contribution_confirmed: true }
          : {}),
      })),
  };
}
