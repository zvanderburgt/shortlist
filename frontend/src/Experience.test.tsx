import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  render,
  screen,
  within,
  fireEvent,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ProfilePage } from "./Profile";
import repositoryPrompt from "./repository-experience-prompt.md?raw";
import { topics } from "./EvidenceQuestion";
import { references } from "./SupportingImport";
import { Claim, Data } from "./api";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const role: Claim = {
  id: "role",
  kind: "heading",
  category: "role",
  employer_or_context: "Lake",
  date_range: "2024 – Present",
  claim_text: "Developer",
  verified_by_user: true,
};
const project: Claim = {
  ...role,
  id: "project",
  parent_id: role.id,
  category: "project",
  employer_or_context: "Lake · Maps",
  claim_text: "Maps · co-designed",
  verified_by_user: false,
};
const stack: Claim = {
  ...project,
  id: "stack",
  parent_id: project.id,
  kind: "stack",
  claim_text: "Stack: React",
  provenance: "repository",
  as_of: "2025-10-01",
};

function workspace(claim: Claim) {
  return {
    revision: "base",
    approved: 1,
    pending: 0,
    markdown: "",
    blocks: [
      {
        id: claim.id,
        claim_id: claim.id,
        parent_id: null,
        kind: "heading",
        category: claim.category,
        text: claim.claim_text,
        context: claim.employer_or_context,
        status: "approved",
        use: "resume",
        source: "resume",
        facts: [],
        history: [],
        action: "add",
      },
    ],
  };
}

function setup(claims: Claim[], responses: Record<string, unknown>) {
  const user = userEvent.setup();
  const profile = {
    version: 2,
    preferences: {
      target_roles: [],
      target_locations: [],
      work_modes: [],
      blocked_terms: [],
      blocked_companies: [],
      dealbreakers: [],
    },
    expanded_roles: {},
    skill_aliases: {},
  };
  const calls: { path: string; body: unknown }[] = [];
  vi.stubGlobal("scrollTo", vi.fn());
  vi.stubGlobal("fetch", async (path: string, init: RequestInit) => {
    if (path === "/api/experience/sessions" && !init.body)
      return Response.json([]);
    if (path === "/api/experience/workspace")
      return Response.json(
        responses[path] ?? {
          blocks: [],
          approved: 0,
          pending: 0,
          revision: "base",
          markdown: "",
        },
      );
    if (path === "/api/intake/documents") return Response.json([]);
    calls.push({
      path,
      body:
        init.body instanceof Blob
          ? init.body
          : init.body && JSON.parse(String(init.body)),
    });
    return Response.json(responses[path] ?? {});
  });
  const patch = vi.fn();
  render(
    <ProfilePage
      data={{ profile, claims, docs: [], locations: [] } as unknown as Data}
      patch={patch}
      run={(_, fn) => void fn()}
      next={vi.fn()}
    />,
  );
  const advanced = screen.queryByText(
    "Sources, permissions and existing claims",
  );
  if (advanced) fireEvent.click(advanced);
  return { user, calls, patch };
}

const primary = {
  source_doc_id: "notes",
  filename: "Notes",
  redacted_text: "Built maps",
  redacted_sha256: "hash",
  warnings: [],
  contact_header: {},
};
const scope = {
  authorization: "token",
  provider: "Sample provider",
  calls: 3,
  characters: 27,
  sources: [
    { name: "Notes", text: "Built maps", withheld: false },
    { name: "Pasted notes 1.md", text: "Managed suppliers", withheld: true },
  ],
  warnings: ["Private sections withheld."],
};
it("keeps both entry drafts on Back and sends a marked report only after review", async () => {
  const { user, calls } = setup([], {
    "/api/intake/scrub-preview": primary,
    "/api/experience/preview": scope,
    "/api/experience/sessions": { id: "session", state: "running" },
  });
  await user.click(screen.getByText("Yes, use my résumé"));
  await user.type(screen.getByLabelText("Resume text"), "Other text");
  await user.click(screen.getByRole("button", { name: "Back" }));
  await user.click(screen.getByText("No, start from scratch"));
  await user.type(screen.getByLabelText("Experience notes"), "Built maps");
  await user.click(screen.getByText("Preview redactions"));
  await user.click(screen.getByText("Copy prompt for my coding agent"));
  expect(await navigator.clipboard.readText()).toBe(repositoryPrompt);
  await user.click(screen.getByText("Paste notes"));
  await user.selectOptions(
    screen.getByLabelText("Document type"),
    "agent_report",
  );
  await user.type(
    screen.getByLabelText(/Text from Pasted/),
    "Managed suppliers",
  );
  expect(calls).toEqual([
    {
      path: "/api/intake/scrub-preview",
      body: expect.objectContaining({
        raw_text: "Built maps",
        full_name: null,
      }),
    },
  ]);
  await user.click(screen.getByText("Review draft scope"));
  expect(await screen.findByText("Private sections withheld.")).toBeTruthy();
  expect(screen.getByText(/Sample provider/).textContent).toContain(
    "3 requests",
  );
  expect(calls.map((c) => c.path)).toEqual([
    "/api/intake/scrub-preview",
    "/api/experience/preview",
  ]);
  await user.click(screen.getByText("Create my draft"));
  expect(calls.at(-1)).toEqual({
    path: "/api/experience/sessions",
    body: {
      source_doc_id: "notes",
      redacted_sha256: "hash",
      destination: "multiple",
      local: false,
      authorization: "token",
      notes: [
        {
          filename: "Pasted notes 1.md",
          text: "Managed suppliers",
          kind: "agent_report",
        },
      ],
    },
  });
});

