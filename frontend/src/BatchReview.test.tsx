import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Claim } from "./api";
import { SupportingImport } from "./SupportingImport";
import { BatchReview } from "./BatchReview";
import {
  BatchPreview,
  prepareBatch,
  headingWarning,
  applicableRestrictions,
} from "./supportBatch";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const role: Claim = {
  id: "r",
  kind: "heading",
  category: "role",
  employer_or_context: "Studio",
  date_range: "2020 – Present",
  claim_text: "Engineer",
  verified_by_user: true,
};
const project: Claim = {
  ...role,
  id: "p",
  parent_id: role.id,
  category: "project",
  date_range: "2024",
  employer_or_context: "Studio · Maps",
  claim_text: "Maps",
};
const note = (name: string, fact: string, date = "2024"): BatchPreview => ({
  name,
  text: "CANARY raw context",
  masked: 0,
  source_hash: name.charCodeAt(0).toString(16).repeat(32),
  mappings: [],
  restrictions: [],
  blocked: false,
  questions: 0,
  batch: {
    facts: fact ? [fact] : [],
    hints: [
      { date_range: date },
      { as_of: "2026-04-01" },
      { ownership: "individual" },
    ],
  },
});

it("resolves only exact selected wiki links and leaves conflicting assignments empty", () => {
  const index = note("index.md", "");
  index.mappings = [
    { project: "Maps", role: "Studio", reference: "[[A#items|see]]" },
    { project: "Maps", role: "Studio", reference: "[[B]]" },
    { project: "Maps", role: "Studio", reference: "[[C]]" },
    { project: "Unknown", reference: "[[C]]" },
    { project: "Maps", reference: "[[../D]]" },
  ];
  const files = ["A.md", "B.txt", "B.md", "C.md", "D.md"].map((name) =>
    note(name, "Tested forms"),
  );
  index.batch!.links = [
    { reference: "[[A]]", date_range: "2025", ownership: "shared" },
  ];
  const rows = prepareBatch([index, ...files], [role, project], "");
  expect(rows[0].dates).toEqual(["2024", "2025"]);
  expect(rows[0].ownership).toBe("");
  expect(prepareBatch([index, ...files], [role], "")[0].scopeId).toBe(role.id);
  expect(rows.map((r) => r.scopeId)).toEqual(["p", "", "", "", ""]);
  expect(rows[1].warning).toMatch(/ambiguous/i);
  expect(rows[3].warning).toMatch(/no unique/i);
  expect(
    prepareBatch(
      [index, ...files],
      [role, project, { ...project, id: "duplicate" }],
      "",
    )[0].scopeId,
  ).toBe("");
});

