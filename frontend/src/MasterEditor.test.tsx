import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { useState } from "react";
import { MasterEditor as Editor } from "./MasterEditor";
import { type Profile, type Run, usageEvent } from "./api";
import { type Entry, type Workspace } from "./masterEditorModel";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function entry(id: string, fields: Partial<Entry> = {}): Entry {
  return {
    id,
    claim_id: null,
    category: "role",
    parent_id: null,
    text: id,
    context: "Lake",
    kind: "bullet",
    dates: null,
    status: "pending",
    source: "resume",
    quote: id,
    previous: null,
    ai: false,
    use: "resume",
    reason: null,
    action: "add",
    facts: [id],
    history: [],
    agent_report: false,
    ...fields,
  };
}
function approved(id: string, fields: Partial<Entry> = {}) {
  return entry(id, { status: "approved", claim_id: id, ...fields });
}
function workspace(blocks: Entry[], revision = "base"): Workspace {
  return {
    revision,
    blocks,
    approved: blocks.filter((e) => e.status === "approved").length,
    pending: blocks.filter(
      (e) => e.status === "pending" || e.status === "conflict",
    ).length,
    markdown: "untrusted cache",
  };
}

function MasterEditor(
  props: Omit<React.ComponentProps<typeof Editor>, "editingId" | "onEdit">,
) {
  const [editingId, onEdit] = useState<string>();
  return <Editor {...props} editingId={editingId} onEdit={onEdit} />;
}

