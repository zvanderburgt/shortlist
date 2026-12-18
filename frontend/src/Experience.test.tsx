import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ProfilePage } from "./Profile";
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
  expect(screen.getByText("Lake · Developer")).toBeTruthy();
  const group = within(
    screen.getByText(project.claim_text).closest("details")!,
  );
  expect(group.getByText(stack.claim_text)).toBeTruthy();
  expect(group.getByText("repository · as of 2025-10-01")).toBeTruthy();
  await user.click(group.getByText("Confirm all (2)"));
  expect(calls[0].body).toMatchObject({
    claim_ids: [project.id, stack.id],
    verified: true,
  });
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