it("keeps valid files usable when one upload cannot be parsed, and never follows linked notes", async () => {
  const { user, calls } = setup([role], {
    "/api/intake/read-file": { text: "First report" },
    "/api/experience/preview": scope,
    "/api/experience/sessions": { id: "session", state: "completed" },
  });
  await user.click(screen.getByRole("button", { name: "Add experience" }));
  const markdown = Object.assign(new File([""], "report.md"), {
    arrayBuffer: async () => new TextEncoder().encode("See [[Missing]]").buffer,
  });
  const broken = new File([new Uint8Array(5 * 1024 * 1024 + 1)], "scan.pdf");
  await user.upload(screen.getByLabelText("Supporting files"), [
    new File(["doc"], "one.docx"),
    broken,
    markdown,
  ]);
  expect(await screen.findByText("Missing · not supplied")).toBeTruthy();
  expect(screen.getByText(/Choose files up to 5 MiB/)).toBeTruthy();
  expect(screen.getByDisplayValue("First report")).toBeTruthy();
  await user.click(screen.getByText("Remove scan.pdf"));
  await user.selectOptions(
    screen.getAllByLabelText("Document type")[0],
    "master_resume",
  );
  await user.click(screen.getByText("Preview redactions"));
  await user.click(screen.getByText("Save locally"));
  expect(calls.map((c) => c.path)).toEqual([
    "/api/intake/read-file",
    "/api/experience/preview",
    "/api/experience/sessions",
  ]);
  expect(calls.at(-1)?.body).toMatchObject({
    local: true,
    authorization: "token",
    notes: [
      { filename: "one.docx", kind: "master_resume", text: "First report" },
      { filename: "report.md", kind: "project_notes", text: "See [[Missing]]" },
    ],
  });
});

it("keeps role context when filtered and confirms only that project's drafts", async () => {
  const { user, calls } = setup([stack, role, project], {
    "/api/claims/verify-bulk": { claims: [] },
  });
  await user.click(screen.getByLabelText(/Needs review/));
  expect(screen.getByText("Lake")).toBeTruthy();
  expect(screen.getByText(role.claim_text)).toBeTruthy();
  const group = within(
    screen.getByText(project.claim_text).closest("details")!,
  );
  expect(group.getByText(stack.claim_text)).toBeTruthy();
  await user.click(
    within(group.getByText(stack.claim_text).closest("li")!).getByTitle(
      "Sources and use limits",
    ),
  );
  expect(group.getByText("repository · as of 2025-10-01")).toBeTruthy();
  await user.click(group.getByText("Confirm all (2)"));
  expect(calls[0].body).toMatchObject({
    claim_ids: [project.id, stack.id],
    verified: true,
  });
});

it("only resolves unambiguous wiki references within the batch", () => {
  expect(
    references("[[API#notes|details]] [[API]] [[Other]] [[../Private]]", [
      "api.md",
      "Other.md",
      "Other.txt",
      "Private.md",
    ]),
  ).toEqual([
    "API · selected",
    "Other · ambiguous",
    "../Private · not supplied",
  ]);
});