function setup(
  blocks: Entry[],
  options: {
    active?: boolean;
    localOnly?: boolean;
    responses?: Record<string, () => unknown>;
  } = {},
) {
  const user = userEvent.setup();
  const calls: { path: string; method: string; body: unknown }[] = [];
  const fetch = vi.fn(async (path: string, init: RequestInit) => {
    const key = path.replace(/^\/api\/experience\//, "");
    calls.push({
      path: key,
      method: init.method!,
      body: init.body && JSON.parse(String(init.body)),
    });
    const value =
      options.responses?.[key]?.() ??
      (key === "workspace"
        ? workspace(blocks)
        : key === "decisions" || key === "ask"
          ? workspace([], "saved")
          : []);
    return value instanceof Response ? value : Response.json(value);
  });
  vi.stubGlobal("fetch", fetch);
  const run: Run = (_, fn) => {
    void fn();
  };
  const props = {
    data: { profile: {} as Profile, claims: [], docs: [] },
    active: options.active ?? true,
    localOnly: options.localOnly,
    patch: vi.fn(),
    onAdd: vi.fn(),
    onStrengthen: vi.fn(),
    run,
  };
  const view = render(<MasterEditor {...props} />);
  return { user, calls, props, view };
}
const button = (name: string | RegExp) =>
  screen.getByRole<HTMLButtonElement>("button", { name });
const block = (name: string) => within(screen.getByRole("article", { name }));
const details = (name: string) =>
  block(name).getByRole("button", {
    name: /Details and history|Review suggestion/,
  });
const select = (name: string) =>
  block(name).getByRole("checkbox", { name: /Select for approval/ });

it("approves eligible entries across sections with their current permissions", async () => {
  const conflict = entry("Dates", { status: "conflict", kind: "heading" });
  const skipped = entry("Check source", { category: "skill" });
  const { user, calls } = setup(
    [
      entry("Detail", { parent_id: "Engineer", ai: true }),
      entry("Engineer", { kind: "heading" }),
      entry("Private note", { use: "private" }),
      skipped,
      conflict,
      entry("Project", { parent_id: "Dates", kind: "heading" }),
      entry("Nested", { parent_id: "Project" }),
      entry("Orphan", { parent_id: "Missing" }),
      entry("Report", { agent_report: true }),
      entry("Removal", { action: "remove" }),
      entry("Restricted", { derived: true, use: "private" }),
      entry("Option A", { claim_id: "Original", action: "replace" }),
      entry("Option B", { claim_id: "Original", action: "replace" }),
      approved("Original"),
    ],
    {
      responses: {
        decisions: () => ({
          ...workspace([conflict, skipped], "saved"),
          skipped: { [skipped.id]: "Check supporting evidence." },
        }),
      },
    },
  );
  await user.click(
    await screen.findByRole("button", { name: "Approve all (4)" }),
  );
  expect(
    calls.filter((c) => c.path === "decisions").map((c) => c.body),
  ).toEqual([
    {
      revision: "base",
      approve_all: true,
      decisions: [
        { id: "Engineer", action: "approve", use: "resume" },
        { id: "Detail", action: "approve", use: "resume" },
        { id: "Private note", action: "approve", use: "private" },
        { id: skipped.id, action: "approve", use: "resume" },
      ],
    },
  ]);
  expect(await screen.findByText("Approved 3. 2 left to review.")).toBeTruthy();
  expect(
    block(skipped.id).getByText("Check supporting evidence."),
  ).toBeTruthy();
  expect(screen.queryByRole("button", { name: /Approve all/ })).toBeNull();
});

it("reports duplicates separately from new approvals and shows one surviving section", async () => {
  const heading = approved("Maps", { kind: "heading" });
  const copy = entry("copy", { kind: "heading", text: "Maps" });
  const detail = entry("Built routing", { parent_id: copy.id });
  const { user } = setup([heading, copy, detail], {
    responses: {
      decisions: () => ({
        ...workspace(
          [heading, approved(detail.id, { parent_id: heading.id })],
          "saved",
        ),
        merged: { [copy.id]: heading.id },
      }),
    },
  });
  await user.click(
    await screen.findByRole("button", { name: "Approve all (2)" }),
  );
  expect(
    await screen.findByText(
      /Approved 1\. Merged 1 duplicate\. Kept existing wording and permissions\./,
    ),
  ).toBeTruthy();
  expect(screen.getAllByRole("article", { name: "Maps" })).toHaveLength(1);
  expect(screen.getByRole("article", { name: "Built routing" })).toBeTruthy();
});

it("protects unsaved edits and skips a heading with changed permissions and its details", async () => {
  const { user, calls } = setup([
    entry("Role", { kind: "heading" }),
    entry("Detail", { parent_id: "Role" }),
    entry("Skill", { category: "skill" }),
  ]);
  await screen.findByRole("button", { name: "Approve all (3)" });
  await user.click(block("Skill").getByRole("button", { name: "Edit" }));
  expect(button(/Approve all/).disabled).toBe(true);
  await user.click(button("Cancel edit"));
  await user.click(details("Role"));
  await user.selectOptions(block("Role").getByRole("combobox"), "private");
  await user.click(button("Approve all (1)"));
  expect(calls.find((c) => c.path === "decisions")?.body).toMatchObject({
    decisions: [{ id: "Skill", action: "approve", use: "resume" }],
  });
});

it("groups nested projects with their role in parent-first order, preserving private siblings and skipping changes in use", async () => {
  const { user, calls, props, view } = setup([
    entry("Built maps", { parent_id: "Maps", ai: true }),
    entry("Private scale", { parent_id: "Maps", use: "private", ai: true }),
    entry("Maps", {
      parent_id: "Engineer",
      kind: "heading",
      category: "project",
      ai: true,
    }),
    entry("Engineer", { kind: "heading", ai: true }),
    entry("Changed permission", { parent_id: "Engineer" }),
  ]);
  await screen.findByRole("button", { name: /Review next \(5\)/ });
  await user.click(button(/Review next/));
  expect(document.activeElement).toBe(
    screen.getByRole("article", { name: "Engineer" }),
  );
  for (const name of ["Changed permission", "Built maps", "Maps", "Engineer"])
    await user.click(details(name));
  await user.selectOptions(
    block("Changed permission").getByRole("combobox"),
    "private",
  );
  expect(screen.queryByText(/Approve unchanged/)).toBeNull();
  await user.click(select("Built maps"));
  expect(button("Approve selected (1)").disabled).toBe(true);
  await user.click(select("Maps"));
  await user.click(select("Engineer"));
  await user.click(button("Approve selected (3)"));
  expect(calls.find((c) => c.path === "decisions")?.body).toEqual({
    revision: "base",
    decisions: ["Engineer", "Maps", "Built maps"].map((id) => ({
      id,
      action: "approve",
      use: "resume",
    })),
  });
  await waitFor(() => expect(props.patch).toHaveBeenCalledWith({ claims: [] }));
  const data = { ...props.data, ...props.patch.mock.calls[0][0] };
  const loads = () => calls.filter((call) => call.path === "workspace");
  view.rerender(<MasterEditor {...props} data={data} />);
  expect(loads()).toHaveLength(1);
  view.rerender(<MasterEditor {...props} data={{ ...data, claims: [] }} />);
  await waitFor(() => expect(loads()).toHaveLength(2));
});

it("previews only verbatim résumé text and keeps unresolved or agent-supplied facts out of shortcuts", async () => {
  const { user, calls } = setup([
    entry("Original", { quote: "- Original" }),
    entry("Rewrite", { ai: true }),
    entry("Unclear dates", { status: "conflict", reason: "Which year?" }),
    entry("Report", {
      agent_report: true,
      source: "agent_report",
      use: "private",
      ai: true,
    }),
  ]);
  await user.click(
    await screen.findByRole("button", {
      name: /Approve unchanged text in this section \(1\)/,
    }),
  );
  expect(button("Approve selected (1)")).toBeTruthy();
  expect(calls.some((c) => c.path === "decisions")).toBe(false);
  await user.click(block("Unclear dates").getByRole("mark"));
  await user.click(details("Report"));
  expect(block("Unclear dates").getByText("Which year?")).toBeTruthy();
  expect(
    block("Unclear dates").queryByRole("button", { name: /Approve/ }),
  ).toBeNull();
  const report = block("Report");
  expect(
    report.queryByRole("checkbox", { name: /Select for approval/ }),
  ).toBeNull();
  expect(
    report.getByRole<HTMLButtonElement>("button", { name: "Keep private" })
      .disabled,
  ).toBe(true);
  await user.click(report.getByLabelText("I confirm this is my contribution"));
  await user.selectOptions(report.getByRole("combobox"), "resume");
  await user.click(report.getByRole("button", { name: "Approve for résumés" }));
  expect(calls.find((c) => c.path === "decisions")?.body).toEqual({
    revision: "base",
    decisions: [
      { id: "Report", action: "approve", use: "resume", attest: true },
    ],
  });
});

it("edits a disputed agent statement locally and requires confirmation of the exact new wording", async () => {
  const { user, calls, props } = setup(
    [
      entry("Owned product", {
        agent_report: true,
        status: "conflict",
        use: "local",
      }),
    ],
    { localOnly: true },
  );
  await user.click(await screen.findByRole("button", { name: "Resolve" }));
  await user.click(screen.getByLabelText("I confirm this is my contribution"));
  const field = screen.getByLabelText("Wording");
  await user.clear(field);
  await user.type(field, "Tested product");
  expect(button("Save as my correction").disabled).toBe(true);
  vi.spyOn(window, "confirm").mockReturnValue(false);
  await user.click(button("Add experience"));
  expect(props.onAdd).not.toHaveBeenCalled();
  await user.click(screen.getByLabelText("I confirm this is my contribution"));
  await user.click(button("Save as my correction"));
  expect(calls.find((c) => c.path === "decisions")?.body).toEqual({
    revision: "base",
    decisions: [
      {
        id: "Owned product",
        action: "edit",
        attest: true,
        use: "local",
        text: "Tested product",
        dates: null,
        context: "Lake",
      },
    ],
  });
});

it("preserves the full inherited project context when saving a correction", async () => {
  const context =
    "Transit · Maps · " + "Shared routing work. ".repeat(20).trim();
  const { user, calls } = setup([
    approved("Maps", { kind: "heading", category: "project", context }),
    entry("Detail", { parent_id: "Maps", category: "project", context }),
  ]);
  await screen.findByRole("article", { name: "Detail" });
  await user.click(block("Detail").getByRole("button", { name: "Edit" }));
  await user.click(button("Save as my correction"));
  expect(calls.find((c) => c.path === "decisions")?.body).toMatchObject({
    decisions: [{ id: "Detail", context }],
  });
});

it("reveals an oversized context and lets the owner correct it before saving", async () => {
  const { user, calls } = setup([entry("Maps", { context: "x".repeat(4001) })]);
  await user.click(await screen.findByRole("button", { name: "Edit" }));
  expect(screen.getByRole("alert").textContent).toContain("4000 characters");
  const field = screen.getByLabelText("Employer or context");
  expect(field.closest("details")?.open).toBe(true);
  expect(button("Save as my correction").disabled).toBe(true);
  await user.keyboard("{Control>}{Enter}{/Control}");
  expect(calls.some((c) => c.path === "decisions")).toBe(false);
  await user.clear(field);
  await user.type(field, "Transit");
  expect(field.closest("details")?.open).toBe(true);
  await user.click(button("Save as my correction"));
  expect(calls.find((c) => c.path === "decisions")?.body).toMatchObject({
    decisions: [{ context: "Transit", text: "Maps" }],
  });
});

it("keeps corrections across a stale revision and shows the latest changes before retrying", async () => {
  let old = true;
  const { user, calls } = setup([], {
    responses: {
      workspace: () =>
        old
          ? workspace([approved("Draft")])
          : workspace(
              [approved("Draft", { text: "Changed elsewhere" })],
              "new",
            ),
      decisions: () => {
        if (old) {
          old = false;
          return Response.json(
            { detail: "Another tab changed this." },
            { status: 409 },
          );
        }
        return workspace([], "updated");
      },
    },
  });
  await user.click(await screen.findByRole("button", { name: "Edit" }));
  await user.type(screen.getByLabelText("Wording"), " updated");
  await user.click(button("Save as my correction"));
  expect(
    (
      await screen.findByRole("article", { name: "Changed elsewhere" })
    ).querySelector(".master-diff")?.textContent,
  ).toContain("Changed elsewhere");
  expect(screen.getByDisplayValue("Draft updated")).toBeTruthy();
  expect(button("Save as my correction").disabled).toBe(true);
  await user.click(button("Continue from latest version"));
  await user.click(button("Save as my correction"));
  expect(
    calls.filter((c) => c.path === "decisions").at(-1)?.body,
  ).toMatchObject({ revision: "new" });
});

it("scopes paid requests to eligible project details, screens instructions and previews word changes without overwriting the original", async () => {
  const entries = [
    approved("Engineer", { kind: "heading" }),
    approved("Maps", {
      category: "project",
      kind: "heading",
      parent_id: "Engineer",
    }),
    approved("Built 3 maps", {
      parent_id: "Maps",
      history: ["Approved in May"],
    }),
    approved("City College", { category: "education" }),
    approved("Docker", { kind: "stack", parent_id: "Maps" }),
    approved("Summary", { kind: "summary", claim_id: null, parent_id: "Maps" }),
    approved("Other skill", { category: "skill" }),
    entry("Private", { use: "private", status: "private", parent_id: "Maps" }),
    entry("Pending", { parent_id: "Maps" }),
  ];
  const { user, calls, props } = setup(entries, {
    responses: {
      ask: () =>
        workspace(
          [
            ...entries,
            entry("Built 4 maps", {
              ai: true,
              previous: "Built 3 maps",
              claim_id: "Built 3 maps",
              action: "replace",
              parent_id: "Maps",
            }),
          ],
          "after",
        ),
    },
  });
  await screen.findByRole("article", { name: "Maps" });
  await user.click(details("Built 3 maps"));
  await user.click(
    await screen.findByRole("button", { name: "Strengthen this project" }),
  );
  expect(props.onStrengthen).toHaveBeenCalledWith("Maps");
  await user.click(block("Maps").getByRole("button", { name: "Add detail" }));
  expect(props.onAdd).toHaveBeenCalledWith("Maps");
  await user.click(block("Built 3 maps").getByText("Source and history"));
  expect(screen.getByText("Approved in May")).toBeTruthy();
  await user.click(button("Ask Deep"));
  await user.selectOptions(screen.getByLabelText("Ask Deep about"), "Maps");
  const instruction = screen.getByLabelText("What should Deep change?");
  await user.type(instruction, "me@example.com");
  expect(button("Request suggestions").disabled).toBe(true);
  await user.clear(instruction);
  await user.type(instruction, "Clarify the number");
  await user.click(button("Request suggestions"));
  expect(calls.find((c) => c.path === "ask")?.body).toEqual({
    revision: "base",
    ids: ["Built 3 maps"],
    instruction: "Clarify the number",
  });
  const changed = await screen.findByRole("article", { name: "Built 4 maps" });
  expect(within(changed).getByRole("mark").textContent).toBe("4");
  await user.click(within(changed).getByRole("mark"));
  expect(changed.querySelector("del")?.textContent).toBe("3");
  expect(changed.querySelector("ins")?.textContent).toBe("4");
  expect(block("Built 3 maps")).toBeTruthy();
  await user.click(within(changed).getByRole("button", { name: "Reject" }));
  expect(calls.find((c) => c.path === "decisions")?.body).toEqual({
    revision: "after",
    decisions: [{ id: "Built 4 maps", action: "reject", use: "resume" }],
  });
});

it("loads a fresh, authenticated file for each download and disables Ask Deep in local mode", async () => {
  const url = vi.fn(() => "blob:download");
  vi.stubGlobal(
    "URL",
    class extends URL {
      static createObjectURL = url;
      static revokeObjectURL = vi.fn();
    },
  );
  const names: string[] = [];
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    names.push(this.download);
  });
  const { user, calls } = setup([approved("Approved text"), entry("Draft")], {
    localOnly: true,
    responses: {
      "master.md": () =>
        new Response("Fresh", { headers: { "Content-Type": "text/markdown" } }),
      bundle: () =>
        new Response("archive", {
          headers: { "Content-Type": "application/zip" },
        }),
    },
  });
  await user.click(await screen.findByRole("button", { name: "Download" }));
  expect(screen.getByText(/1 omitted/)).toBeTruthy();
  expect(button("Ask Deep").disabled).toBe(true);
  vi.useFakeTimers();
  await act(async () => {
    fireEvent.click(button("Download approved master"));
  });
  await act(async () => {
    fireEvent.click(button("Download approved Markdown bundle"));
  });
  expect(
    calls
      .filter((c) => ["master.md", "bundle"].includes(c.path))
      .map((c) => c.method),
  ).toEqual(["GET", "GET"]);
  expect(url).toHaveBeenCalledTimes(2);
  expect(names).toEqual(["master-resume.md", "master-resume.zip"]);
  await vi.advanceTimersByTimeAsync(1000);
  expect(URL.revokeObjectURL).toHaveBeenCalledTimes(2);
});