it("reviews nine notes together, flags ambiguous links and dates, and sends only approved wording", async () => {
  const start = performance.now();
  const index = note("Guide.md", "");
  index.mappings = Array.from({ length: 9 }, (_, i) => ({
    project: "Maps",
    role: "Studio",
    reference: `[[Note${i}#facts|open]]`,
  }));
  index.mappings.push(
    { correction: "CANARY private correction" },
    { project: "Other", reference: "[[Note8]]" },
  );
  const text = [
    "Tested payroll",
    "Co-designed maps",
    "Built routes",
    "Tracked errors",
    "Documented imports",
    "Tested addresses",
    "Fixed email alerts",
    "Indexed invoices",
    "Reviewed releases",
  ];
  const notes = text.map((t, i) => ({
    ...note(`Note${i}.md`, t, i === 7 ? "2025" : "2024"),
    source_hash: String(i).repeat(64),
  }));
  const files = [index, ...notes];
  const requests: { path: string; body: Record<string, unknown> }[] = [];
  const update = vi.fn();
  vi.stubGlobal("fetch", async (path: string, init: RequestInit) => {
    const body = JSON.parse(String(init.body));
    if (path === "/api/support/preview")
      return Response.json(files.find((f) => f.name === body.filename));
    requests.push({ path, body });
    if (path === "/api/support/batch/review")
      return Response.json({
        digest: "digest",
        reports: body.sources.map(() => ({
          candidates: [{ relation: "new", related: null }],
        })),
      });
    return Response.json([project]);
  });
  render(
    <SupportingImport
      claims={[role, project]}
      scopes={[role, project]}
      roles={[]}
      initial=""
      close={vi.fn()}
      run={(_, fn) => void fn()}
      update={update}
    />,
  );
  fireEvent.change(screen.getByLabelText("Choose supporting files"), {
    target: {
      files: files.map((f) => ({
        name: f.name,
        size: 100,
        arrayBuffer: async () =>
          new TextEncoder().encode("CANARY entire file").buffer,
      })),
    },
  });
  fireEvent.click(screen.getByText("Check for sensitive details"));
  await screen.findByText("Review supporting files together");
  expect(
    screen.getByRole("heading", { name: /Studio · Maps.*8 files/ }),
  ).toBeTruthy();
  expect(screen.getAllByText(/Excerpt ·/)).toHaveLength(9);
  expect(screen.getByText(/No unique role/)).toBeTruthy();
  expect(screen.getByText("Guide.md · CANARY private correction")).toBeTruthy();
  expect(screen.getByText(/Conflicting dates/)).toBeTruthy();
  const compare = screen.getByRole("button", {
    name: "Compare selected facts",
  });
  expect(compare.hasAttribute("disabled")).toBe(true);
  const card = (i: number) =>
    within(screen.getByRole("group", { name: new RegExp(`Note${i}\\.md`) }));
  for (let i = 0; i < 9; i++) {
    const row = card(i);
    expect(
      (row.getByLabelText("Allow use for") as HTMLSelectElement).value,
    ).toBe("private");
    expect((row.getByLabelText("Attach to") as HTMLSelectElement).value).toBe(
      i === 8 ? "" : "p",
    );
    fireEvent.click(row.getByRole("checkbox"));
  }
  expect(compare.hasAttribute("disabled")).toBe(true);
  fireEvent.change(card(8).getByLabelText("Attach to"), {
    target: { value: "p" },
  });
  fireEvent.change(card(7).getByLabelText("Role or project dates"), {
    target: { value: "2024" },
  });
  fireEvent.change(card(0).getByLabelText("Public wording"), {
    target: { value: "Verified payroll totals" },
  });
  expect(card(0).getByText(/Owner correction/)).toBeTruthy();
  fireEvent.change(card(1).getByLabelText("Ownership"), {
    target: { value: "shared" },
  });
  fireEvent.change(card(1).getByLabelText("Allow use for"), {
    target: { value: "resume" },
  });
  fireEvent.click(compare);
  const save = await screen.findByText("Save approved facts together");
  expect(save.hasAttribute("disabled")).toBe(true);
  fireEvent.click(screen.getByLabelText(/I checked confidentiality/));
  fireEvent.change(card(2).getByLabelText("Source date"), {
    target: { value: "2025-06-01" },
  });
  expect(screen.queryByText("Save approved facts together")).toBeNull();
  fireEvent.click(compare);
  fireEvent.click(await screen.findByLabelText(/I checked confidentiality/));
  fireEvent.click(screen.getByText("Save approved facts together"));
  await screen.findByText("Saved 9 approved facts.");
  expect(update).toHaveBeenCalledWith([project]);
  expect(requests.map((r) => r.path)).toEqual([
    "/api/support/batch/review",
    "/api/support/batch/review",
    "/api/support/batch/accept",
  ]);
  expect(JSON.stringify(requests)).not.toMatch(/CANARY|Note\d|Tested payroll/);
  const approval = requests.at(-1)!.body;
  expect(approval.confirmed).toBe(true);
  expect(approval.sources).toHaveLength(9);
  expect(approval.sources).toEqual(
    expect.arrayContaining([
      expect.objectContaining({
        use: "private",
        facts: [{ text: "Verified payroll totals", edited: true }],
      }),
      expect.objectContaining({
        ownership: "shared",
        use: "resume",
        scope_id: "p",
      }),
    ]),
  );
  console.info(
    `Nine-note automated UI run ${Math.round(performance.now() - start)} ms`,
  );
}, 20000);