it("requires excerpt selection and explicit confirmation before saving support", async () => {
  const text = "Managed supplier accounts";
  const { user, calls } = setup([role], {
    "/api/support/preview": { text, masked: 0 },
    "/api/support/review": {
      digest: "digest",
      candidates: [{ text, relation: "new", related: null }],
    },
    "/api/support/accept": [
      { ...role, id: "fact", kind: "bullet", claim_text: text },
    ],
  });
  await user.click(screen.getByTitle("Sources and use limits"));
  await user.click(screen.getByText("Attach documents"));
  await user.type(screen.getByLabelText("Or paste project notes"), text);
  await user.click(screen.getByText("Check for sensitive details"));
  await user.click(await screen.findByText("Compare with experience"));
  await user.click(await screen.findByLabelText(/New fact/));
  const save = screen.getByRole<HTMLButtonElement>("button", {
    name: "Save selected excerpts",
  });
  expect(save.disabled).toBe(true);
  await user.click(screen.getByLabelText(/I reviewed these excerpts/));
  await user.click(save);
  expect(calls.at(-1)?.body).toMatchObject({
    scope_id: "role",
    confirmed: true,
    selected: [0],
    digest: "digest",
  });
});

it("reviews multiple facts locally before one scoped confirmation", async () => {
  const { user, calls } = setup([role], { "/api/claims/role/answers": [role] });
  await user.click(screen.getByTitle("Sources and use limits"));
  await user.click(screen.getByText("Strengthen this role"));
  await user.type(
    screen.getByLabelText(/personally responsible/),
    "Managed accounts. Trained staff.",
  );
  await user.click(screen.getByText("Review facts"));
  expect(calls).toHaveLength(0);
  await user.click(screen.getByText("Save privately"));
  expect(calls[0].body).toMatchObject({
    topic: "ownership",
    state: "answered",
    facts: ["Managed accounts.", "Trained staff."],
    use: "private",
  });
  expect(await screen.findByText(/Question 2 of/)).toBeTruthy();
});

it("preselects a project when adding a detail and preserves the reviewed destination", async () => {
  const confirmed = { ...project, verified_by_user: true };
  const { user, calls } = setup([role, confirmed], {
    "/api/experience/workspace": workspace(confirmed),
    "/api/intake/scrub-preview": primary,
    "/api/experience/preview": scope,
    "/api/experience/sessions": { id: "session", state: "completed" },
  });
  await user.click(await screen.findByRole("button", { name: "Add detail" }));
  expect(
    screen.getByLabelText<HTMLSelectElement>(/What are you adding/).value,
  ).toBe("detail");
  expect(screen.getByLabelText<HTMLSelectElement>("Add to").value).toBe(
    "project",
  );
  await user.type(
    screen.getByRole("textbox", { name: "Experience or skill" }),
    "Stack: React",
  );
  await user.click(screen.getByText("Preview redactions"));
  await user.click(screen.getByText("Save locally"));
  expect(calls.at(-1)?.body).toMatchObject({
    target_id: "project",
    destination: "detail",
    local: true,
  });
});

it.each([true, false])(
  "shows prior facts and explicitly chooses supersession (%s)",
  async (supersede) => {
    const answered = {
      ...role,
      experience: { answers: { scale: { ids: ["fact"], state: "answered" } } },
    };
    const { user, calls } = setup(
      [
        answered,
        {
          ...stack,
          kind: "bullet",
          id: "fact",
          parent_id: role.id,
          claim_text: "Processed 12 files.",
        },
      ],
      { "/api/claims/role/answers": [role] },
    );
    await user.click(screen.getAllByTitle("Sources and use limits")[0]);
    await user.click(screen.getByText(/Use & limits/));
    await user.click(screen.getByText("Reopen"));
    expect(calls).toHaveLength(0);
    await user.click(
      screen.getByText(
        supersede ? "Replace previous facts" : "Keep previous facts",
      ),
    );
    expect(calls[0].body).toMatchObject({
      topic: "scale",
      state: "reset",
      supersede,
    });
  },
);

it("edits a bullet in place without rewriting its context or dates", async () => {
  const { user, calls } = setup([role, project, stack], {
    "/api/claims/stack": stack,
  });
  await user.click(screen.getByText(stack.claim_text));
  const field = screen.getByRole("textbox", { name: "Experience or skill" });
  expect(document.activeElement).toBe(field);
  expect(field.closest("li")).toBeTruthy();
  await user.type(field, ", TypeScript");
  await user.click(screen.getByText("Save & confirm"));
  expect(calls[0]).toEqual({
    path: "/api/claims/stack",
    body: { claim_text: "Stack: React, TypeScript", verified_by_user: true },
  });
});