it("pauses hidden sessions, resumes only on request, polls through completion and reloads the workspace", async () => {
  vi.useFakeTimers();
  let state = "failed";
  const { calls, view, props } = setup([], {
    active: false,
    responses: {
      sessions: () => [
        {
          id: "123",
          state,
          stage: "verify",
          can_resume: state === "failed",
          created_at: "2026-10-11",
        },
      ],
      "sessions/123/resume": () => {
        state = "running";
        return { state };
      },
      workspace: () =>
        workspace(state === "completed" ? [entry("Finished")] : []),
    },
  });
  expect(calls).toEqual([]);
  await act(async () => view.rerender(<MasterEditor {...props} active />));
  await act(async () => {
    fireEvent.click(button("Resume draft"));
  });
  expect(
    calls.some((c) => c.path === "sessions/123/resume" && c.method === "POST"),
  ).toBe(true);
  view.rerender(<MasterEditor {...props} />);
  const count = calls.length;
  await act(async () => vi.advanceTimersByTimeAsync(5000));
  expect(calls.length).toBe(count);
  await act(async () => view.rerender(<MasterEditor {...props} active />));
  state = "completed";
  await act(async () => vi.advanceTimersByTimeAsync(2500));
  expect(block("Finished")).toBeTruthy();
  const after = calls.length;
  await act(async () => vi.advanceTimersByTimeAsync(5000));
  expect(calls.length).toBe(after);
});

