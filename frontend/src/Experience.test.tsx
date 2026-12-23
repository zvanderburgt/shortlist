import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ProfilePage } from "./Profile";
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
    calls.push({ path, body: init.body && JSON.parse(String(init.body)) });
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
  return { user, calls, patch };
}

it("keeps notes separate from resume text and reviews them before additive extraction", async () => {
  const doc = {
    source_doc_id: "notes",
    redacted_text: "Built maps",
    redacted_sha256: "hash",
    warnings: [],
    contact_header: {},
  };
  const { user, calls, patch } = setup([role], {
    "/api/intake/scrub-preview": doc,
    "/api/intake/documents/notes/redaction": doc,
    "/api/intake/extractions": { id: "job" },
    "/api/intake/extractions/job": { pending: false },
    "/api/claims": [role, project],
  });
  await user.click(screen.getByText("Add more experience"));
  await user.type(screen.getByLabelText("Resume text"), "Other text");
  await user.click(screen.getByText("Describe your experience"));
  await user.type(screen.getByLabelText("Experience notes"), "Built maps");
  await user.click(screen.getByText("Preview redactions"));
  await screen.findByLabelText("Redacted text");
  expect(calls).toEqual([
    {
      path: "/api/intake/scrub-preview",
      body: expect.objectContaining({ raw_text: "Built maps" }),
    },
  ]);
  const extract = screen.getByRole<HTMLButtonElement>("button", {
    name: "Extract experience & skills",
  });
  expect(extract.disabled).toBe(true);
  await user.click(screen.getByLabelText(/I reviewed/));
  await user.click(extract);
  expect(calls[3]).toEqual({
    path: "/api/intake/extractions",
    body: {
      source_doc_id: "notes",
      redacted_sha256: "hash",
      confirm_redaction_reviewed: true,
    },
  });
  expect(patch).toHaveBeenCalledWith({ claims: [role, project] });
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
  await user.click(screen.getByText("Confirm facts"));
  expect(calls[0].body).toMatchObject({
    topic: "ownership",
    state: "answered",
    facts: ["Managed accounts.", "Trained staff."],
    use: "private",
  });
  expect(await screen.findByText(/Question 2 of/)).toBeTruthy();
});

it("adds a missing stack under its project as a draft", async () => {
  const { user, calls } = setup([role, project], { "/api/claims": stack });
  await user.click(screen.getByText("Add project detail"));
  await user.selectOptions(screen.getByLabelText(/Detail for Maps/), "stack");
  await user.type(
    screen.getByLabelText("Experience or skill"),
    stack.claim_text,
  );
  await user.click(screen.getByText("Save for review"));
  expect(calls[0].body).toMatchObject({
    kind: "stack",
    parent_id: project.id,
    category: "project",
    employer_or_context: project.employer_or_context,
    verified_by_user: false,
  });
});

it("edits a bullet in place without rewriting its context or dates", async () => {
  const { user, calls } = setup([role, project, stack], {
    "/api/claims/stack": stack,
  });
  await user.click(screen.getByText(stack.claim_text));
  const field = screen.getByLabelText("Experience or skill");
  expect(document.activeElement).toBe(field);
  expect(field.closest("li")).toBeTruthy();
  await user.type(field, ", TypeScript");
  await user.click(screen.getByText("Save & confirm"));
  expect(calls[0]).toEqual({
    path: "/api/claims/stack",
    body: { claim_text: "Stack: React, TypeScript", verified_by_user: true },
  });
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