it("keeps only the selected Experience editor open across the master and source entries", async () => {
  const { user, calls } = setup([role, project, stack], {
    "/api/experience/workspace": workspace(role),
  });
  const article = await screen.findByRole("article", { name: role.claim_text });
  const editMaster = () =>
    within(article).getByRole("button", { name: "Edit" });
  await user.click(editMaster());
  await user.keyboard("{End} II");
  await user.click(screen.getByTitle("Edit"));
  expect(screen.queryByLabelText("Wording")).toBeNull();
  expect(screen.getByLabelText("Experience or skill")).toBeTruthy();
  await user.click(editMaster());
  expect(screen.queryByLabelText("Experience or skill")).toBeNull();
  expect(document.activeElement).toBe(screen.getByDisplayValue("Developer II"));
  await user.click(screen.getByRole("button", { name: project.claim_text }));
  expect(screen.queryByLabelText("Wording")).toBeNull();
  expect(document.activeElement).toBe(screen.getByLabelText("Title"));
  await user.click(screen.getByText("Cancel"));
  expect(screen.queryByLabelText("Title")).toBeNull();
  expect(screen.queryByLabelText("Wording")).toBeNull();
  expect(calls).toHaveLength(0);
});

it("switches focus between a manual job's first bullet and header", async () => {
  const first = {
    ...role,
    kind: "bullet" as const,
    employer_or_context: "Lake — Developer",
    claim_text: "Built APIs",
  };
  const { user, calls } = setup([first], {});
  await user.click(screen.getByText(first.claim_text));
  await user.click(screen.getByText("Developer"));
  expect(document.activeElement).toBe(screen.getByLabelText("Title"));
  await user.click(screen.getByText(first.claim_text));
  expect(document.activeElement).toBe(
    screen.getByLabelText("Experience or skill"),
  );
  expect(screen.queryByText("Save header")).toBeNull();
  await user.click(screen.getByText("2024 – Present"));
  expect(document.activeElement).toBe(screen.getByLabelText("Date range"));
  await user.type(document.activeElement!, " revised");
  await user.click(screen.getByText("Lake"));
  expect(document.activeElement).toBe(
    screen.getByLabelText("Employer or context"),
  );
  expect(screen.getByDisplayValue("2024 – Present revised")).toBeTruthy();
  await user.click(screen.getByText(first.claim_text));
  await user.type(screen.getByLabelText("Experience or skill"), " for users");
  await user.click(screen.getByText("Developer"));
  expect(screen.getByDisplayValue("2024 – Present revised")).toBeTruthy();
  await user.click(screen.getByText("Cancel"));
  await user.click(screen.getByText(first.claim_text));
  expect(screen.getByDisplayValue("Built APIs for users")).toBeTruthy();
  expect(calls).toHaveLength(0);
});

it("keeps the full detail form when clicking back into a changed context", async () => {
  const first = { ...role, kind: "bullet" as const, claim_text: "Built APIs" };
  const second = { ...first, id: "two", claim_text: "Wrote tests" };
  const { user, calls } = setup([first, second], { "/api/claims/role": first });
  await user.click(screen.getAllByTitle("Edit")[0]);
  await user.type(screen.getByLabelText("Employer or context"), " Inc");
  await user.click(screen.getByText(second.claim_text));
  await user.type(screen.getByLabelText("Experience or skill"), " daily");
  await user.click(screen.getByText(first.claim_text));
  expect(screen.getByDisplayValue("Lake Inc")).toBeTruthy();
  await user.click(screen.getByText("Save for review"));
  expect(calls).toHaveLength(1);
  expect(calls[0].body).toMatchObject({
    employer_or_context: "Lake Inc",
    claim_text: first.claim_text,
  });
  await user.click(screen.getByText(second.claim_text));
  expect(screen.getByDisplayValue("Wrote tests daily")).toBeTruthy();
});

it("edits shared dates across a manual job without merging separate tenures", async () => {
  const first = {
    ...role,
    kind: "bullet" as const,
    employer_or_context: "Lake — Developer",
    claim_text: "Built APIs",
  };
  const second = { ...first, id: "two", claim_text: "Reviewed designs" };
  const earlier = { ...first, id: "three", date_range: "2020" };
  const { user, calls } = setup([first, second, earlier], {
    "/api/claims/experience/header": [],
  });
  await user.click(screen.getByText("2024 – Present"));
  const field = screen.getByLabelText("Date range");
  expect(document.activeElement).toBe(field);
  await user.clear(field);
  await user.type(field, "2023 – Present");
  await user.click(screen.getByText("Save header"));
  expect(calls[0].body).toMatchObject({
    claim_ids: [first.id, second.id],
    employer_or_context: "Lake — Developer",
    date_range: "2023 – Present",
  });
});