it("refreshes once if an older running draft finishes outside the history window", async () => {
  vi.useFakeTimers();
  let complete = false;
  const changed = vi.fn();
  window.addEventListener(usageEvent, changed);
  try {
    const { calls } = setup([], {
      responses: {
        sessions: () =>
          complete
            ? []
            : [
                {
                  id: "old",
                  state: "running",
                  stage: "write",
                  created_at: "2026-10-11",
                },
              ],
        workspace: () => workspace(complete ? [entry("Published")] : []),
      },
    });
    await act(async () => vi.advanceTimersByTimeAsync(100));
    complete = true;
    await act(async () => vi.advanceTimersByTimeAsync(5000));
    expect(block("Published")).toBeTruthy();
    expect(changed).toHaveBeenCalledTimes(1);
    expect(calls.filter((c) => c.path === "workspace")).toHaveLength(2);
  } finally {
    window.removeEventListener(usageEvent, changed);
  }
});

it("recovers independently from load errors and cancels the selected session", async () => {
  let fail = true,
    cancelled = false;
  const failure = () => Response.json({ detail: "Try later" }, { status: 503 });
  const { user, calls } = setup([], {
    responses: {
      sessions: () =>
        fail
          ? failure()
          : [
              {
                id: "abcd",
                state: cancelled ? "cancelled" : "running",
                stage: "writing",
                created_at: "2026-10-11",
              },
            ],
      workspace: () => (fail ? failure() : workspace([entry("Recovered")])),
      "sessions/abcd/cancel": () => {
        cancelled = true;
        return { state: "cancelled" };
      },
    },
  });
  await screen.findByText("Retry draft status");
  fail = false;
  await user.click(button("Reload résumé"));
  await user.click(button("Retry draft status"));
  expect(block("Recovered")).toBeTruthy();
  await user.click(button("Cancel draft"));
  await screen.findByText(/Draft history/);
  expect(
    calls.some((c) => c.path === "sessions/abcd/cancel" && c.method === "POST"),
  ).toBe(true);
});

it("keeps a removal separate from suspending its underlying fact", async () => {
  const fact = approved("Maintained queues");
  const removal = entry("Remove queues", {
    claim_id: fact.id,
    action: "remove",
    ai: true,
    previous: fact.text,
    source: "Deep",
  });
  const { user, calls } = setup([fact, removal], {
    responses: { decisions: () => workspace([fact], "current") },
  });
  await screen.findByRole("article", { name: "Remove queues" });
  await user.click(details("Remove queues"));
  const proposal = block("Remove queues");
  expect(proposal.queryByRole("checkbox")).toBeNull();
  expect(proposal.queryByRole("combobox")).toBeNull();
  expect(proposal.getByText(/underlying fact stays/)).toBeTruthy();
  await user.click(button("Approve removal"));
  await waitFor(() =>
    expect(document.activeElement).toBe(
      screen.getByRole("article", { name: fact.text }),
    ),
  );
  await user.click(details(fact.text));
  await user.click(screen.getByText("Source and history"));
  vi.spyOn(window, "confirm")
    .mockReturnValueOnce(false)
    .mockReturnValueOnce(true);
  await user.click(button("Dispute fact"));
  expect(calls.filter((c) => c.path === "decisions")).toHaveLength(1);
  await user.click(button("Dispute fact"));
  expect(
    calls.filter((c) => c.path === "decisions").map((c) => c.body),
  ).toEqual([
    {
      revision: "base",
      decisions: [{ id: removal.id, action: "approve", use: "resume" }],
    },
    {
      revision: "current",
      decisions: [{ id: fact.id, action: "dispute", use: "resume" }],
    },
  ]);
});

it("retains a custom scope and instruction after a provider error without sending again automatically", async () => {
  const { user, calls } = setup([approved("One"), approved("Two")], {
    responses: {
      ask: () =>
        Response.json({ detail: "Provider unavailable" }, { status: 503 }),
    },
  });
  await user.click(await screen.findByRole("button", { name: "Ask Deep" }));
  await user.selectOptions(screen.getByLabelText("Ask Deep about"), "custom");
  await user.click(screen.getByLabelText("Two · Lake"));
  await user.type(
    screen.getByLabelText("What should Deep change?"),
    "Make it shorter",
  );
  await user.click(button("Request suggestions"));
  expect((await screen.findByRole("alert")).textContent).toContain(
    "Provider unavailable",
  );
  expect(screen.getByDisplayValue("Make it shorter")).toBeTruthy();
  expect(calls.filter((c) => c.path === "ask")).toHaveLength(1);
  await user.click(button("Request suggestions"));
  expect(calls.filter((c) => c.path === "ask").map((c) => c.body)).toEqual(
    Array(2).fill({
      revision: "base",
      ids: ["Two"],
      instruction: "Make it shorter",
    }),
  );
});

it("shows a first draft against its source, keeps original facts visible and supports keyboard navigation", async () => {
  const { user } = setup([
    entry("Reviewed 12 invoices", {
      ai: true,
      quote: "Reviewed 10 invoices",
      facts: ["Reviewed 10 invoices"],
    }),
    approved("Reduced wait time", { facts: ["Cut wait by 5 minutes"] }),
  ]);
  const proposed = await screen.findByRole("article", {
    name: "Reviewed 12 invoices",
  });
  await user.click(details("Reduced wait time"));
  await user.click(within(proposed).getByRole("mark"));
  expect(proposed.querySelector("del")?.textContent).toBe("10");
  expect(proposed.querySelector("ins")?.textContent).toBe("12");
  expect(
    block("Reduced wait time").getByText("Cut wait by 5 minutes"),
  ).toBeTruthy();
  button(/Review next/).focus();
  await user.keyboard("{Enter}");
  expect(document.activeElement).toBe(proposed);
  await user.click(within(proposed).getByRole("button", { name: "Edit" }));
  expect(document.activeElement).toBe(screen.getByLabelText("Wording"));
  await user.keyboard("{Escape}");
  expect(document.activeElement).toBe(proposed);
});

it("renders approved Markdown separately and edits a line with the keyboard shortcut", async () => {
  const entries = [approved("Wrote docs"), entry("New draft")];
  const { user, calls } = setup(entries, {
    responses: {
      workspace: () => ({
        ...workspace(entries),
        markdown:
          "# Master résumé\n\n## Experience\n\n- Wrote docs\n\n![tracker](https://example.org/track)",
      }),
    },
  });
  await user.click(
    await screen.findByRole("button", { name: "Preview approved résumé" }),
  );
  // The Markdown renderer loads on demand on the first preview.
  const item = await screen.findByRole("listitem", {}, { timeout: 5000 });
  expect(item.textContent).toBe("Wrote docs");
  expect(screen.queryByText("New draft")).toBeNull();
  expect(screen.queryByRole("img")).toBeNull();
  await user.click(button("Back to editing"));
  await user.click(block("Wrote docs").getByText("Wrote docs"));
  expect(document.activeElement).toBe(screen.getByLabelText("Wording"));
  await user.keyboard("{End} for APIs{Control>}{Enter}{/Control}");
  await waitFor(() =>
    expect(calls.find((c) => c.path === "decisions")?.body).toMatchObject({
      decisions: [{ text: "Wrote docs for APIs" }],
    }),
  );
});