it("flags incompatible headings and retains restrictions from mapped peers without selected facts", () => {
  const scopes = [role, project];
  const [parent, first, second, sibling] = prepareBatch(
    ["A", "B", "C", "D"].map((name) => ({
      ...note(name, "Built forms"),
      restrictions: [name],
    })),
    scopes,
    role.id,
  );
  first.title = "Atlas";
  second.title = "ATLAS";
  sibling.scopeId = project.id;
  expect(headingWarning(first, [second], scopes)).toMatch(/capitalization/);
  second.title = "Atlas";
  second.dateRange = "";
  expect(headingWarning(first, [second], scopes)).toMatch(/Conflicting dates/);
  expect(headingWarning(second, [first], scopes)).toMatch(/Conflicting dates/);
  expect(
    headingWarning(sibling, [], [{ ...project, date_range: null }]),
  ).toMatch(/no dates/);
  const rows = [parent, first, second, sibling];
  expect(applicableRestrictions(first, rows, scopes)).toEqual(["A", "B", "C"]);
  expect(applicableRestrictions(sibling, rows, scopes)).toEqual(["A", "D"]);
  expect(applicableRestrictions(parent, rows, scopes)).toEqual(["A"]);
  first.title = "Maps";
  expect(applicableRestrictions(sibling, rows, scopes)).toEqual([
    "A",
    "B",
    "D",
  ]);
});

it("locates conflicts and binds shared confirmation to the reviewed wording", async () => {
  const files = ["A", "B"].map((name, i) => ({
    ...note(name, `Launched ${5 + i} sites`),
    links: [],
  }));
  files[0].batch!.hints = [{ ownership: "shared" }];
  const rules = note("Limits", "");
  rules.restrictions = ["sole credit"];
  rules.batch!.hints = [{ project: "Maps" }];
  files.push({ ...rules, links: [] });
  const request = vi
    .fn()
    .mockResolvedValueOnce(
      Response.json({
        reports: [1, 0].map((peer) => ({
          candidates: [{ relation: "conflict", peer }],
        })),
      }),
    )
    .mockResolvedValueOnce(
      Response.json({
        reports: [{ candidates: [{ relation: "contribution" }] }],
      }),
    )
    .mockResolvedValueOnce(
      Response.json({
        digest: "digest",
        reports: [{ candidates: [{ relation: "new" }] }],
      }),
    );
  vi.stubGlobal("fetch", request);
  render(
    <BatchReview
      files={files}
      scopes={[project]}
      initial={project.id}
      claims={[project]}
      individual={vi.fn()}
      saved={vi.fn()}
      run={(_, fn) => void fn()}
    />,
  );
  const compare = screen.getByText("Compare selected facts");
  const other = screen.getByLabelText(/Launched 6 sites/);
  fireEvent.click(screen.getByLabelText(/Launched 5 sites/));
  fireEvent.click(other);
  fireEvent.click(compare);
  await screen.findByText(/Conflicting figures.*Compare with B/);
  expect(screen.queryByText("Save approved facts together")).toBeNull();
  fireEvent.click(other);
  fireEvent.click(compare);
  await screen.findByText(/Describe your part/);
  const confirm = screen.getByLabelText(
    /I confirm this wording/,
  ) as HTMLInputElement;
  expect(confirm.checked).toBe(false);
  fireEvent.click(confirm);
  fireEvent.click(compare);
  await screen.findByText("Save approved facts together");
  expect(
    JSON.parse(request.mock.calls[2][1].body).sources[0].restrictions,
  ).toEqual(["sole credit"]);
  expect(JSON.parse(request.mock.calls[2][1].body).sources[0].facts[0]).toEqual(
    {
      text: "Launched 5 sites",
      edited: false,
      contribution_confirmed: true,
    },
  );
  fireEvent.change(screen.getAllByLabelText("Public wording")[0], {
    target: { value: "Built five websites" },
  });
  expect(confirm.checked).toBe(false);
  expect(screen.queryByText("Save approved facts together")).toBeNull();
});