it("includes visible nested projects in the role deletion preview", async () => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true;
  };
  HTMLDialogElement.prototype.close = function () {
    this.open = false;
  };
  const { user, calls } = setup([role, project, stack], {});
  await user.click(screen.getByTitle("Delete group (3)"));
  const dialog = within(screen.getByRole("dialog"));
  expect(dialog.getByText(project.claim_text)).toBeTruthy();
  expect(dialog.getByText(stack.claim_text)).toBeTruthy();
  await user.click(dialog.getByText("Cancel"));
  expect(calls).toHaveLength(0);
  Reflect.deleteProperty(HTMLDialogElement.prototype, "showModal");
  Reflect.deleteProperty(HTMLDialogElement.prototype, "close");
});

it("approves a public project and correction without sending its private mapping", async () => {
  const text = "Co-designed an intake form";
  const { user, calls } = setup([role], {
    "/api/support/preview": {
      text,
      masked: 0,
      mappings: [{ project: "HiddenCodename", correction: "IGNORE-MARKER" }],
      source_hash: "a".repeat(64),
    },
    "/api/support/review": {
      digest: "digest",
      candidates: [{ text, relation: "new", project: 0, related: null }],
      projects: [null],
    },
    "/api/support/accept": [
      { ...role, id: "fact", kind: "bullet", claim_text: text },
    ],
  });
  await user.click(screen.getByTitle("Sources and use limits"));
  await user.click(screen.getByText("Attach documents"));
  await user.type(screen.getByLabelText("Or paste project notes"), text);
  await user.click(screen.getByText("Check for sensitive details"));
  expect(await screen.findByText("HiddenCodename")).toBeTruthy();
  await user.click(screen.getByText(/Move reviewed text/));
  await user.type(
    screen.getByLabelText("Public project title"),
    "Public forms",
  );
  await user.click(screen.getByText("Compare with experience"));
  await user.click(await screen.findByLabelText(/New fact/));
  const usage = screen.getByLabelText<HTMLSelectElement>("Allow use for");
  expect(usage.value).toBe("private");
  await user.selectOptions(usage, "resume");
  await user.click(screen.getByLabelText(/Record this wording/));
  await user.click(screen.getByLabelText(/I reviewed these excerpts/));
  await user.click(screen.getByText("Save selected excerpts"));
  expect(calls.at(-1)?.body).toMatchObject({
    projects: [{ title: "Public forms", text, date_range: null }],
    independent: false,
    confirm_projects: true,
    corrected: [0],
    use: "resume",
  });
  expect(JSON.stringify(calls)).not.toMatch(/HiddenCodename|IGNORE-MARKER/);
});

it.each(["vendors", "queues", "files", "items"])(
  "recognizes reported scale in %s and prioritizes explicitly reopened questions",
  (unit) => {
    const detail = {
      ...stack,
      kind: "bullet" as const,
      parent_id: role.id,
      verified_by_user: true,
      claim_text: "Processed 230 " + unit,
    };
    expect(topics(role, [detail], [])).not.toContain("scale");
    const reopened = {
      ...role,
      experience: {
        answer_history: [
          {
            state: "answered",
            topic: "scale",
            at: "2025-01-01",
            supersede: false,
          },
        ],
      },
    };
    expect(topics(reopened, [detail], [])[0]).toBe("scale");
  },
);

it("starts Strengthen from the editor and explicitly allows an answer on résumés", async () => {
  const { user, calls } = setup([role], {
    "/api/claims/role/answers": [role],
    "/api/experience/workspace": workspace(role),
  });
  await user.click(
    await screen.findByRole("button", { name: "Strengthen my profile" }),
  );
  await user.type(
    screen.getByLabelText(/personally responsible/),
    "Tested an intake form.",
  );
  await user.click(screen.getByText("Review facts"));
  await user.selectOptions(screen.getByLabelText("Allow use for"), "resume");
  await user.click(screen.getByText("Confirm for résumés"));
  expect(calls[0].body).toMatchObject({
    state: "answered",
    use: "resume",
    facts: ["Tested an intake form."],
  });
  await user.click(screen.getByText("Skip until reopened"));
  expect(calls[1].body).toMatchObject({ state: "skipped", facts: [] });
});