it("switches directly between sections without reopening untouched entries", async () => {
  const { user, calls } = setup([
    approved("Developer", { kind: "heading" }),
    approved("TypeScript", { category: "skill" }),
    entry("New project", { category: "project" }),
  ]);
  await user.click(
    await screen.findByText("Developer", { selector: ".master-copy" }),
  );
  await user.click(block("TypeScript").getByText("TypeScript"));
  expect(document.activeElement).toBe(screen.getByDisplayValue("TypeScript"));
  await user.click(block("New project").getByRole("button", { name: "Edit" }));
  expect(document.activeElement).toBe(screen.getByDisplayValue("New project"));
  await user.keyboard("{Escape}");
  expect(screen.queryByLabelText("Wording")).toBeNull();
  expect(calls.some((c) => c.path === "decisions")).toBe(false);
});

it("keeps unsaved corrections when switching back and forth and only saves the active edit", async () => {
  const first = approved("Built maps");
  const second = approved("Wrote docs");
  const { user, calls } = setup([first, second], {
    responses: {
      decisions: () =>
        workspace([first, approved("Wrote docs for APIs")], "next"),
    },
  });
  const confirm = vi.spyOn(window, "confirm");
  await user.click(await screen.findByText(first.text));
  await user.keyboard("{End} for transit");
  await user.click(block(second.text).getByRole("button", { name: "Edit" }));
  expect(block(first.text).getByText("Unsaved edit")).toBeTruthy();
  await user.keyboard("{End} for APIs");
  await user.click(block(first.text).getByText(first.text));
  expect(document.activeElement).toBe(
    screen.getByDisplayValue("Built maps for transit"),
  );
  await user.click(block(second.text).getByText(second.text));
  expect(document.activeElement).toBe(
    screen.getByDisplayValue("Wrote docs for APIs"),
  );
  expect(confirm).not.toHaveBeenCalled();
  expect(calls.some((c) => c.path === "decisions")).toBe(false);
  await user.click(button("Save as my correction"));
  await waitFor(() => expect(screen.queryByLabelText("Wording")).toBeNull());
  expect(block(first.text).getByText("Unsaved edit")).toBeTruthy();
  await user.click(block(first.text).getByRole("button", { name: "Edit" }));
  expect(
    await screen.findByDisplayValue("Built maps for transit"),
  ).toBeTruthy();
  expect(
    calls.filter((c) => c.path === "decisions").map((c) => c.body),
  ).toMatchObject([
    { decisions: [{ id: second.id, text: "Wrote docs for APIs" }] },
  ]);
  expect(button("Save as my correction").disabled).toBe(true);
  expect(button("Continue from latest version")).toBeTruthy();
});

it("leaves a removed entry closed until its unsaved text is requested", async () => {
  const { user } = setup([approved("Maps"), approved("Docs")]);
  await user.click(await screen.findByText("Maps"));
  await user.keyboard("{End} for transit");
  await user.click(block("Docs").getByRole("button", { name: "Edit" }));
  await user.click(button("Save as my correction"));
  const recover = await screen.findByRole("button", {
    name: /Recover unsaved edit · Maps/,
  });
  expect(screen.queryByLabelText("Wording")).toBeNull();
  await user.click(recover);
  expect(screen.getByDisplayValue("Maps for transit")).toBeTruthy();
  expect(button("Save as my correction").disabled).toBe(true);
});

it("marks just the proposed date when only the dates changed", async () => {
  const role = approved("Engineer", { kind: "heading", dates: "2020" });
  const { user } = setup([
    role,
    entry("new dates", {
      text: role.text,
      kind: "heading",
      dates: "2021",
      previous: role.text,
      claim_id: role.id,
      action: "replace",
      status: "conflict",
      reason: "Verify the year",
    }),
  ]);
  const mark = await screen.findByRole("mark");
  expect(mark.textContent).toBe("2021");
  await user.click(mark);
  expect(screen.getByText("Verify the year")).toBeTruthy();
});

it("groups decisions with the floating tools and replaces them with edit controls", async () => {
  const { user, calls } = setup([entry("Draft wording")]);
  const article = await screen.findByRole("article", { name: "Draft wording" });
  const tools = within(article).getByRole("group", { name: "Entry actions" });
  await user.click(
    within(tools).getByRole("button", { name: "Review suggestion" }),
  );
  for (const name of ["Approve for résumés", "Reject"])
    expect(within(tools).getByRole("button", { name })).toBeTruthy();
  await user.click(within(tools).getByRole("button", { name: "Edit" }));
  const editing = within(article).getByRole("group", { name: "Edit actions" });
  expect(
    within(editing).getByRole("button", { name: "Save as my correction" }),
  ).toBeTruthy();
  await user.click(
    within(editing).getByRole("button", { name: "Cancel edit" }),
  );
  expect(calls.some((c) => c.path === "decisions")).toBe(false);
  expect(document.activeElement).toBe(article);
});

it("cycles through independently approvable entries before children or blocked overviews", async () => {
  const heading = entry("Engineer", { kind: "heading" });
  const detail = entry("Built routing tools", { parent_id: heading.id });
  const skill = entry("TypeScript", { category: "skill" });
  const summary = entry("Overview", {
    kind: "summary",
    blocking_facts: [{ id: detail.id, reason: "Approve the detail first." }],
  });
  const { user, calls } = setup([
    summary,
    entry("Needs clarification", { status: "conflict" }),
    entry("Check contribution", { agent_report: true }),
    heading,
    detail,
    skill,
  ]);
  const next = await screen.findByRole("button", { name: /Review next/ });
  for (const name of [heading.id, skill.id, heading.id]) {
    await user.click(next);
    expect(document.activeElement).toBe(screen.getByRole("article", { name }));
  }
  expect(calls.some((call) => call.path === "decisions")).toBe(false);
});

it.each(["Review next", "Approve for résumés"])(
  "%s picks the first eligible entry in the current order, skipping blockers",
  async (action) => {
    const current = entry("Current");
    const blocked = entry("Blocked", {
      blocking_facts: [{ id: null, reason: "Missing source." }],
    });
    const next = entry("First available");
    const later = entry("Later");
    const saved = [approved(current.id), blocked, next, later];
    const manual = action === "Review next";
    const { user } = setup(manual ? saved : [current, blocked, later, next], {
      responses: { decisions: () => workspace(saved, "saved") },
    });
    await screen.findByRole("article", { name: current.text });
    if (!manual) await user.click(details(current.text));
    await user.click(button(manual ? /Review next/ : action));
    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByRole("article", { name: next.text }),
      ),
    );
    expect(details(blocked.text).getAttribute("aria-expanded")).toBe("false");
    await user.click(button(/Review next/));
    expect(document.activeElement).toBe(
      screen.getByRole("article", { name: later.text }),
    );
  },
);

it("skips the first blocked suggestion when saving a correction replaces its ID", async () => {
  const current = entry("Correct me");
  const blocked = entry("Overview", {
    kind: "summary",
    blocking_facts: [{ id: null, reason: "Missing source." }],
  });
  const next = entry("Available");
  const { user } = setup([blocked, current, next], {
    responses: {
      decisions: () =>
        workspace([blocked, approved("Corrected"), next], "saved"),
    },
  });
  await screen.findByRole("article", { name: current.text });
  await user.click(block(current.text).getByRole("button", { name: "Edit" }));
  await user.click(button("Save as my correction"));
  await waitFor(() =>
    expect(document.activeElement).toBe(
      screen.getByRole("article", { name: next.text }),
    ),
  );
});

it("continues from the approved heading to its newly available detail and wraps in reading order", async () => {
  const first = entry("Earlier entry");
  const role = entry("Engineer", { kind: "heading" });
  const detail = entry("Built maps", { parent_id: role.id });
  const skill = entry("SQL", { category: "skill" });
  const summary = entry("Overview", {
    kind: "summary",
    blocking_facts: [{ id: detail.id, reason: "Check the detail." }],
  });
  const savedRole = approved("saved-role", {
    kind: "heading",
    text: role.text,
  });
  const { user, calls } = setup([summary, first, role, detail, skill], {
    responses: {
      decisions: () =>
        workspace(
          [
            summary,
            first,
            savedRole,
            { ...detail, parent_id: savedRole.id },
            skill,
          ],
          "saved",
        ),
    },
  });
  await screen.findByRole("article", { name: role.text });
  await user.click(details(role.text));
  await user.click(button("Approve for résumés"));
  await waitFor(() =>
    expect(document.activeElement).toBe(
      screen.getByRole("article", { name: detail.text }),
    ),
  );
  expect(details(detail.text).getAttribute("aria-expanded")).toBe("true");
  expect(button("Approve for résumés").disabled).toBe(false);
  for (const name of [skill.text, first.text]) {
    await user.click(button(/Review next/));
    expect(document.activeElement).toBe(screen.getByRole("article", { name }));
  }
  expect(calls.filter((c) => c.path === "decisions")).toHaveLength(1);
});

it("opens the overview automatically when its last confirmation is approved", async () => {
  const fact = entry("Built routing tools", { agent_report: true });
  const summary = entry("Overview", {
    kind: "summary",
    blocking_facts: [{ id: fact.id, reason: "Confirm your contribution." }],
  });
  const { user } = setup([summary, fact], {
    responses: {
      decisions: () =>
        workspace(
          [{ ...summary, blocking_facts: undefined }, approved(fact.id)],
          "saved",
        ),
    },
  });
  const source = await screen.findByRole("article", { name: fact.id });
  const overview = screen.getByRole("article", { name: summary.id });
  source.scrollIntoView = vi.fn();
  overview.scrollIntoView = vi.fn();
  await user.click(button(/Review next/));
  expect(document.activeElement).toBe(source);
  expect(source.scrollIntoView).toHaveBeenCalledWith({ block: "start" });
  await user.click(details(fact.id));
  await user.click(screen.getByLabelText("I confirm this is my contribution"));
  await user.click(button("Approve for résumés"));
  await waitFor(() => expect(document.activeElement).toBe(overview));
  expect(overview.scrollIntoView).toHaveBeenCalledWith({ block: "start" });
  expect(details(summary.id).getAttribute("aria-expanded")).toBe("true");
});

it("continues through linked facts before returning to the unblocked overview", async () => {
  const first = entry("First fact");
  const second = entry("Second fact");
  const other = entry("Other work");
  const summary = entry("Overview", {
    kind: "summary",
    blocking_facts: [first, second].map(({ id }) => ({
      id,
      reason: "Review this fact.",
    })),
  });
  let step = 0;
  const { user } = setup([summary, first, other, second], {
    responses: {
      decisions: () => {
        step++;
        return workspace(
          [
            { ...summary, blocking_facts: summary.blocking_facts?.slice(step) },
            approved(first.id),
            other,
            step === 1 ? second : approved(second.id),
          ],
          String(step),
        );
      },
    },
  });
  await user.click(await screen.findByRole("link", { name: /First fact/ }));
  await user.click(button("Approve for résumés"));
  await waitFor(() =>
    expect(document.activeElement).toBe(
      screen.getByRole("article", { name: second.id }),
    ),
  );
  expect(
    block(second.id).getByRole("button", { name: "Back to overview" }),
  ).toBeTruthy();
  await user.click(button("Approve for résumés"));
  await waitFor(() =>
    expect(document.activeElement).toBe(
      screen.getByRole("article", { name: summary.id }),
    ),
  );
  expect(details(summary.id).getAttribute("aria-expanded")).toBe("true");
});

it("stops automatic review when only blockers remain until Review blockers is clicked", async () => {
  const fact = entry("Built maps");
  const summary = entry("Overview", {
    kind: "summary",
    blocking_facts: [{ id: null, reason: "Source unavailable." }],
  });
  const { user } = setup([summary, fact], {
    responses: {
      decisions: () => workspace([summary, approved(fact.id)], "saved"),
    },
  });
  await screen.findByRole("article", { name: fact.text });
  await user.click(details(fact.text));
  await user.click(button("Approve for résumés"));
  const blockers = await screen.findByRole("button", {
    name: "Review blockers (1)",
  });
  await waitFor(() =>
    expect(document.activeElement).toBe(
      document.getElementById("master-feedback"),
    ),
  );
  expect(details(summary.text).getAttribute("aria-expanded")).toBe("false");
  await user.click(blockers);
  expect(details(summary.text).getAttribute("aria-expanded")).toBe("true");
});

it("skips a still-blocked overview after approving a linked fact with an edit open", async () => {
  const fact = entry("Built maps");
  const next = entry("Reviewed routes");
  const other = approved("Wrote docs");
  const missing = { id: null, reason: "Source unavailable." };
  const summary = entry("Overview", {
    kind: "summary",
    blocking_facts: [{ id: fact.id, reason: "Approve this fact." }, missing],
  });
  const { user } = setup([summary, fact, next, other], {
    responses: {
      decisions: () =>
        workspace(
          [
            { ...summary, blocking_facts: [missing] },
            approved(fact.id),
            next,
            other,
          ],
          "saved",
        ),
    },
  });
  await user.click(await screen.findByText(other.text));
  await user.keyboard("{End} revised");
  await user.click(screen.getByRole("link", { name: /Built maps/ }));
  await user.click(button("Approve for résumés"));
  await waitFor(() =>
    expect(document.activeElement).toBe(
      screen.getByRole("article", { name: next.text }),
    ),
  );
  expect(details(next.text).getAttribute("aria-expanded")).toBe("true");
  expect(details(summary.text).getAttribute("aria-expanded")).toBe("false");
  expect(screen.getByDisplayValue("Wrote docs revised")).toBeTruthy();
});

it("shows the blocker list when no independent review is left", async () => {
  const fact = approved("Private work", { use: "private", status: "private" });
  const { user } = setup([
    entry("Overview", {
      kind: "summary",
      blocking_facts: [{ id: fact.id, reason: "Review permissions." }],
    }),
    fact,
  ]);
  await user.click(
    await screen.findByRole("button", { name: "Review blockers (1)" }),
  );
  expect(screen.queryByRole("button", { name: /Review next/ })).toBeNull();
  expect(document.activeElement).toBe(
    screen.getByRole("article", { name: "Overview" }),
  );
  expect(details("Overview").getAttribute("aria-expanded")).toBe("true");
  await user.click(screen.getByRole("link", { name: /Private work/ }));
  expect(document.activeElement).toBe(
    screen.getByRole("article", { name: fact.id }),
  );
});

it("tracks section navigation and returns to the focused line when escaping review", async () => {
  const { user, calls } = setup([
    approved("Engineer", { kind: "heading" }),
    entry("Delivered reports", { parent_id: "Engineer" }),
  ]);
  const outline = await screen.findByRole("navigation", {
    name: "Résumé sections",
  });
  const link = within(outline).getByRole("button", { name: /Engineer/ });
  await user.click(link);
  expect(link.getAttribute("aria-current")).toBe("location");
  expect(document.activeElement).toBe(
    screen.getByRole("article", { name: "Engineer" }),
  );
  await user.click(button(/Review next/));
  await user.keyboard("{Enter}");
  expect(details("Delivered reports").getAttribute("aria-expanded")).toBe(
    "true",
  );
  await user.tab();
  await user.keyboard("{Escape}");
  expect(details("Delivered reports").getAttribute("aria-expanded")).toBe(
    "false",
  );
  expect(document.activeElement).toBe(
    screen.getByRole("article", { name: "Delivered reports" }),
  );
  expect(calls.some((c) => c.path === "decisions")).toBe(false);
});

const overview = entry("overview", {
  text: "Professional software work began in March 2021.",
  kind: "summary",
  status: "conflict",
  reason: "Does this exclude the 2019 student role?",
  can_clarify: true,
  use: "private",
});

it("opens a small chat from the warning, remembers replies and only saves the accepted wording on confirmation", async () => {
  const first = { reply: "When did full-time work start?", wording: null };
  const second = {
    reply: "That distinguishes the two roles.",
    wording: "Full-time work began in March 2021 after a 2019 student role.",
  };
  const { user, calls } = setup([overview], {
    responses: {
      clarify: vi.fn().mockReturnValueOnce(first).mockReturnValueOnce(second),
    },
  });
  await user.click(await screen.findByRole("button", { name: "Resolve" }));
  const warning = screen.getByText(overview.reason!).closest(".warning")!;
  expect(warning.contains(button("Respond"))).toBe(true);
  expect(screen.queryByRole("dialog")).toBeNull();
  await user.click(button("Respond"));
  const reply = () =>
    screen.getByRole<HTMLTextAreaElement>("textbox", { name: "Reply to Deep" });
  expect(screen.getByRole("dialog", { name: "Chat with Deep" })).toBeTruthy();
  expect(document.activeElement).toBe(reply());
  expect(button("Send to Deep").disabled).toBe(true);
  await user.type(reply(), "Yes");
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(document.activeElement).toBe(button("Respond"));
  await user.click(button("Respond"));
  expect(reply().value).toBe("Yes");
  await user.keyboard("{Control>}{Enter}{/Control}");
  expect(await screen.findByText(first.reply)).toBeTruthy();
  expect(screen.queryByText("Use this wording")).toBeNull();
  await user.type(reply(), "March 2021");
  await user.click(button("Send to Deep"));
  await screen.findByText(second.wording);
  const base = { id: overview.id, revision: "base", wording: overview.text };
  expect(calls.filter((c) => c.path === "clarify").map((c) => c.body)).toEqual([
    { ...base, answer: "Yes", history: [] },
    { ...base, answer: "March 2021", history: [{ answer: "Yes", ...first }] },
  ]);
  const wording = screen.getByLabelText<HTMLTextAreaElement>("Wording");
  expect(wording.value).toBe(overview.text);
  await user.click(button("Use this wording"));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(wording.value).toBe(second.wording);
  expect(calls.some((c) => c.path === "decisions")).toBe(false);
  await user.click(button("Save as my correction"));
  expect(calls.find((c) => c.path === "decisions")?.body).toEqual({
    revision: "base",
    decisions: [
      {
        id: overview.id,
        action: "edit",
        use: "private",
        text: second.wording,
        attest: true,
        dates: null,
        context: "Lake",
      },
    ],
  });
});

it("keeps the answer for retry when responding from review and closes the popup on outside clicks", async () => {
  const { user } = setup([overview], {
    responses: {
      clarify: () =>
        Response.json({ detail: "Try again later." }, { status: 429 }),
    },
  });
  await user.click(await screen.findByRole("mark"));
  await user.click(button("Respond"));
  const field = screen.getByLabelText<HTMLTextAreaElement>("Reply to Deep");
  await user.type(field, "Student work");
  await user.click(button("Send to Deep"));
  expect(await screen.findByRole("alert")).toBeTruthy();
  expect(field.value).toBe("Student work");
  await user.click(screen.getByLabelText("Wording"));
  expect(screen.queryByRole("dialog")).toBeNull();
  await user.click(button("Respond"));
  expect(screen.getByText(/Model budget reached/)).toBeTruthy();
  await user.click(button("Close chat"));
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("keeps clarification local without a Deep connection", async () => {
  const { user } = setup([overview], { localOnly: true });
  await user.click(await screen.findByRole("button", { name: "Resolve" }));
  expect(screen.getByText(overview.reason!)).toBeTruthy();
  expect(screen.queryByText("Respond")).toBeNull();
});

it("links each blocker by ID, opens its review and returns to the overview as approvals clear", async () => {
  const first = entry("first", {
    text: "Built scheduling tools",
    context: "Transit",
  });
  const other = approved("other", { text: first.text, context: "Warehouse" });
  const summary = entry("Summary", {
    kind: "summary",
    derived: true,
    facts: ["Original wording", other.text],
    blocking_facts: [
      { id: first.id, reason: "Review and approve for résumés." },
    ],
  });
  const { user, calls } = setup([summary, other, first], {
    responses: {
      decisions: () =>
        workspace(
          [
            { ...summary, blocking_facts: undefined },
            other,
            approved("new fact"),
          ],
          "next",
        ),
    },
  });
  const source = await screen.findByRole("link", {
    name: /Built scheduling tools · Transit/,
  });
  expect(source.getAttribute("href")).toBe("#master-block-first");
  expect(screen.queryByRole("link", { name: /Warehouse/ })).toBeNull();
  await user.click(details("Summary"));
  const approve = () =>
    block("Summary").getByRole<HTMLButtonElement>("button", {
      name: "Approve for résumés",
    });
  expect(approve().disabled).toBe(true);
  expect(block("Summary").queryByRole("checkbox")).toBeNull();
  expect(button("Approve all (2)")).toBeTruthy();
  await user.click(source);
  const article = document.getElementById("master-block-first")!;
  expect(document.activeElement).toBe(article);
  expect(
    within(article)
      .getByRole("button", { name: "Review suggestion" })
      .getAttribute("aria-expanded"),
  ).toBe("true");
  await user.click(button("Back to overview"));
  expect(document.activeElement).toBe(
    screen.getByRole("article", { name: "Summary" }),
  );
  await user.click(source);
  expect(calls.some((c) => c.path === "decisions")).toBe(false);
  await user.click(
    within(article).getByRole("button", { name: "Approve for résumés" }),
  );
  await waitFor(() =>
    expect(document.activeElement).toBe(
      screen.getByRole("article", { name: "Summary" }),
    ),
  );
  expect(screen.queryByText(/Review before approval/)).toBeNull();
  expect(approve().disabled).toBe(false);
  await user.click(approve());
  expect(
    calls.filter((c) => c.path === "decisions").at(-1)?.body,
  ).toMatchObject({
    revision: "next",
    decisions: [{ id: summary.id, action: "approve" }],
  });
});

it("keeps the overview correction while reviewing a linked private fact and avoids invalid bulk approval", async () => {
  const fact = approved("Private work", { use: "private", status: "private" });
  const summary = entry("Overview", {
    kind: "summary",
    derived: true,
    blocking_facts: [
      { id: fact.id, reason: "Review permissions." },
      { id: null, reason: "Source unavailable." },
    ],
  });
  const { user, calls } = setup([summary, fact]);
  await screen.findByText("Review permissions.");
  expect(screen.getAllByRole("link")).toHaveLength(1);
  expect(screen.getByText("Source unavailable.")).toBeTruthy();
  expect(screen.queryByRole("button", { name: /Approve all/ })).toBeNull();
  await user.click(block("Overview").getByRole("button", { name: "Edit" }));
  await user.type(screen.getByLabelText("Wording"), " revised");
  expect(button("Save as my correction").disabled).toBe(true);
  await user.click(screen.getByRole("link", { name: /Private work/ }));
  await user.click(block("Private work").getByRole("button", { name: "Edit" }));
  expect(screen.getByLabelText("Allow use for").closest("details")?.open).toBe(
    true,
  );
  await user.click(button("Cancel edit"));
  expect(screen.queryByLabelText("Wording")).toBeNull();
  await user.click(block("Overview").getByRole("button", { name: "Edit" }));
  expect(screen.getByDisplayValue("Overview revised")).toBeTruthy();
  expect(calls.some((c) => c.path === "decisions")).toBe(false);
});

const developerRole = approved("Software Developer", {
  kind: "heading",
  dates: "September 2024 – Present",
});
const earlierProject = entry("Pricing tools", {
  kind: "heading",
  category: "project",
  parent_id: developerRole.id,
  context: "Lake · Pricing tools",
  dates: "March 2024 – Present",
});

it("lets the owner confirm an earlier project start individually without changing either date", async () => {
  const { user, calls } = setup([
    developerRole,
    earlierProject,
    entry("Pricing detail", { parent_id: earlierProject.id }),
  ]);
  await screen.findByRole("article", { name: earlierProject.id });
  expect(screen.queryByRole("button", { name: /Approve all/ })).toBeNull();
  await user.click(details(earlierProject.id));
  expect(
    screen.getByText(/March 2024.*before.*Software Developer.*September 2024/),
  ).toBeTruthy();
  const approve = button("Approve for résumés");
  expect(approve.disabled).toBe(true);
  expect(screen.queryByLabelText(/Select for approval/)).toBeNull();
  await user.click(
    screen.getByLabelText(/I started this work before taking the role/),
  );
  await user.click(approve);
  expect(calls.find((c) => c.path === "decisions")?.body).toEqual({
    revision: "base",
    decisions: [
      {
        id: earlierProject.id,
        action: "approve",
        use: "resume",
        confirm_early_start: true,
      },
    ],
  });
});

it("asks again after editing a confirmed project date and never overrides a reversed range", async () => {
  const { user, calls } = setup([
    developerRole,
    approved(earlierProject.id, {
      ...earlierProject,
      status: "approved",
      claim_id: earlierProject.id,
      early_start_confirmed: true,
    }),
  ]);
  await screen.findByRole("article", { name: earlierProject.id });
  await user.click(
    block(earlierProject.id).getByRole("button", { name: "Edit" }),
  );
  const save = button("Save as my correction");
  expect(save.disabled).toBe(false);
  const dates = screen.getByLabelText("Dates (optional)");
  const check = /I started this work before taking the role/;
  expect(screen.queryByLabelText(check)).toBeNull();
  fireEvent.change(dates, { target: { value: "2024-02 – Present" } });
  expect(save.disabled).toBe(true);
  await user.click(screen.getByLabelText(check));
  expect(save.disabled).toBe(false);
  fireEvent.change(dates, { target: { value: "2024-02 – 2023-12" } });
  expect(screen.queryByLabelText(check)).toBeNull();
  expect(save.disabled).toBe(true);
  fireEvent.change(dates, { target: { value: "June 2024 – Present" } });
  expect(save.disabled).toBe(true);
  await user.click(screen.getByLabelText(check));
  await user.click(save);
  expect(calls.find((c) => c.path === "decisions")?.body).toMatchObject({
    decisions: [
      {
        id: earlierProject.id,
        action: "edit",
        dates: "June 2024 – Present",
        confirm_early_start: true,
      },
    ],
  });
});
