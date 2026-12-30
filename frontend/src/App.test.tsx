import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  cleanup,
  configure,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "./App";
import { unlock, usageChanged, type Job } from "./api";

// Cold imports of lazy workspace panels also run through Vite in these tests.
configure({ asyncUtilTimeout: 5000 });

const claim = {
  id: "C1",
  claim_text: "Built APIs",
  category: "project",
  employer_or_context: "Lake",
  verified_by_user: true,
};
const preview = {
  source_doc_id: "doc",
  filename: "Example",
  redacted_text: "Built APIs",
  redacted_sha256: "hash",
  warnings: [],
  contact_header: { full_name: "Alex", emails: [] },
};
const resume = {
  id: "variant",
  version_num: 1,
  kind: "export",
  job_id: "j",
  profile_version: 1,
  rendered_html: "<h1>Resume</h1>",
  rendered_markdown: "# Resume",
  gap_flags_json: ["Rust unavailable"],
  tailoring_plan_json: { selected_claim_ids: ["C1"] },
  validation_report_json: {
    choices: [
      { id: "C1", originals: [claim], group: "lake", supports: ["lake"] },
      {
        id: "C2",
        group: "lake",
        supports: ["lake"],
        originals: [{ ...claim, id: "C2", claim_text: "Tested APIs" }],
      },
    ],
  },
};
const usage = {
  daily_requests: 1,
  max_daily_requests: 4,
  daily_tokens: 500,
  max_daily_tokens: 2000,
  daily_cost_usd: "0.1",
  daily_usd_cap: "2",
  monthly_cost_usd: "1",
  monthly_usd_cap: "25",
  recent_runs: [],
};
const profile = {
  version: 1,
  preferences: {
    target_roles: [],
    target_locations: [],
    work_modes: ["hybrid"],
    blocked_companies: [],
    blocked_terms: [],
    dealbreakers: [],
  },
  expanded_roles: {},
  skill_aliases: {},
};
const data: Record<string, unknown> = {
  "/healthz": { status: "ok", database: "ok" },
  "/me": { auth_mode: "trusted_network" },
  "/me/summary": { claims: 0, unconfirmed: 0, has_criteria: false },
  "/connection": { ready: true },
  "/profile/locations": ["Toronto, ON", "Waterloo, ON"],
  "/profile": profile,
  "/ops/llm-usage": usage,
  "/intake/documents": [],
  "/experience/sessions": [],
  "/experience/workspace": {
    revision: "one",
    blocks: [],
    approved: 0,
    pending: 0,
    markdown: "",
  },
  "/experience/preview": {
    provider: "Deep provider",
    authorization: "review",
    calls: 3,
    characters: 10,
    sources: [{ name: "Example", text: "Built APIs", withheld: false }],
    warnings: [],
  },
  "/claims": [],
  "/jobs": [],
  "/jobs/agenda": [],
  "/jobs/j/builds/latest": { build: null },
  "/intake/scrub-preview": preview,
  "/intake/documents/doc/redaction": {
    ...preview,
    redacted_text: "Built APIs.",
    redacted_sha256: "edited",
  },
  "/intake/extractions": { id: "run" },
  "/intake/extractions/run": { pending: false },
  "/claims/C1/verify": claim,
  "/master": { state: "ready", automatic: false },
  "/jobs/j/variants": [],
  "/jobs/j/tailor": resume,
  "/variants/variant/render": {
    ...resume,
    id: "export",
    kind: "export",
    rendered_html: "<h1>Resume</h1>",
    rendered_markdown: "# Resume",
  },
};
const calls: {
  path: string;
  method?: string;
  signal?: AbortSignal | null;
  keepalive?: boolean;
  body?: Record<string, unknown>;
  headers: Headers;
}[] = [];
let responses: Record<string, unknown>;
const button = (name: string | RegExp) =>
  screen.findByRole<HTMLButtonElement>("button", { name });
const link = (name: string) => screen.findByRole("link", { name });
beforeEach(() => {
  history.replaceState(null, "", "/experience");
  responses = { ...data };
  vi.stubGlobal("scrollTo", vi.fn());
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit) => {
      const path = url.slice(4);
      calls.push({
        path,
        method: init.method,
        signal: init.signal,
        keepalive: init.keepalive,
        body: init.body ? JSON.parse(String(init.body)) : undefined,
        headers: new Headers(init.headers),
      });
      if (path.startsWith("/jobs/page?") && !responses[path]) {
        const params = new URLSearchParams(path.split("?")[1]);
        const offset = Number(params.get("offset"));
        const limit = Number(params.get("limit"));
        const jobs = responses["/jobs"] as Job[];
        const active = (job: Job) =>
          (job.application_state ?? "in_progress") === "in_progress";
        const items = jobs.filter(
          (job) => active(job) === (params.get("view") === "in_progress"),
        );
        return Response.json({
          items: items.slice(offset, offset + limit),
          total: items.length,
          in_progress: jobs.filter(active).length,
        });
      }
      const res =
        await responses[
          path.startsWith("/ops/llm-usage?") ? "/ops/llm-usage" : path
        ];
      if (res instanceof Response) return res.clone();
      return Response.json(res ?? { detail: "Unexpected endpoint" }, {
        status: res ? 200 : 404,
      });
    }),
  );
});
afterEach(() => {
  cleanup();
  history.replaceState(null, "", "/");
  unlock("");
  calls.length = 0;
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("Experience", () => {
  it("requires explicit confirmation and returns to a clean upload after reset", async () => {
    responses["/claims"] = [claim];
    responses["/intake/documents"] = [preview];
    responses["/experience/reset"] = { ...profile, version: 2 };
    const user = userEvent.setup();
    render(<App />);
    await screen.findByText("1 confirmed detail");
    await user.click(await link("Settings"));
    await user.click(await button("Models & system"));
    await user.click(await button("Delete all experience"));
    const confirm = "Permanently delete all experience";
    await user.type(screen.getByLabelText("Type DELETE to confirm"), "delete");
    expect((await button(confirm)).disabled).toBe(true);
    await user.click(await button("Cancel"));
    expect(calls.some((c) => c.path === "/experience/reset")).toBe(false);
    await user.click(await button("Delete all experience"));
    await user.type(screen.getByLabelText("Type DELETE to confirm"), "DELETE");
    await user.click(await button(confirm));
    await button("Yes, use my résumé");
    expect(location.pathname).toBe("/experience/import");
    expect(screen.queryByLabelText("Saved résumés and entries")).toBeNull();
    expect(calls.filter((c) => c.path === "/experience/reset")).toEqual([
      expect.objectContaining({
        method: "POST",
        body: { confirmation: "DELETE" },
      }),
    ]);
  });

  it("focuses adjacent role options on selected target roles", async () => {
    const user = userEvent.setup();
    render(<App />);
    await user.click(await button("Job Preferences"));
    const targets = await screen.findByRole("combobox", {
      name: "Target roles",
    });
    const adjacent = screen.getByRole("combobox", { name: "Adjacent roles" });

    await user.click(adjacent);
    expect(
      screen.queryByRole("option", { name: "Registered Nurse" }),
    ).toBeNull();

    await user.type(targets, "Software Developer{Enter}");
    await user.click(adjacent);
    expect(
      screen.getByRole("option", { name: "Software Engineer" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("option", { name: "Full-Stack Developer" }),
    ).toBeTruthy();
    expect(
      screen.queryByRole("option", { name: "Registered Nurse" }),
    ).toBeNull();
    expect(
      screen.queryByRole("option", { name: "Software Developer" }),
    ).toBeNull();

    await user.type(adjacent, "nurse");
    expect(
      screen.queryByRole("option", { name: "Registered Nurse" }),
    ).toBeNull();
    await user.clear(adjacent);

    await user.type(adjacent, "sre{ArrowDown}{Enter}");
    await user.click(await button(/Save & continue/));
    expect(
      calls.find((c) => c.path === "/profile" && c.body)?.body,
    ).toMatchObject({
      preferences: { target_roles: ["Software Developer"] },
      expanded_roles: {
        adjacent: ["Site Reliability Engineer"],
      },
    });
  });

  it("finds roles outside tech and offers adjacent choices from both targets", async () => {
    const user = userEvent.setup();
    render(<App />);
    await user.click(await button("Job Preferences"));
    const roles = await screen.findByRole("combobox", { name: "Target roles" });
    await user.click(roles);
    expect(screen.getByRole("option", { name: "Electrician" })).toBeTruthy();
    await user.type(roles, "registered nur{ArrowDown}{Enter}");
    await user.type(roles, "electrician{Enter}");
    await user.click(await button("Registered Practical Nurse"));
    await user.click(await button("Industrial Electrician"));
    await user.click(await button(/Save & continue/));
    expect(
      calls.find((c) => c.path === "/profile" && c.body)?.body,
    ).toMatchObject({
      preferences: { target_roles: ["Registered Nurse", "Electrician"] },
      expanded_roles: {
        adjacent: ["Registered Practical Nurse", "Industrial Electrician"],
      },
    });
  });

  it("matches coordinates on-device only after a click and saves just the town", async () => {
    const user = userEvent.setup();
    const position = vi.fn((success) =>
      success({
        coords: { latitude: 43.656123, longitude: -79.387456, accuracy: 10 },
      }),
    );
    vi.stubGlobal("isSecureContext", true);
    vi.stubGlobal(
      "navigator",
      Object.assign(Object.create(window.navigator), {
        geolocation: { getCurrentPosition: position },
      }),
    );
    responses["/profile/locations/centres"] = {
      "Waterloo, ON": [43.46, -80.52],
      "Toronto, ON": [43.65, -79.38],
    };
    render(<App />);
    await user.click(await button("Job Preferences"));
    const locate = await button("Use my location");
    expect(position).not.toHaveBeenCalled();
    await user.click(locate);
    await screen.findByText(/Nearest listed city/);
    await user.click(await button(/Save & continue/));
    expect(
      calls.find((c) => c.path === "/profile" && c.body)?.body,
    ).toMatchObject({ preferences: { hometown: "Toronto, ON" } });
    expect(JSON.stringify(calls)).not.toContain("43.656123");
  });

  it("offers preferred cities on HTTP without requesting device location", async () => {
    vi.stubGlobal("isSecureContext", false);
    responses["/profile"] = {
      ...profile,
      preferences: {
        ...profile.preferences,
        target_locations: ["Waterloo, ON"],
      },
    };
    const user = userEvent.setup();
    render(<App />);
    await user.click(await button("Job Preferences"));
    await user.click(await button("Use my location"));
    await screen.findByText(/needs HTTPS/);
    await user.click(await button("Use Waterloo, ON"));
    expect(screen.getByLabelText<HTMLInputElement>("Hometown").value).toBe(
      "Waterloo, ON",
    );
    expect(calls.some((c) => c.path.includes("centres"))).toBe(false);
  });

  it("opens the editor directly when a returning user has only a pending session", async () => {
    responses["/experience/sessions"] = [
      {
        id: "draft",
        state: "running",
        stage: "extract",
        created_at: "2026-12-24",
        can_resume: false,
      },
    ];
    render(<App />);
    await screen.findByRole("heading", { name: "Master résumé" });
    expect(await screen.findByText(/Draft running/)).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: "Yes, use my résumé" }),
    ).toBeNull();
  });
  it("reconnects to an active extraction from Usage and refreshes drafts without redirecting", async () => {
    const user = userEvent.setup();
    history.replaceState(null, "", "/ops");
    responses["/me"] = {
      auth_mode: "trusted_network",
      active_extraction_id: "run",
    };
    responses["/intake/extractions/run"] = { pending: true };
    render(<App />);
    await waitFor(() =>
      expect(calls.some((c) => c.path === "/intake/extractions/run")).toBe(
        true,
      ),
    );
    responses["/claims"] = [{ ...claim, verified_by_user: false }];
    responses["/intake/extractions/run"] = { pending: false };
    fireEvent(window, new Event("online"));
    const review = await screen.findByRole(
      "button",
      { name: "Review experience" },
      { timeout: 3500 },
    );
    expect(location.pathname).toBe("/usage");
    expect(calls.some((c) => c.path === "/intake/extractions")).toBe(false);
    await user.click(review);
    await screen.findByText("Built APIs");
  });
  it("retries a gateway timeout on progress without submitting the resume again", async () => {
    const user = userEvent.setup();
    let polls = 0;
    responses["/me"] = {
      auth_mode: "trusted_network",
      active_extraction_id: "run",
    };
    Object.defineProperty(responses, "/intake/extractions/run", {
      get: () =>
        ++polls === 1
          ? new Response("Gateway timeout", { status: 504 })
          : { pending: false },
    });
    render(<App />);
    await user.click(
      await screen.findByRole(
        "button",
        { name: "Review experience" },
        { timeout: 3500 },
      ),
    );
    expect(polls).toBe(2);
    expect(calls.filter((c) => c.path === "/intake/extractions")).toHaveLength(
      0,
    );
  });

  it("keeps a failed draft editable and offers local saving without sending it to Deep again", async () => {
    const user = userEvent.setup();
    render(<App />);
    await user.click(await button("No, start from scratch"));
    await user.type(screen.getByLabelText("Experience notes"), "Built APIs");
    await user.click(await button("Preview redactions"));
    await user.click(await button("Skip for now"));
    responses["/experience/sessions"] = Response.json(
      { detail: "Deep changed." },
      { status: 409 },
    );
    await user.click(await button("Create my draft"));
    await screen.findByText(/Deep changed/);
    expect(screen.getByDisplayValue("Built APIs")).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: "Create my draft" }),
    ).toBeNull();
    responses["/experience/sessions"] = [];
    await user.click(await button("Save locally"));
    await button("Continue with Deep");
    expect(
      calls
        .filter((c) => c.path === "/experience/sessions" && c.body)
        .map((c) => c.body?.local),
    ).toEqual([false, true]);
  });
  it("groups claims and reveals old duplicate drafts without changing verification", async () => {
    const user = userEvent.setup();
    const grouped = {
      ...claim,
      review_key: "same",
      review_group: "Clinic — Scheduling",
    };
    responses["/claims"] = [
      { ...grouped, id: "copy", verified_by_user: false },
      grouped,
      {
        ...grouped,
        id: "new",
        review_key: "different",
        claim_text: "Trained two staff",
        verified_by_user: false,
      },
    ];
    render(<App />);
    await screen.findByText("Clinic — Scheduling");
    expect(screen.getAllByText("Built APIs")).toHaveLength(1);
    await user.click(screen.getByLabelText(/Show duplicate details/));
    expect(screen.getAllByText("Built APIs")).toHaveLength(2);
    expect(screen.getByText("Duplicate detail")).toBeTruthy();
    expect(calls.some((c) => c.path.includes("verify"))).toBe(false);
  });
  it("saves a standalone project for local review through a single Add action", async () => {
    const user = userEvent.setup();
    responses["/claims"] = [claim];
    render(<App />);
    await user.click(await button("Add experience"));
    await user.selectOptions(
      screen.getByLabelText(/What are you adding/),
      "project",
    );
    await user.type(
      screen.getByRole("textbox", { name: "Experience or skill" }),
      "# Wayfinding{Enter}Mapped routes",
    );
    await user.click(await button("Preview redactions"));
    await user.click(await button("Save locally"));
    await screen.findByRole("heading", { name: "Master résumé" });
    expect(
      calls.find((c) => c.path === "/experience/sessions" && c.body)?.body,
    ).toEqual({
      destination: "project",
      local: true,
      notes: [],
      source_doc_id: "doc",
      redacted_sha256: "hash",
      authorization: "review",
    });
    expect(calls.some((c) => c.path === "/intake/extractions")).toBe(false);
    await user.click(await button("Continue with Deep"));
    expect(screen.getByLabelText("Redacted text")).toBeTruthy();
    expect(
      calls.filter((c) => c.path === "/experience/sessions" && c.body),
    ).toHaveLength(1);
  });
  describe("claim deletion dialog", () => {
    beforeEach(() => {
      // jsdom lacks the native dialog methods.
      HTMLDialogElement.prototype.showModal = function () {
        this.open = true;
      };
      HTMLDialogElement.prototype.close = function () {
        this.open = false;
      };
      responses["/claims/delete-bulk"] = new Response(null, { status: 204 });
    });
    afterEach(() => {
      Reflect.deleteProperty(HTMLDialogElement.prototype, "showModal");
      Reflect.deleteProperty(HTMLDialogElement.prototype, "close");
    });
    it("cancels group deletion and deletes only visible drafts after confirmation", async () => {
      const user = userEvent.setup();
      responses["/claims"] = [
        claim,
        {
          ...claim,
          id: "D",
          claim_text: "New fact",
          updated_at: "2026-01-01",
          verified_by_user: false,
        },
      ];
      render(<App />);
      await user.click(
        await screen.findByText("Sources, permissions and existing claims"),
      );
      await user.click(await button("Delete group (2)"));
      const modal = within(
        screen.getByRole("dialog", { name: "Delete 2 details?" }),
      );
      expect(modal.getByText("Lake")).toBeTruthy();
      expect(modal.getByText(/1 confirmed · 1 needs review/)).toBeTruthy();
      expect(modal.getByText(/export drafts/)).toBeTruthy();
      const cancel = modal.getByRole("button", { name: "Cancel" });
      expect(document.activeElement).toBe(cancel);
      await user.click(cancel);
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(calls.some((c) => c.path.endsWith("delete-bulk"))).toBe(false);
      await user.click(screen.getByLabelText(/Needs review/));
      await user.click(await button("Delete group (1)"));
      const filtered = within(screen.getByRole("dialog"));
      expect(filtered.queryByText("Built APIs")).toBeNull();
      expect(filtered.getByText("New fact")).toBeTruthy();
      await user.click(
        filtered.getByRole("button", { name: "Delete 1 detail" }),
      );
      await waitFor(() => expect(screen.queryByText("New fact")).toBeNull());
      expect(
        calls.find((c) => c.path.endsWith("delete-bulk"))?.body?.claim_ids,
      ).toEqual(["D"]);
      await user.click(screen.getByLabelText(/Needs review/));
      expect(screen.getByText("Built APIs")).toBeTruthy();
    });
    it("dismisses on dialog cancel and confirms a single confirmed detail", async () => {
      const user = userEvent.setup();
      responses["/claims"] = [{ ...claim, updated_at: "2026-01-01" }];
      render(<App />);
      await user.click(
        await screen.findByText("Sources, permissions and existing claims"),
      );
      await user.click(await button("Delete Built APIs"));
      fireEvent(screen.getByRole("dialog"), new Event("cancel"));
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(calls.some((c) => c.path.endsWith("delete-bulk"))).toBe(false);
      await user.click(await button("Delete Built APIs"));
      const modal = within(screen.getByRole("dialog"));
      expect(modal.getByText("Built APIs")).toBeTruthy();
      await user.click(modal.getByRole("button", { name: "Delete 1 detail" }));
      await waitFor(() => expect(screen.queryByText("Built APIs")).toBeNull());
      expect(
        calls.filter((c) => c.path.endsWith("delete-bulk")).map((c) => c.body),
      ).toEqual([{ claim_ids: ["C1"], updated_at: { C1: "2026-01-01" } }]);
    });
  });
  it("reviews only the saved redaction, resets consent on Back and submits its new scope once", async () => {
    const user = userEvent.setup();
    render(<App />);
    await user.click(await button("Yes, use my résumé"));
    await user.type(screen.getByLabelText("Full name"), "Alex");
    await user.type(screen.getByLabelText("Resume text"), "Alex built APIs");
    await user.click(await button("Preview redactions"));
    await user.click(await button("Skip for now"));
    await screen.findByText(/Deep provider/);
    expect(calls.some((c) => c.path === "/experience/sessions" && c.body)).toBe(
      false,
    );
    await user.click(await button("Back"));
    await user.type(screen.getByLabelText("Redacted text"), ".");
    expect(
      screen.queryByRole("button", { name: "Create my draft" }),
    ).toBeNull();
    responses["/experience/preview"] = {
      ...(data["/experience/preview"] as object),
      authorization: "second",
      provider: "New provider",
    };
    await user.click(await button("Skip for now"));
    await screen.findByText(/New provider/);
    await user.click(await button("Create my draft"));
    await screen.findByRole("heading", { name: "Master résumé" });
    expect(location.pathname).toBe("/experience/skills");
    expect(
      calls
        .filter((c) => c.path === "/experience/sessions" && c.body)
        .map((c) => c.body),
    ).toEqual([
      {
        authorization: "second",
        destination: "multiple",
        notes: [],
        source_doc_id: "doc",
        redacted_sha256: "edited",
        local: false,
      },
    ]);
    expect(
      calls
        .filter((c) => c.path.startsWith("/intake/") && c.body)
        .map((c) => c.path),
    ).toEqual(["/intake/scrub-preview", "/intake/documents/doc/redaction"]);
  });
  it("unlocks with a memory-only header and clears access on lock", async () => {
    responses["/me"] = Response.json(
      { detail: "Unauthorized" },
      { status: 401 },
    );
    const user = userEvent.setup();
    render(<App />);
    await user.type(await screen.findByLabelText("Passcode"), "synthetic");
    responses["/me"] = { auth_mode: "passcode" };
    await user.click(await button("Unlock"));
    await user.click(await button("Lock"));
    expect(
      calls
        .find((c) => c.path === "/me/summary")
        ?.headers.get("X-Shortlist-Passcode"),
    ).toBe("synthetic");
    expect(screen.queryByText("Search preferences")).toBeNull();
  });
});
describe("Resume assembly", () => {
  async function start(action = "Build resume") {
    responses["/claims"] = [claim];
    responses["/jobs"] = [
      {
        id: "j",
        title: "Developer",
        company: "Lab",
        score: { final_score: 75 },
      },
    ];
    const user = userEvent.setup();
    render(<App />);
    responses["/jobs/j"] = {
      id: "j",
      title: "Developer",
      company: "Lab",
      score: {
        final_score: 75,
        breakdown_json: { filter_reasons: [], unknowns: [] },
      },
      extracted_json: {},
    };
    expect(screen.queryByRole("button", { name: "Tailor" })).toBeNull();
    await user.click(await link("Shortlist"));
    await user.click(await button(/In progress/));
    await user.click(await button(/Developer/));
    await button(action);
    expect(screen.queryByRole("checkbox", { name: /Full draft/ })).toBeNull();
    expect(screen.getByText(/Deep uses all résumé-approved/)).toBeTruthy();
    await user.click(await button(action));
    return user;
  }
  it.each(["v4", "v5", "v6", "v7", "v8", "v9", "v10", "v11", "v12", "v13"])(
    "opens, downloads, resets and revises a saved %s export without generating",
    async (prompt_version) => {
      const fullDraft = ["v10", "v11", "v12", "v13"].includes(prompt_version);
      const moved = prompt_version === "v9";
      const edits = fullDraft || moved;
      const selected_claim_ids = edits ? ["C1", "C2", "C3", "C4"] : ["C1"];
      const saved = {
        ...resume,
        prompt_version,
        tailoring_plan_json: { selected_claim_ids, prompt_version },
        validation_report_json: {
          contact_source_doc_id: "doc",
          choices: [
            ...resume.validation_report_json.choices,
            {
              id: "C3",
              group: "lake",
              supports: ["lake"],
              originals: [{ ...claim, id: "C3", claim_text: "Shipped APIs" }],
            },
            {
              id: "C4",
              group: "skills",
              supports: [],
              originals: [
                {
                  ...claim,
                  category: "skill",
                  id: "C4",
                  claim_text: "Python, Go",
                },
              ],
            },
          ],
          ...(edits && {
            summary_source: moved ? "C3" : null,
            suggestions: [
              {
                kind: "bullet",
                source_ids: ["C1", "C2"],
                text: "Built and tested APIs.",
              },
              { kind: "summary", source_ids: ["C3"], text: "Shipped APIs." },
              { kind: "bullet", source_ids: ["C4"], text: "Python" },
            ],
            reviewed_indices: fullDraft ? [0, 1, 2] : [0],
            automatic_suggestions: [0, 1, 2],
          }),
        },
      };
      responses["/intake/documents"] = [
        { ...preview, has_contact: true, confirmed_at: "today" },
      ];
      responses["/jobs/j/variants"] = [saved];
      responses["/variants/variant"] = saved;
      history.replaceState(null, "", "/jobs/j/tailor");
      responses["/claims"] = [claim];
      responses["/jobs/j"] = {
        id: "j",
        title: "Developer",
        company: "Lab",
        score: {},
      };
      const user = userEvent.setup();
      render(<App />);
      const frame = await screen.findByTitle("ATS resume preview");
      expect(frame.getAttribute("srcdoc")).toContain(resume.rendered_html);
      expect(!!screen.queryByText(/Full draft · Profile/)).toBe(fullDraft);
      const download = vi
        .spyOn(HTMLAnchorElement.prototype, "click")
        .mockImplementation(() => {});
      const url = vi.fn(() => "blob:test");
      vi.stubGlobal(
        "URL",
        class extends URL {
          static createObjectURL = url;
          static revokeObjectURL = vi.fn();
        },
      );
      vi.useFakeTimers();
      try {
        fireEvent.click(
          screen.getByRole("button", { name: "Download Markdown" }),
        );
        vi.advanceTimersByTime(5000);
        expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:test");
      } finally {
        vi.useRealTimers();
      }
      expect(download).toHaveBeenCalledOnce();
      expect(url).toHaveBeenCalledOnce();
      if (edits) {
        expect(screen.getByText("Combined bullet")).toBeTruthy();
        expect(screen.getByText("Compact skills")).toBeTruthy();
        expect(screen.getAllByText(/Checked by the model/)).toHaveLength(
          fullDraft ? 3 : 1,
        );
        if (moved)
          expect(screen.getByText(/Shown in the summary/)).toBeTruthy();
        const automatic = () =>
          screen.getAllByLabelText<HTMLInputElement>("Keep automatic edit");
        expect(automatic().every((edit) => edit.checked)).toBe(true);
        expect((await button("Save new version")).disabled).toBe(true);
        await user.click(automatic()[1]);
        await user.click(await button("Reset selection"));
        const summary = automatic()[1];
        expect(summary.checked).toBe(true);
        await user.click(summary);
      } else {
        await user.click(screen.getByText(/Review selection ·/));
        await user.click(screen.getByLabelText("Tested APIs"));
        await user.click(await button("Reset selection"));
        expect(
          screen.getByLabelText<HTMLInputElement>("Tested APIs").checked,
        ).toBe(false);
        await user.click(screen.getByLabelText("Tested APIs"));
      }
      await user.click(await button("Save new version"));
      expect(calls.filter((c) => c.body).map((c) => [c.path, c.body])).toEqual([
        [
          "/variants/variant/render",
          {
            selected_claim_ids: edits ? selected_claim_ids : ["C1", "C2"],
            contact_source_doc_id: "doc",
            ...(edits && { approved_suggestions: [0, 2] }),
          },
        ],
      ]);
      expect(calls.some((c) => /\/tailor|\/master/.test(c.path))).toBe(false);
    },
  );
  it("keeps older drafts read-only and allows opening a withdrawn export locally", async () => {
    const draft = {
      ...resume,
      id: "old",
      kind: "draft",
      prompt_version: "v3",
      tailoring_plan_json: {},
      validation_report_json: {},
    };
    const oldExport = {
      ...resume,
      id: "snapshot",
      evidence_status: "unknown",
      tailoring_plan_json: {
        ...resume.tailoring_plan_json,
        prompt_version: "v3",
      },
      validation_report_json: {},
    };
    responses["/jobs/j/variants"] = [draft, oldExport, resume];
    responses["/variants/old"] = draft;
    responses["/variants/snapshot"] = oldExport;
    responses["/variants/variant"] = { ...resume, evidence_status: "stale" };
    const user = await start("Resume history");
    await screen.findByText(/Historical draft/);
    expect(screen.queryByText("Save new version")).toBeNull();
    await user.selectOptions(
      screen.getByLabelText("Variant history"),
      "snapshot",
    );
    await screen.findByText(/incomplete source history/);
    expect(await button("Download Markdown")).toBeTruthy();
    expect(screen.queryByText("Save new version")).toBeNull();
    await user.selectOptions(
      screen.getByLabelText("Variant history"),
      "variant",
    );
    await screen.findByText(/This saved copy uses evidence/);
    expect(await button("Download Markdown")).toBeTruthy();
    expect(calls.some((c) => c.body || /\/tailor|\/master/.test(c.path))).toBe(
      false,
    );
  });
  it("uses the same bare POST from the application and workspace and identifies source fallback", async () => {
    const path = "/jobs/j/tailor";
    responses[path] = {
      ...resume,
      tailoring_plan_json: {
        ...resume.tailoring_plan_json,
        prompt_version: "v12",
      },
      validation_report_json: {
        ...resume.validation_report_json,
        generation: {
          mode: "draft",
          fallback: "source",
          review: "budget",
          sent: 2,
          ranked: 1,
          master_chars: 321,
          job_chars: 115,
          brief_chars: 115,
        },
      },
    };
    const user = await start();
    await screen.findByText(/This draft uses original wording only/);
    expect(screen.getByText(/Full draft · Profile/)).toBeTruthy();
    expect(
      screen.getByText(/321 characters of approved material/),
    ).toBeTruthy();
    expect(
      screen.getByText(
        /full job description after privacy checks \(115 characters\)/,
      ),
    ).toBeTruthy();
    expect(calls.filter((c) => c.path === path)).toHaveLength(1);
    const workspace = within(
      screen.getByLabelText("Variant history").closest("section")!,
    );
    expect(
      workspace.queryByRole("checkbox", { name: /Full draft/ }),
    ).toBeNull();
    expect(workspace.getByText(/Deep uses all résumé-approved/)).toBeTruthy();
    expect(workspace.getByRole("option", { name: /Full draft/ })).toBeTruthy();
    await user.click(await button("Build resume"));
    await waitFor(() =>
      expect(calls.filter((c) => c.path === path)).toHaveLength(2),
    );
    expect(calls.filter((c) => c.path.includes("/tailor"))).toMatchObject([
      { path, method: "POST", body: undefined, keepalive: false },
      { path, method: "POST", body: undefined, keepalive: false },
    ]);
  });
  it("builds without polling the master and waits for an explicit retry after a conflict", async () => {
    const path = "/jobs/j/tailor";
    responses["/master"] = { state: "building", automatic: true };
    let finish!: (res: Response) => void;
    responses[path] = new Promise<Response>((resolve) => {
      finish = resolve;
    });
    const user = await start();
    await screen.findByText(/Building resume…/);
    expect(calls.some((c) => c.path === "/master")).toBe(false);
    expect(calls.find((c) => c.path === path)?.signal?.aborted).toBe(false);
    finish(
      Response.json(
        {
          detail:
            "Deep is updating your master resume. Retry once it finishes.",
        },
        { status: 409, headers: { "Retry-After": "3" } },
      ),
    );
    expect((await screen.findByRole("alert")).textContent).toContain(
      "Retry once it finishes",
    );
    expect(calls.filter((c) => c.path === path)).toHaveLength(1);
    responses["/master"] = { state: "ready", automatic: true };
    responses[path] = resume;
    await user.click(await button("Build resume"));
    await screen.findByTitle("ATS resume preview");
    expect(calls.filter((c) => c.path === path)).toHaveLength(2);
  });
  it("aborts a waiting build and ignores its late result after switching jobs", async () => {
    responses["/master"] = { state: "building", automatic: false };
    let finish!: (value: unknown) => void;
    responses["/jobs/j/tailor"] = new Promise((resolve) => {
      finish = resolve;
    });
    await start();
    await screen.findByText(/Building resume…/);
    const request = calls.find((c) => c.path === "/jobs/j/tailor")!;
    responses["/jobs/other"] = {
      ...(responses["/jobs/j"] as object),
      id: "other",
      title: "Designer",
    };
    responses["/jobs/other/variants"] = [];
    history.pushState(null, "", "/shortlist/other/tailor");
    fireEvent(window, new PopStateEvent("popstate"));
    expect(request.signal?.aborted).toBe(true);
    finish(resume);
    await screen.findByText("Designer · Lab");
    await waitFor(() =>
      expect(screen.queryByText(/Building resume…/)).toBeNull(),
    );
    history.back();
    await screen.findByText("Developer · Lab");
    await screen.findByText("No versions yet");
    expect(screen.queryByTitle("ATS resume preview")).toBeNull();
    expect(calls.filter((c) => c.path.includes("/tailor"))).toHaveLength(1);
  });
  it("keeps unsaved selections on cancellation from either action and after an ambiguous request", async () => {
    const user = await start();
    await user.click(await screen.findByText(/Review selection ·/));
    await user.click(screen.getByLabelText("Tested APIs"));
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    await user.click(await button("Build resume"));
    await user.click(await button("Back to application"));
    await user.click(await button("Build resume"));
    expect(confirm).toHaveBeenCalledTimes(2);
    expect(calls.filter((c) => c.path.includes("/tailor"))).toHaveLength(1);
    confirm.mockReturnValue(true);
    responses["/jobs/j/tailor"] = new Response(null, { status: 504 });
    await user.click(await button("Build resume"));
    await screen.findByText(/Check resume history and Usage/);
    expect(screen.getByLabelText<HTMLInputElement>("Tested APIs").checked).toBe(
      true,
    );
    expect(screen.getByTitle("ATS resume preview")).toBeTruthy();
    expect(calls.filter((c) => c.path.includes("/tailor"))).toHaveLength(2);
  });
  it("opens the latest version locally and removes orphaned stack entries", async () => {
    responses["/jobs/j/variants"] = [resume];
    responses["/variants/variant"] = {
      ...resume,
      tailoring_plan_json: { selected_claim_ids: ["C1", "stack"] },
      validation_report_json: {
        choices: [
          ...resume.validation_report_json.choices,
          {
            id: "stack",
            group: "lake",
            supports: [],
            originals: [
              { ...claim, kind: "stack", claim_text: "Stack: Python" },
            ],
          },
        ],
      },
    };
    const user = await start("Resume history");
    await screen.findByTitle("ATS resume preview");
    await user.click(screen.getByText(/Review selection ·/));
    await user.click(screen.getByRole("checkbox", { name: "Built APIs" }));
    const stack = screen.getByRole<HTMLInputElement>("checkbox", {
      name: "Stack: Python",
    });
    expect(stack.checked).toBe(false);
    expect(stack.disabled).toBe(true);
    expect((await button("Save new version")).disabled).toBe(true);
    expect(calls.filter((c) => c.path.endsWith("/tailor"))).toHaveLength(0);
    expect(calls.filter((c) => c.path.endsWith("/variants"))).toHaveLength(1);
  });
  it("moves combined bullets as a unit and restores separate controls when unchecked", async () => {
    responses["/jobs/j/tailor"] = {
      ...resume,
      tailoring_plan_json: { selected_claim_ids: ["C1", "C2", "C3"] },
      validation_report_json: {
        choices: [
          ...resume.validation_report_json.choices,
          {
            id: "C3",
            group: "lake",
            supports: ["lake"],
            originals: [{ ...claim, id: "C3", claim_text: "Fixed bugs" }],
          },
        ],
        suggestions: [
          {
            kind: "bullet",
            source_ids: ["C1", "C2"],
            text: "Built and tested APIs.",
          },
        ],
        approved_suggestions: [0],
      },
    };
    const user = await start();
    const edit = await screen.findByLabelText("Approve this bullet");
    expect(screen.queryByLabelText("Move up Tested APIs")).toBeNull();
    await user.click(edit);
    expect(screen.queryByText(/Combined with another bullet/)).toBeNull();
    expect(screen.getByLabelText("Move up Tested APIs")).toBeTruthy();
    await user.click(edit);
    await user.click(await button("Move up Fixed bugs"));
    await user.click(await button("Save new version"));
    expect(calls.find((c) => c.path.endsWith("/render"))?.body).toMatchObject({
      selected_claim_ids: ["C3", "C1", "C2"],
    });
  });
  it("distinguishes missing work from a mention and flags a stale saved copy", async () => {
    responses["/jobs/j/tailor"] = {
      ...resume,
      evidence_status: "stale",
      validation_report_json: {
        ...resume.validation_report_json,
        responsibilities: {
          version: 1,
          complete: false,
          items: [
            {
              id: "test",
              label: "Test APIs",
              available: "demonstrated",
              displayed: "mentioned",
              priority: "required",
              evidence_ids: ["C2"],
              displayed_ids: ["C1"],
              omission_reason: "page_fit",
            },
          ],
        },
      },
    };
    const user = await start();
    expect(
      await screen.findByText(/Build a new resume before sharing/),
    ).toBeTruthy();
    const summary = screen.getByText(/Job coverage · 1 example to review/);
    await user.click(summary);
    const panel = within(summary.closest("details")!);
    await user.click(panel.getByText(/Test APIs · Mentioned only/));
    expect(panel.getByText(/Shown through work · Page limit/)).toBeTruthy();
    expect(panel.getByText(/Tested APIs/)).toBeTruthy();
    expect(panel.getByText(/Some duties couldn’t be identified/)).toBeTruthy();
  });
  it("explains the first download and lets the user revert automatic edits", async () => {
    responses["/jobs/j/tailor"] = {
      ...resume,
      validation_report_json: {
        ...resume.validation_report_json,
        suggestions: [
          { kind: "bullet", source_ids: ["C1"], text: "Built APIs." },
        ],
        approved_suggestions: [],
        automatic_suggestions: [0],
        generation: {
          sent: 5,
          ranked: 3,
          proposed: 1,
          local: 0,
          page_excluded: 2,
          review: "complete",
          composed: 2,
          locally_filtered: 1,
          supported: 1,
          promoted: 1,
          review_gaps: ["testing", "AI validation"],
          estimated_points: 640,
          limit_points: 673,
        },
        editorial: ["Role omitted · Analyst"],
      },
    };
    const user = await start();
    await user.click(await screen.findByText(/Generation report/));
    expect(screen.getByText(/2 excluded for space/)).toBeTruthy();
    expect(screen.getByText(/1 supported by review/)).toBeTruthy();
    expect(screen.getByText(/testing, AI validation/)).toBeTruthy();
    await user.click(screen.getByText(/Editorial review/));
    expect(screen.getByText(/Role omitted/)).toBeTruthy();
    const edit = screen.getByLabelText<HTMLInputElement>("Keep automatic edit");
    expect(edit.checked).toBe(true);
    await user.click(edit);
    await user.click(await button("Save new version"));
    expect(calls.find((c) => c.path.endsWith("/render"))?.body).toMatchObject({
      approved_suggestions: [],
    });
  });
  it("links private evidence prompts and approves saved wording by index only", async () => {
    responses["/jobs/j/tailor"] = {
      ...resume,
      validation_report_json: {
        ...resume.validation_report_json,
        suggestions: [{ kind: "summary", source_ids: ["C1"], text: "APIs" }],
        follow_ups: [{ source_id: "C1", topic: "validation" }],
      },
    };
    const user = await start();
    await user.click(await screen.findByText(/Strengthen your evidence/));
    expect(screen.getByLabelText(/How did you test/)).toBeTruthy();
    expect((await button("Save new version")).disabled).toBe(true);
    await user.click(screen.getByLabelText("Approve this summary"));
    await user.click(await button("Save new version"));
    expect(calls.find((c) => c.path.endsWith("/render"))?.body).toEqual({
      selected_claim_ids: ["C1"],
      approved_suggestions: [0],
      contact_source_doc_id: null,
    });
  });
  it("can save a revoked header removal without changing any bullets", async () => {
    responses["/jobs/j/variants"] = [resume];
    responses["/variants/variant"] = {
      ...resume,
      validation_report_json: {
        ...resume.validation_report_json,
        contact_source_doc_id: "revoked",
      },
    };
    const user = await start("Resume history");
    await screen.findByText(/saved contact header is no longer available/);
    await user.click(screen.getByText(/Review selection ·/));
    expect((await button("Reset selection")).disabled).toBe(true);
    await user.click(await button("Save new version"));
    expect(calls.find((c) => c.path.endsWith("/render"))?.body).toEqual({
      selected_claim_ids: ["C1"],
      contact_source_doc_id: null,
    });
  });
  it("opens the finished preview and saves optional changes without another model call", async () => {
    const user = await start();
    const frame = await screen.findByTitle("ATS resume preview");
    expect(frame.getAttribute("sandbox")).toBe(
      "allow-same-origin allow-modals",
    );
    expect(frame.getAttribute("srcdoc")).toContain("default-src 'none'");
    expect(screen.getByText("Rust unavailable")).toBeTruthy();
    await user.click(screen.getByText(/Review selection ·/));
    expect(
      screen.getByRole<HTMLInputElement>("checkbox", { name: "Built APIs" })
        .checked,
    ).toBe(true);
    await user.click(screen.getByRole("checkbox", { name: "Tested APIs" }));
    await user.click(await button("Move up Tested APIs"));
    await user.click(await button("Save new version"));
    expect(calls.find((c) => c.path.endsWith("/render"))?.body).toEqual({
      selected_claim_ids: ["C2", "C1"],
      contact_source_doc_id: null,
    });
    expect(calls.filter((c) => c.path.endsWith("/tailor"))).toHaveLength(1);
  });
  it("retains unsaved changes across navigation without generating on page load", async () => {
    const user = await start();
    await user.click(await screen.findByText(/Review selection ·/));
    await user.click(screen.getByRole("checkbox", { name: "Tested APIs" }));
    responses["/jobs/other"] = {
      ...(responses["/jobs/j"] as object),
      id: "other",
      title: "Designer",
    };
    responses["/jobs/other/variants"] = [];
    history.pushState(null, "", "/jobs/other/tailor");
    fireEvent(window, new PopStateEvent("popstate"));
    await screen.findByText("Designer · Lab");
    expect(location.pathname).toBe("/shortlist/other/tailor");
    history.back();
    expect(
      (
        await screen.findByRole<HTMLInputElement>("checkbox", {
          name: "Tested APIs",
        })
      ).checked,
    ).toBe(true);
    expect(calls.filter((c) => c.path.endsWith("/tailor"))).toHaveLength(1);
  });
  it("preserves the saved preview if evidence changes", async () => {
    responses["/variants/variant/render"] = Response.json(
      { detail: "Evidence changed" },
      { status: 409 },
    );
    const user = await start();
    await user.click(await screen.findByText(/Review selection ·/));
    await user.click(screen.getByRole("checkbox", { name: "Tested APIs" }));
    await user.click(await button("Save new version"));
    expect(await screen.findByText(/Evidence changed/)).toBeTruthy();
    expect(screen.getByTitle("ATS resume preview")).toBeTruthy();
  });
  it("explains a blocked budget without creating a draft", async () => {
    responses["/jobs/j/tailor"] = Response.json(
      { detail: "cap" },
      { status: 429 },
    );
    await start();
    expect((await screen.findByRole("alert")).textContent).toContain("budget");
    expect(screen.queryByTitle("ATS resume preview")).toBeNull();
  });
});

it("keeps job drafts and discovery filters across navigation and Back", async () => {
  const user = userEvent.setup();
  render(<App />);
  await user.click(await link("Shortlist"));
  await user.type(await screen.findByRole("searchbox"), "nurse");
  expect(window.location.hash).toBe("#q=nurse");
  await user.click(await button("Add job"));
  await user.type(screen.getByLabelText("Job description"), "draft posting");
  await user.click(await link("Shortlist"));
  expect(screen.getByRole<HTMLInputElement>("searchbox").value).toBe("nurse");
  await user.click(await link("Experience"));
  history.back();
  await screen.findByRole("searchbox");
  history.back();
  await screen.findByRole("heading", { name: "Add a job" });
  expect(screen.getByDisplayValue("draft posting")).toBeTruthy();
  await user.click(await button("Back to list"));
  expect(screen.getByDisplayValue("nurse")).toBeTruthy();
});

it("switches detail editors directly and protects unsaved text", async () => {
  responses["/claims"] = [
    claim,
    { ...claim, id: "C2", claim_text: "Other detail" },
  ];
  const user = userEvent.setup();
  render(<App />);
  await user.click(
    await screen.findByText("Sources, permissions and existing claims"),
  );
  const edits = await screen.findAllByRole("button", { name: "Edit" });
  await user.click(edits[0]);
  expect(document.activeElement).toBe(
    screen.getByLabelText("Employer or context"),
  );
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
  await user.click(edits[1]);
  expect(screen.getByDisplayValue("Other detail")).toBeTruthy();
  expect(confirm).not.toHaveBeenCalled();
  await user.type(screen.getByLabelText("Experience or skill"), " revised");
  await user.click(screen.getByText(claim.claim_text));
  expect(document.activeElement).toBe(
    screen.getByDisplayValue(claim.claim_text),
  );
  expect(screen.getByText("Unsaved edit")).toBeTruthy();
  await user.click(screen.getByText("Other detail"));
  expect(document.activeElement).toBe(
    screen.getByDisplayValue("Other detail revised"),
  );
  expect(confirm).not.toHaveBeenCalled();
  await user.click(screen.getByText("Cancel"));
  expect(screen.queryByText("Unsaved edit")).toBeNull();
});

it("posts only the pasted job and shows ranking evidence and gaps", async () => {
  const user = userEvent.setup();
  const job = {
    id: "example",
    company: "Lake",
    title: "Developer",
    description_plain: "Build APIs",
    extracted_json: { work_mode: "hybrid" },
    score: {
      final_score: 80,
      profile_version: 1,
      breakdown_json: {
        unknowns: [],
        filter_reasons: [],
        qualification: 80,
        preference_fit: 60,
        points: { required: 46.67 },
        weights: { required: 46.67 },
        role: "target",
        practical: { location: true },
        required: { matches: { Python: ["C1"] }, gaps: [] },
        preferred: { matches: {}, gaps: ["Rust"] },
      },
    },
  };
  responses["/jobs/manual"] = job;
  responses["/claims"] = [claim];
  render(<App />);
  await user.click(await link("Shortlist"));
  await user.click(await button("Add job"));
  await user.type(
    screen.getByRole("textbox", { name: "Job title" }),
    "Developer",
  );
  await user.type(screen.getByRole("textbox", { name: "Company" }), "Lake");
  await user.type(
    screen.getByRole("textbox", { name: "Job description" }),
    "Build APIs",
  );
  responses["/jobs"] = [job];
  responses["/jobs/example"] = job;
  await user.click(await button("Score job"));
  expect(await screen.findByText("Missing evidence · Rust")).toBeTruthy();
  screen.getByText("Qualification · 80/100");
  screen.getByText("Preference fit · 60/100");
  expect(calls.find((c) => c.path === "/jobs/manual")?.body).toEqual({
    title: "Developer",
    company: "Lake",
    description: "Build APIs",
    url: null,
  });
  await user.click(await button("In progress"));
  await user.click(await button(/Developer/));
  expect(await screen.findByText("Python · matched")).toBeTruthy();
});

it("returns an edited verified claim to draft status", async () => {
  const user = userEvent.setup();
  responses["/claims"] = [claim];
  responses["/claims/C1"] = {
    ...claim,
    verified_by_user: false,
    claim_text: "Edited",
  };
  render(<App />);
  await user.click(
    await screen.findByText("Sources, permissions and existing claims"),
  );
  await user.click(await button("Edit"));
  const input = screen.getByRole("textbox", { name: "Experience or skill" });
  await user.clear(input);
  await user.type(input, "Edited");
  await user.click(await button("Save for review"));
  expect(await button("Confirm")).toBeTruthy();
  expect(
    calls.find((c) => c.path === "/claims/C1")?.body?.verified_by_user,
  ).toBe(false);
});

const firstRun = {
  ready: false,
  problem: "Provider required",
  has_key: false,
  llm_base_url: "https://api.openai.com/v1",
  llm_fast_model: "fast",
  llm_deep_model: "deep",
  llm_keyless_local: false,
  fast_rate: { input_per_1m: "1", output_per_1m: "2" },
  deep_rate: { input_per_1m: "3", output_per_1m: "4" },
  max_daily_requests: 0,
  max_daily_tokens: 50000,
  daily_usd_cap: "1.25",
  monthly_usd_cap: "10",
};

it("can start local experience from setup without loading provider-only jobs or usage", async () => {
  responses["/connection"] = firstRun;
  responses["/experience/preview"] = {
    ...(data["/experience/preview"] as object),
    provider: null,
    calls: 0,
  };
  const user = userEvent.setup();
  render(<App />);
  await user.click(await button("Open Experience without a provider"));
  await user.click(await button("No, start from scratch"));
  await user.type(screen.getByLabelText("Experience notes"), "Built APIs");
  await user.click(await button("Preview redactions"));
  await user.click(await button("Skip for now"));
  await screen.findByText(/Deep is unavailable/);
  expect(screen.queryByRole("button", { name: "Create my draft" })).toBeNull();
  await user.click(await button("Save locally"));
  await screen.findByRole("heading", { name: "Master résumé" });
  expect(
    calls.some((c) => ["/jobs", "/ops/llm-usage", "/master"].includes(c.path)),
  ).toBe(false);
  expect(
    calls.find((c) => c.path === "/experience/sessions" && c.body)?.body?.local,
  ).toBe(true);
});

it("loads only auth, health and connection until explicit test and save", async () => {
  responses["/connection"] = firstRun;
  const user = userEvent.setup();
  render(<App />);
  const submit = await button("Test & save");
  expect(submit.disabled).toBe(true);
  expect(screen.queryByRole("navigation")).toBeNull();
  await user.click(await button("Add provider"));
  const picker = screen.getByRole("dialog", { name: "Add a provider" });
  for (const name of [
    /ChatGPT via Codex/,
    /ChatGPT direct/,
    /Claude by Anthropic/,
    /OpenAI API/,
    /OpenCode Go/,
    /OpenRouter/,
  ]) {
    expect(within(picker).getByRole("button", { name })).toBeTruthy();
  }
  await user.click(within(picker).getByRole("button", { name: "Close" }));
  expect(
    calls.every((c) => ["/healthz", "/me", "/connection"].includes(c.path)),
  ).toBe(true);
  await user.click(await button("Configure OpenAI API"));
  await user.type(screen.getByLabelText(/API key/), "synthetic");
  await user.click(await button("Done"));
  await user.click(await button("Use 20 requests per day"));
  expect(submit.disabled).toBe(true);
  await user.click(screen.getByRole("checkbox", { name: /I agree/ }));
  expect(submit.disabled).toBe(false);
  responses["/connection"] = { ...firstRun, ready: true };
  await user.click(submit);
  expect(await screen.findByRole("navigation")).toBeTruthy();
  const post = calls.findIndex((c) => c.path === "/connection" && c.body);
  expect(post).toBeGreaterThan(0);
  expect(calls[post].body).toMatchObject({
    consent: true,
    max_daily_requests: "20",
    daily_usd_cap: "1.25",
  });
  expect(calls.findIndex((c) => c.path === "/profile")).toBeGreaterThan(post);
});

it("adds Claude for Deep while keeping the saved Fast connection", async () => {
  responses["/connection"] = {
    ...firstRun,
    has_key: true,
    ready: true,
    problem: null,
    max_daily_requests: 20,
  };
  const user = userEvent.setup();
  render(<App />);
  await user.click(await link("Settings"));
  await user.click(await button("Models & system"));
  await user.click(await button("Model connection"));
  await user.click(await button("Add provider"));
  await user.click(await button(/Claude by Anthropic/));
  const url = "https://api.anthropic.com/v1";
  expect(screen.getByDisplayValue(url)).toBeTruthy();
  const rate = { input_per_1m: "3", output_per_1m: "15" };
  responses["/connection/models"] = {
    models: [
      { id: "claude-test", source: "models.dev", rate, modes: ["high"] },
    ],
  };
  await user.click(screen.getByLabelText(/API key/));
  await user.paste("anthropic-test-key");
  await screen.findByText(/1 model available/);
  await user.click(await button("Done"));
  await user.selectOptions(screen.getByLabelText("Deep provider"), "p2");
  await user.click(screen.getByLabelText("Deep model"));
  await user.click(screen.getByRole("option", { name: /claude-test/ }));
  await user.selectOptions(screen.getByLabelText("Deep thinking"), "high");
  await user.click(screen.getByLabelText(/I agree/));
  await user.click(await button("Test & save"));
  expect(
    calls.find((c) => c.path === "/connection" && c.body)?.body,
  ).toMatchObject({
    fast_id: "p1",
    deep_id: "p2",
    llm_fast_model: "fast",
    llm_deep_model: "claude-test",
    llm_deep_thinking: "high",
    deep_rate: rate,
    providers: {
      p1: { saved_id: "p1", api_key: "" },
      p2: { llm_base_url: url, api_key: "anthropic-test-key" },
    },
  });
});

it("drops old endpoint secrets and clears rates when switching providers", async () => {
  responses["/connection"] = {
    ...firstRun,
    ready: true,
    has_key: true,
    max_daily_requests: 7,
    problem: null,
  };
  const user = userEvent.setup();
  render(<App />);
  await user.click(await link("Settings"));
  await user.click(await button("Models & system"));
  await user.click(await button("Model connection"));
  expect(
    await screen.findByText(
      /paid master résumé refresh if automatic updates are on/,
    ),
  ).toBeTruthy();
  await user.click(await button("Configure OpenAI API"));
  const key = await screen.findByLabelText<HTMLInputElement>(/API key/);
  expect(key.value).toBe("");
  await user.type(key, "temporary");
  await user.selectOptions(
    screen.getByLabelText("Provider"),
    "OpenCode Console",
  );
  expect(key.value).toBe("");
  expect(key.required).toBe(true);
  expect(
    screen.getByDisplayValue("https://opencode.ai/inference/openai/v1"),
  ).toBeTruthy();
  await user.click(await button("Done"));
  expect(
    screen.getByLabelText<HTMLInputElement>("fast In USD per million tokens")
      .value,
  ).toBe("");
  expect(
    screen.getByLabelText<HTMLInputElement>("Requests per day").value,
  ).toBe("7");
  await user.click(await button("Cancel"));
  expect(
    calls.filter((c) => c.body).map((c) => [c.path, c.body?.api_key]),
  ).toEqual([["/connection/models", ""]]);
});

it("retains existing custom entries and saves multi-select choices with opt-in suggestions", async () => {
  responses["/profile"] = {
    ...profile,
    preferences: {
      ...profile.preferences,
      target_roles: ["My role"],
      target_locations: ["Toronto, ON"],
      notes: "keep",
    },
    expanded_roles: { adjacent: ["Custom position"], other: "kept" },
  };
  const user = userEvent.setup();
  render(<App />);
  await user.click(await button("Job Preferences"));
  const roles = await screen.findByRole("combobox", { name: "Target roles" });
  await user.type(roles, "Full-stack{ArrowDown}{Enter}");
  expect(
    screen.getByRole("button", { name: "Remove Full-Stack Developer" }),
  ).toBeTruthy();
  await user.click(await button("Backend Developer"));
  await user.type(roles, "Creative Lead{Enter}");
  await user.click(await button("Remove My role"));
  await user.type(
    screen.getByRole("combobox", { name: "Preferred locations" }),
    "water",
  );
  await user.click(screen.getByRole("option", { name: "Waterloo, ON" }));
  await user.type(screen.getByLabelText("Hometown"), "Toronto, ON");
  await user.type(screen.getByLabelText("Commute radius"), "30");
  await user.type(screen.getByLabelText(/Minimum annual/), "85.5K");
  await user.click(await button("Save & continue"));
  expect(
    calls.find((c) => c.path === "/profile" && c.body)?.body,
  ).toMatchObject({
    preferences: {
      notes: "keep",
      target_roles: ["Full-Stack Developer", "Creative Lead"],
      target_locations: ["Toronto, ON", "Waterloo, ON"],
      hometown: "Toronto, ON",
      commute_radius: 30,
      commute_unit: "minutes",
      min_salary_cad: "85.5K",
    },
    expanded_roles: {
      adjacent: ["Custom position", "Backend Developer"],
      other: "kept",
    },
  });
});

const catalog = {
  models: [
    {
      id: "gpt-6.3-astra",
      source: "Provider",
      rate: { input_per_1m: "8", output_per_1m: "40" },
      modes: ["low", "high", "max"],
    },
    {
      id: "deepseek-v4.1-flash",
      source: "Provider",
      rate: { input_per_1m: "0.12", output_per_1m: "0.48" },
      modes: ["enabled", "disabled", "low", "high", "max"],
    },
    { id: "private-model", source: null, rate: null, modes: [] },
  ],
};

it("uses Go subscription discovery and shows usage without API rates", async () => {
  responses["/connection"] = { ...firstRun, max_daily_requests: 20 };
  responses["/connection/models"] = {
    models: [{ id: "flash", rate: null, modes: ["low"] }],
    go_usage: { rolling: 17 },
  };
  const user = userEvent.setup();
  render(<App />);
  await user.click(await button("Configure OpenAI API"));
  await user.selectOptions(
    await screen.findByLabelText("Provider"),
    "OpenCode Go",
  );
  await user.click(screen.getByLabelText(/API key/));
  await user.paste("synthetic");
  await screen.findAllByText(/rolling 17%/);
  await user.click(await button("Done"));
  expect(screen.queryByLabelText("fast In USD per million tokens")).toBeNull();
  await user.selectOptions(screen.getByLabelText("Fast model"), "flash");
  await user.selectOptions(screen.getByLabelText("Deep model"), "flash");
  await user.click(screen.getByLabelText(/I agree/));
  await user.click(await button("Test & save"));
  const sent = calls.filter((c) => c.body);
  const goURL = "https://opencode.ai/inference/go/openai/v1";
  expect(sent[0].body?.llm_base_url).toBe(goURL);
  expect(sent[1].body).toMatchObject({
    fast_id: "p1",
    deep_id: "p1",
    providers: { p1: { llm_base_url: goURL } },
  });
  expect(sent[1].body?.fast_rate).toEqual({
    input_per_1m: "0",
    output_per_1m: "0",
  });
});

it("approves and forgets only this LAN address without starting OAuth", async () => {
  const user = userEvent.setup();
  const path = "/connection/chatgpt/fast";
  responses["/connection"] = firstRun;
  responses[path] = { connected: false, lan_trusted: false };
  render(<App />);
  await user.click(await button("Configure OpenAI API"));
  await user.selectOptions(await screen.findByLabelText("Provider"), "ChatGPT");
  await screen.findByText(window.location.origin);
  for (const trust of [true, false]) {
    responses[path] = { connected: false, lan_trusted: trust };
    responses[path + "/lan"] = { lan_trusted: trust };
    await user.click(
      await button(trust ? "Trust this address" : "Remove trust"),
    );
    await button(trust ? "Remove trust" : "Trust this address");
  }
  expect(calls.filter((c) => c.body).map((c) => [c.path, c.body])).toEqual(
    [true, false].map((trust) => [
      path + "/lan",
      { origin: window.location.origin, trust },
    ]),
  );
});

it("shows the paste field with the server explanation when manual return is disabled", async () => {
  const user = userEvent.setup();
  vi.stubGlobal("open", () => ({ location: { replace: vi.fn() } }));
  const path = "/connection/chatgpt/fast";
  responses["/connection"] = firstRun;
  responses[path] = { connected: false, pending: true };
  responses[path + "/start"] = {
    authorization_url: "https://auth.openai.com/mock",
    manual_problem: "Pasting is disabled. Check the proxy.",
  };
  render(<App />);
  await user.click(await button("Configure OpenAI API"));
  await user.selectOptions(await screen.findByLabelText("Provider"), "ChatGPT");
  await screen.findByText(/This tab has no active return link/);
  await user.click(await button("Continue with ChatGPT"));
  await screen.findByText(/Check the proxy/);
  expect(
    screen.getByLabelText<HTMLInputElement>("ChatGPT return URL").disabled,
  ).toBe(true);
  expect((await button("Finish sign-in")).disabled).toBe(true);
  expect(calls.some((c) => c.path.endsWith("/callback"))).toBe(false);
});

it("returns the private callback only to the initiating slot", async () => {
  const user = userEvent.setup();
  vi.stubGlobal("open", () => ({ location: { replace: vi.fn() } }));
  const path = "/connection/chatgpt/fast";
  responses["/connection"] = firstRun;
  responses[path] = { connected: false };
  responses[path + "/start"] = {
    authorization_url: "https://auth.openai.com/mock",
    manual_proof: "mock-proof",
  };
  responses[path + "/callback"] = { received: true };
  responses["/connection/models"] = { models: [] };
  render(<App />);
  await user.click(await button("Configure OpenAI API"));
  await user.selectOptions(await screen.findByLabelText("Provider"), "ChatGPT");
  expect(
    screen.getByLabelText<HTMLInputElement>("ChatGPT return URL").disabled,
  ).toBe(true);
  responses[path] = { pending: true };
  await user.click(await button("Continue with ChatGPT"));
  const field = await screen.findByLabelText("ChatGPT return URL");
  await waitFor(() => expect((field as HTMLInputElement).disabled).toBe(false));
  expect(field.getAttribute("type")).toBe("password");
  expect(field.getAttribute("name")).toBeNull();
  await user.click(field);
  await user.paste("synthetic-return");
  responses[path] = { connected: true };
  await user.click(await button("Finish sign-in"));
  await waitFor(() =>
    expect(screen.queryByLabelText("ChatGPT return URL")).toBeNull(),
  );
  expect((field as HTMLInputElement).value).toBe("");
  expect(fetch).toHaveBeenCalledWith(
    "/api" + path + "/callback",
    expect.objectContaining({
      method: "POST",
      cache: "no-store",
      mode: "same-origin",
      redirect: "error",
    }),
  );
  const sent = calls.filter((c) =>
    JSON.stringify(c.body)?.includes("synthetic-return"),
  );
  expect(sent.map((c) => c.path)).toEqual([path + "/callback"]);
  expect(sent[0].body).toEqual({
    url: "synthetic-return",
    proof: "mock-proof",
  });
});

it("lists models on paste, shares rates and submits independent fast and deep settings", async () => {
  responses["/connection"] = firstRun;
  responses["/connection/models"] = catalog;
  const user = userEvent.setup();
  render(<App />);
  await user.click(await button("Configure OpenAI API"));
  await user.selectOptions(
    await screen.findByLabelText("Provider"),
    "OpenCode Console",
  );
  await user.click(screen.getByLabelText(/API key/));
  await user.paste("synthetic");
  await screen.findByText(/3 models available/);
  await user.click(await button("Done"));
  expect(calls.filter((c) => c.body)).toHaveLength(1);
  expect(calls.find((c) => c.path === "/connection/models")?.body).toEqual({
    llm_base_url: "https://opencode.ai/inference/openai/v1",
    api_key: "synthetic",
    llm_keyless_local: false,
  });
  await user.type(
    screen.getByLabelText("Fast model"),
    "astra{ArrowDown}{Enter}",
  );
  await user.click(screen.getByLabelText("Deep model"));
  await user.click(screen.getByRole("option", { name: /gpt-6.3-astra/ }));
  expect(screen.getAllByText(/Provider · USD per million/)).toHaveLength(2);
  expect(
    screen.getByLabelText<HTMLInputElement>("fast In USD per million tokens")
      .value,
  ).toBe("8");
  expect(
    screen.getByLabelText<HTMLInputElement>("deep Out USD per million tokens")
      .value,
  ).toBe("40");
  await user.selectOptions(screen.getByLabelText("Fast thinking"), "low");
  await user.selectOptions(screen.getByLabelText("Deep thinking"), "max");
  await user.click(await button("Use 20 requests per day"));
  expect(calls.filter((c) => c.body)).toHaveLength(1);
  await user.click(screen.getByLabelText(/I agree/));
  responses["/connection"] = { ...firstRun, ready: true };
  await user.click(await button("Test & save"));
  await screen.findByRole("navigation");
  expect(
    calls.find((c) => c.path === "/connection" && c.body)?.body,
  ).toMatchObject({
    llm_fast_model: "gpt-6.3-astra",
    llm_deep_model: "gpt-6.3-astra",
    llm_fast_thinking: "low",
    llm_deep_thinking: "max",
    fast_rate: catalog.models[0].rate,
    deep_rate: catalog.models[0].rate,
  });
});

it("waits for blur, supports refresh and leaves unknown prices blank", async () => {
  responses["/connection"] = firstRun;
  responses["/connection/models"] = catalog;
  const user = userEvent.setup();
  render(<App />);
  await user.click(await button("Configure OpenAI API"));
  await user.type(await screen.findByLabelText(/API key/), "synthetic");
  expect(calls.filter((c) => c.body)).toHaveLength(0);
  await user.tab();
  await screen.findByText(/3 models available/);
  await user.click(await button("Done"));
  await user.click(screen.getByLabelText("Fast model"));
  await user.click(screen.getByRole("option", { name: /private-model/ }));
  expect(
    screen.getByLabelText<HTMLInputElement>("fast In USD per million tokens")
      .value,
  ).toBe("");
  expect(
    screen.getByLabelText<HTMLSelectElement>("Fast thinking").options.length,
  ).toBe(1);
  responses["/connection/models"] = { models: [catalog.models[0]] };
  await user.click(await button("Configure OpenAI API"));
  await user.click(await button("Refresh models"));
  await screen.findByText(/1 model.*available/);
  expect(calls.filter((c) => c.body)).toHaveLength(2);
});

it("ignores a late saved-key lookup after switching to keyless local", async () => {
  responses["/connection"] = { ...firstRun, has_key: true };
  responses["/connection/models"] = { models: [catalog.models[2]] };
  let finish!: (response: Response) => void;
  const delayed = new Promise<Response>((resolve) => {
    finish = resolve;
  });
  const original = fetch;
  const mock = vi.fn((url: RequestInfo | URL, init?: RequestInit) => {
    if (
      String(url).endsWith("/connection/models") &&
      String(init?.body).includes("api.openai.com")
    )
      return delayed;
    return original(url, init);
  });
  vi.stubGlobal("fetch", mock);
  const user = userEvent.setup();
  render(<App />);
  await waitFor(() =>
    expect(
      mock.mock.calls.some(([url]) =>
        String(url).endsWith("/connection/models"),
      ),
    ).toBe(true),
  );
  await user.click(await button("Configure OpenAI API"));
  await user.selectOptions(screen.getByLabelText("Provider"), "Local");
  await screen.findByText(/1 model.*available/);
  await user.click(await button("Done"));
  expect(calls.find((c) => c.body)?.body).toEqual({
    llm_base_url: "http://ollama:11434/v1",
    llm_keyless_local: true,
    api_key: "",
  });
  finish(Response.json(catalog));
  await user.click(screen.getByLabelText("Deep model"));
  expect(screen.queryByRole("option", { name: /gpt-6.3-astra/ })).toBeNull();
  expect(screen.getByRole("option", { name: /private-model/ })).toBeTruthy();
});

it("assigns a single browser login to either task and keeps its catalog and credentials separate", async () => {
  const user = userEvent.setup();
  const replace = vi.fn();
  vi.stubGlobal("open", () => ({ location: { replace } }));
  const path = "/connection/chatgpt/fast";
  responses["/connection"] = { ...firstRun, max_daily_requests: 30 };
  responses["/connection/models"] = {
    models: [
      { id: "astra", display_name: "Astra", modes: ["high"], rate: null },
    ],
  };
  responses[path] = { connected: false };
  responses[path + "/start"] = {
    authorization_url: "https://auth.openai.com/mock",
    manual_proof: "synthetic",
  };
  render(<App />);
  await user.click(await button("Configure OpenAI API"));
  await user.selectOptions(await screen.findByLabelText("Provider"), "ChatGPT");
  await screen.findByText(/Use your eligible ChatGPT/);
  responses[path] = { connected: true, account: "Account 123" };
  await user.click(await button("Continue with ChatGPT"));
  await waitFor(() =>
    expect(screen.getAllByRole("option", { name: "Astra" })).toHaveLength(2),
  );
  await user.click(await button("Done"));
  expect(replace).toHaveBeenCalledWith("https://auth.openai.com/mock");
  expect(screen.queryByText(/Use the same provider/)).toBeNull();
  await user.selectOptions(screen.getByLabelText("Deep model"), "astra");
  await user.selectOptions(screen.getByLabelText("Deep thinking"), "high");
  await user.click(await button("Add provider"));
  responses["/connection/models"] = catalog;
  await user.click(await button(/OpenCode Console/));
  await user.click(await screen.findByLabelText(/API key/));
  await user.paste("synthetic-key");
  await screen.findByText(/3 models available/);
  await user.click(await button("Done"));
  await user.selectOptions(screen.getByLabelText("Fast provider"), "p2");
  await user.type(
    screen.getByLabelText("Fast model"),
    "astra{ArrowDown}{Enter}",
  );
  await user.selectOptions(screen.getByLabelText("Deep provider"), "p2");
  await user.selectOptions(screen.getByLabelText("Deep provider"), "p1");
  expect(screen.getByLabelText<HTMLSelectElement>("Deep thinking").value).toBe(
    "high",
  );
  expect(calls.filter((c) => c.path.endsWith("/start"))).toHaveLength(1);
  expect(calls.some((c) => c.path.includes("/chatgpt/deep"))).toBe(false);
  expect(
    calls.filter((c) => c.path === "/connection/models").map((c) => c.body),
  ).toEqual([
    { chatgpt: true, registration: "fast" },
    {
      llm_base_url: "https://opencode.ai/inference/openai/v1",
      api_key: "synthetic-key",
      llm_keyless_local: false,
    },
  ]);
  await user.click(screen.getByLabelText(/I agree/));
  responses["/connection"] = { ...firstRun, ready: true };
  await user.click(await button("Test & save"));
  await screen.findByRole("navigation");
  expect(
    calls.find((c) => c.path === "/connection" && c.body)?.body,
  ).toMatchObject({
    fast_id: "p2",
    deep_id: "p1",
    providers: {
      p1: { chatgpt: true, registration: "fast" },
      p2: { api_key: "synthetic-key" },
    },
    llm_fast_model: "gpt-6.3-astra",
    llm_deep_model: "astra",
    llm_deep_thinking: "high",
    deep_rate: { input_per_1m: "0", output_per_1m: "0" },
  });
});

it("keeps the saved Deep route while Codex verifies and loads after Go", async () => {
  responses["/connection"] = {
    ...firstRun,
    ready: true,
    problem: null,
    max_daily_requests: 20,
    fast_id: "p1",
    deep_id: "p2",
    llm_fast_model: "flash",
    llm_deep_model: "gpt-test",
    llm_deep_thinking: "high",
    providers: {
      p1: {
        has_key: true,
        llm_base_url: "https://opencode.ai/inference/go/openai/v1",
        llm_keyless_local: false,
      },
      p2: {
        registration: "fast",
        codex_device: true,
        llm_keyless_local: false,
      },
    },
  };
  responses["/connection/models"] = { models: [{ id: "flash", modes: [] }] };
  let verify!: (value: Response) => void;
  let loadModels!: (value: Response) => void;
  const original = fetch;
  vi.stubGlobal("fetch", (url: string, init: RequestInit) => {
    if (url.endsWith("/connection/device/fast"))
      return new Promise<Response>((resolve) => {
        verify = resolve;
      });
    if (
      url.endsWith("/connection/models") &&
      String(init.body).includes("codex_device")
    )
      return new Promise<Response>((resolve) => {
        loadModels = resolve;
      });
    return original(url, init);
  });
  const user = userEvent.setup();
  render(<App />);
  await user.click(await link("Settings"));
  await user.click(await button("Models & system"));
  expect(screen.getByText("flash")).toBeTruthy();
  expect(screen.getByText("Thinking · Provider default")).toBeTruthy();
  expect(screen.getByText("gpt-test")).toBeTruthy();
  expect(screen.getByText("Thinking · high")).toBeTruthy();
  await user.click(await button("Model connection"));
  await screen.findByText("1 model");
  expect(screen.queryByLabelText("Deep provider")).toBeNull();
  verify(Response.json({ connected: true }));
  await waitFor(() => expect(loadModels).toBeDefined());
  expect(screen.queryByLabelText("Fast model")).toBeNull();
  expect((await button("Save changes")).disabled).toBe(true);
  loadModels(Response.json({ models: [{ id: "gpt-test", modes: ["high"] }] }));
  expect(
    (await screen.findByLabelText<HTMLSelectElement>("Deep provider")).value,
  ).toBe("p2");
  expect(screen.getByLabelText<HTMLSelectElement>("Deep model").value).toBe(
    "gpt-test",
  );
  expect(screen.getByLabelText<HTMLSelectElement>("Deep thinking").value).toBe(
    "high",
  );
  expect(screen.getByLabelText<HTMLSelectElement>("Fast model").value).toBe(
    "flash",
  );
  expect((await button("Save changes")).disabled).toBe(false);
});

it("restores an existing sign-in without opening a second login", async () => {
  responses["/connection"] = {
    ...firstRun,
    fast_id: "p8",
    deep_id: "p8",
    providers: {
      p8: {
        chatgpt: true,
        registration: "deep",
        has_key: false,
        llm_base_url: "",
        llm_keyless_local: false,
      },
    },
  };
  responses["/connection/chatgpt/deep"] = {
    connected: true,
    account: "Account 123",
  };
  responses["/connection/models"] = {
    models: [{ id: "astra", display_name: "Astra", modes: [], rate: null }],
  };
  render(<App />);
  await waitFor(() =>
    expect(screen.getAllByRole("option", { name: "Astra" })).toHaveLength(2),
  );
  expect(
    calls.filter((c) => c.path.endsWith("/models")).map((c) => c.body),
  ).toEqual([{ chatgpt: true, registration: "deep" }]);
  expect(calls.some((c) => c.path.endsWith("/start"))).toBe(false);
  expect(screen.queryByText("Continue with ChatGPT")).toBeNull();
});

it("shows the local device QR and clears the temporary code on cancel and completion", async () => {
  const user = userEvent.setup();
  const path = "/connection/device/fast";
  const link = "https://auth.openai.com/codex/device";
  responses["/connection"] = { ...firstRun, max_daily_requests: 20 };
  responses[path] = { connected: false };
  responses[path + "/start"] = {
    verification_url: link,
    code: "ABCD-1234",
    expires_in: 600,
  };
  responses[path + "/cancel"] = { connected: false };
  responses[path + "/disconnect"] = { connected: false };
  responses["/connection/models"] = {
    models: [
      { id: "test", display_name: "Listed model", modes: ["low"], rate: null },
    ],
  };
  render(<App />);
  await user.click(await button("Configure OpenAI API"));
  await user.selectOptions(
    await screen.findByLabelText("Provider"),
    "Codex · Device code",
  );
  const start = await button("Get device code");
  await waitFor(() => expect(start.disabled).toBe(false));
  expect(
    calls.filter((c) => c.path.startsWith(path)).map((c) => [c.path, c.body]),
  ).toEqual([[path, undefined]]);
  expect(calls.some((c) => c.path.startsWith("/connection/models"))).toBe(
    false,
  );
  await user.click(start);
  await screen.findByText("ABCD-1234");
  const qr = screen.getByTitle(
    "OpenAI device verification link",
  ).parentElement!;
  expect(qr.tagName).toBe("svg");
  expect(qr.outerHTML).not.toContain("ABCD-1234");
  expect(
    screen
      .getByRole("link", { name: "OpenAI device verification" })
      .getAttribute("href"),
  ).toBe(link);
  expect(screen.queryByText(/ssh -N/)).toBeNull();
  await user.click(await button("Cancel sign-in"));
  expect(screen.queryByText("ABCD-1234")).toBeNull();
  responses[path] = { connected: true };
  await user.click(await button("Get device code"));
  await waitFor(
    () =>
      expect(
        screen.getAllByRole("option", { name: "Listed model" }),
      ).toHaveLength(2),
    { timeout: 3500 },
  );
  expect(screen.queryByText("ABCD-1234")).toBeNull();
  expect(calls.find((c) => c.path === "/connection/models")?.body).toEqual({
    codex_device: true,
    registration: "fast",
  });
  await user.click(await button("Log out of Codex"));
  expect(screen.queryByRole("option", { name: "Listed model" })).toBeNull();
  expect(JSON.stringify(calls)).not.toContain("ABCD-1234");
  expect(calls.some((c) => c.path.includes("/chatgpt/"))).toBe(false);
});

it("adds, configures, and removes providers through pop-up dialogs with provider logos", async () => {
  responses["/connection"] = { ...firstRun, max_daily_requests: 20 };
  responses["/connection/models"] = catalog;
  const user = userEvent.setup();
  render(<App />);
  await user.click(await button("Add provider"));
  const picker = screen.getByRole("dialog", { name: "Add a provider" });
  for (const card of picker.querySelectorAll(".provider-pick-card")) {
    expect(card.querySelector(".provider-logo svg")).toBeTruthy();
  }
  await user.click(within(picker).getByRole("button", { name: /OpenRouter/ }));
  const config = await screen.findByRole("dialog", { name: "OpenRouter" });
  expect(
    config.querySelector(".provider-logo.tone-openrouter svg"),
  ).toBeTruthy();
  await user.click(within(config).getByLabelText(/API key/));
  await user.paste("or-key");
  await within(config).findByText(/3 models available/);
  await user.click(within(config).getByRole("button", { name: "Done" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(
    screen.getByRole("button", { name: "Configure OpenRouter" }),
  ).toBeTruthy();
  await user.click(await button("Remove OpenAI API"));
  expect(
    screen.queryByRole("button", { name: "Configure OpenAI API" }),
  ).toBeNull();
});

it("keeps the paste on cancel and confirms each scoring warning with its own token", async () => {
  const user = userEvent.setup();
  responses["/jobs/manual"] = {
    stage: "preflight",
    warnings: ["level_excluded"],
    confirmation: "first",
  };
  render(<App />);
  await user.click(await link("Shortlist"));
  await user.click(await button("Add job"));
  await user.type(screen.getByLabelText("Job title"), "Senior Developer");
  await user.type(screen.getByLabelText("Company"), "Lake");
  await user.type(screen.getByLabelText("Job description"), "Build APIs");
  await user.click(await button("Score job"));
  expect(await screen.findByText("level excluded")).toBeTruthy();
  await user.click(await button("Cancel"));
  expect(screen.getByDisplayValue("Build APIs")).toBeTruthy();
  const submissions = () => calls.filter((c) => c.path === "/jobs/manual");
  expect(submissions()).toHaveLength(1);
  await user.click(await button("Score job"));
  await screen.findByText("level excluded");
  responses["/jobs/manual"] = {
    stage: "extracted",
    warnings: ["canada_ineligible"],
    confirmation: "second",
  };
  await user.click(await button("Score anyway"));
  expect(await screen.findByText("canada ineligible")).toBeTruthy();
  await user.click(await button("Score anyway"));
  expect(submissions().map((c) => c.body?.confirmation)).toEqual([
    undefined,
    undefined,
    "first",
    "second",
  ]);
});

it("offers authenticated read-only discovery during setup and opens Watch without model requests", async () => {
  const user = userEvent.setup();
  responses["/connection"] = firstRun;
  const posting = {
    title: "Developer",
    company: "Lake",
    description: "C#",
    url: "https://jobs.lever.co/lake/1",
  };
  const item = {
    id: "one",
    posting,
    source: "Lever",
    decision: "watch",
    last_seen: "2026-12-01T08:00:00Z",
    fit: 8,
  };
  const path = "/sources/listings?view=inbox&offset=0";
  responses[path + "&fit=eligible&sort=fit"] = { items: [item], more: false };
  responses[path + "&decision=watch&fit=all&sort=fit"] = {
    items: [item],
    more: false,
  };
  const day = "2026-12-01T08:00:00Z";
  responses["/digests"] = {
    next_at: day,
    latest: null,
    preview: {
      start: day,
      end: day,
      matches: 0,
      new: 1,
      top: [],
      watch_count: 1,
      watch: [
        { ...posting, source: "Lever", fit: 8, reason: "thin_stack_signal" },
      ],
      tokens: 0,
      usd: 0,
      min_fit: 50,
      fetched: 1,
      warnings: [],
    },
  };
  responses["/digests/history"] = [];
  responses["/sources/gaps?"] = {
    items: [{ skill: "AWS", count: 1, examples: [] }],
  };
  render(<App />);
  await user.click(await button("Browse stored jobs and reports"));
  await user.click(await screen.findByRole("button", { name: "Developer" }));
  for (const name of [
    "Save",
    "Dismiss",
    "Score with Fast",
    "External application packages",
  ]) {
    expect(screen.queryByText(name)).toBeNull();
  }
  await user.click(screen.getByText("Skill gap history"));
  expect(await screen.findByText("AWS · 1 job")).toBeTruthy();
  await user.click(await button("Reports"));
  expect(
    await screen.findByRole("button", { name: /1 Watch for review/ }),
  ).toBeTruthy();
  await user.click(screen.getByText("Watch jobs (1)"));
  expect(screen.getByText("thin stack signal")).toBeTruthy();
  await user.click(await button("Review Watch jobs"));
  await screen.findByText("Developer");
  expect(
    (screen.getByLabelText("Discovery decision") as HTMLSelectElement).value,
  ).toBe("watch");
  expect(
    calls.every(
      (c) =>
        !c.body &&
        (/^\/(healthz|me|connection|digests|digests\/history)$/.test(c.path) ||
          c.path.startsWith("/sources/listings?") ||
          c.path.startsWith("/sources/gaps?")),
    ),
  ).toBe(true);
  await user.click(await button("Back to model setup"));
  expect(await button("Test & save")).toBeTruthy();
});

describe("Inbox scoring and resume builds", () => {
  const posting = {
    title: "Engineer",
    company: "Aspen",
    description: "Build APIs",
    url: "https://jobs.lever.co/aspen/1",
  };
  const detail = {
    ...posting,
    id: "j",
    extracted_json: {},
    description_plain: posting.description,
    score: {
      final_score: 80,
      breakdown_json: { filter_reasons: [], unknowns: [] },
    },
  };
  async function inbox() {
    const user = userEvent.setup();
    history.replaceState(null, "", "/shortlist");
    responses["/claims"] = [claim];
    responses["/sources/listings?view=inbox&offset=0&fit=eligible&sort=fit"] = {
      items: [
        {
          posting,
          id: "post",
          source: "Lever",
          last_seen: "2026-12-01T08:00:00Z",
        },
      ],
      more: false,
    };
    render(<App />);
    await user.click(await button("Engineer"));
    return user;
  }
  it("retains a build through both warning stages without generating on cancel", async () => {
    const user = await inbox();
    expect(
      screen.getByText(/Fast may score the job. Deep uses all résumé-approved/),
    ).toBeTruthy();
    responses["/jobs/manual"] = {
      stage: "preflight",
      warnings: ["level_excluded"],
      confirmation: "first",
    };
    await user.click(await button("Build resume"));
    await user.click(await button("Cancel"));
    await user.click(await button("Build resume"));
    responses["/jobs/manual"] = {
      stage: "extracted",
      warnings: ["canada_ineligible"],
      confirmation: "second",
    };
    await user.click(await button("Score and build resume"));
    await screen.findByText("canada ineligible");
    expect(calls.some((c) => c.path.includes("/tailor"))).toBe(false);
    responses["/jobs/manual"] = detail;
    await user.click(await button("Score and build resume"));
    await screen.findByTitle("ATS resume preview");
    expect(
      calls
        .filter((c) => c.path === "/jobs/manual")
        .map((c) => c.body?.confirmation),
    ).toEqual([undefined, undefined, "first", "second"]);
    expect(calls.filter((c) => c.path.includes("/tailor"))).toMatchObject([
      { path: "/jobs/j/tailor", method: "POST", body: undefined },
    ]);
  });
  it("opens a scored job without building a resume", async () => {
    const user = await inbox();
    responses["/jobs/manual"] = detail;
    await user.click(await button("Score with Fast"));
    await button("Resume history");
    expect(
      calls.some((c) => c.path.includes("/tailor") || c.path === "/master"),
    ).toBe(false);
  });
  it("drops the build intent if navigation leaves while scoring", async () => {
    const user = await inbox();
    let finish!: (value: unknown) => void;
    responses["/jobs/manual"] = new Promise((resolve) => {
      finish = resolve;
    });
    await user.click(await button("Build resume"));
    await user.click(await link("Experience"));
    expect(calls.find((c) => c.path === "/jobs/manual")?.signal?.aborted).toBe(
      true,
    );
    finish(detail);
    await waitFor(() => expect(screen.queryByText(/Scoring job/)).toBeNull());
    expect(calls.some((c) => c.path.includes("/tailor"))).toBe(false);
    expect(location.pathname).toBe("/experience");
  });
});
it("opens Digest after setup and starts, archives and reopens a discovered application", async () => {
  const user = userEvent.setup();
  const now = "2026-12-17T07:00:00Z";
  const posting = {
    title: "Engineer",
    company: "Aspen",
    description: "Make tools",
    url: "https://jobs.lever.co/aspen/1",
  };
  const detail = {
    ...posting,
    id: "j",
    description_plain: posting.description,
    extracted_json: {},
    application_state: "in_progress",
    score: {
      final_score: 80,
      breakdown_json: { filter_reasons: [], unknowns: [] },
    },
  };
  history.replaceState(null, "", "/");
  responses["/profile"] = { ...profile, version: 2 };
  responses["/claims"] = [claim];
  responses["/digests"] = {
    latest: null,
    next_at: now,
    preview: {
      start: now,
      end: now,
      matches: 0,
      new: 1,
      top: [],
      tokens: 0,
      usd: 0,
      min_fit: 50,
      fetched: 1,
      warnings: [],
      watch_count: 1,
    },
  };
  responses["/digests/history"] = [];
  responses[
    "/sources/listings?view=inbox&offset=0&decision=watch&fit=all&sort=fit"
  ] = {
    items: [{ posting, id: "post", source: "Lever", last_seen: now }],
    more: false,
  };
  responses["/jobs/manual"] = detail;
  render(<App />);
  await screen.findByRole("heading", { name: "Digest" });
  await screen.findByRole("heading", { name: "Morning digest" });
  expect(
    calls.some((c) =>
      [
        "/jobs",
        "/profile",
        "/claims",
        "/intake/documents",
        "/profile/locations",
      ].includes(c.path),
    ),
  ).toBe(false);
  expect(calls.filter((c) => c.path === "/ops/llm-usage?limit=0")).toHaveLength(
    1,
  );
  expect(location.pathname).toBe("/digest");
  await user.click(await button(/1 Watch for review/));
  await user.click(
    await screen.findByRole("button", { name: "Engineer" }, { timeout: 3500 }),
  );
  await user.click(await button("Build resume"));
  await screen.findByTitle("ATS resume preview", undefined, { timeout: 3500 });
  expect(calls.filter((c) => c.path.endsWith("/tailor"))).toHaveLength(1);
  await user.click(await button("Back to application"));
  const archived = { ...detail, application_state: "completed" };
  responses["/jobs"] = [archived];
  responses["/jobs/j/application"] = archived;
  const usageBeforeArchive = calls.filter((c) =>
    c.path.startsWith("/ops/llm-usage"),
  ).length;
  await user.click(await button("Archive application"));
  await screen.findByText("Archived applications");
  expect(calls.filter((c) => c.path.startsWith("/ops/llm-usage"))).toHaveLength(
    usageBeforeArchive,
  );
  responses["/jobs/j"] = archived;
  await user.click(await button(/Engineer/));
  responses["/jobs/j/application"] = detail;
  await user.click(await button("Reopen application"));
  await screen.findByText("Applications in progress");
  expect(
    calls
      .filter((c) => c.path.endsWith("/application"))
      .map((c) => c.body?.state),
  ).toEqual(["completed", "in_progress"]);
}, 10000);

it("distinguishes Full draft writers, master refreshes and archived usage", async () => {
  history.replaceState(null, "", "/usage");
  responses["/ops/llm-usage"] = {
    ...usage,
    recent_runs: [
      ["build_master", "v1"],
      ["tailor_resume", "v9"],
      ["tailor_resume", "v10"],
      ["tailor_resume", "v11"],
      ["tailor_resume:repair", "v12"],
    ].map(([task_type, prompt_version], id) => ({
      id,
      task_type,
      prompt_version,
      prompt_template: "Template " + prompt_version,
      cost_usd: "0.001",
      model_id: "local",
      slot: "deep",
    })),
  };
  render(<App />);
  await screen.findByText("Master resume");
  expect(screen.getByText("tailor resume")).toBeTruthy();
  expect(screen.getAllByText("Full draft writer")).toHaveLength(2);
  expect(screen.getByText("Full draft writer · repair")).toBeTruthy();
  expect(screen.getByText("Template v9")).toBeTruthy();
  expect(screen.getByText("Template v12")).toBeTruthy();
  expect(
    calls.some((c) => c.path.includes("/tailor") || c.path === "/master"),
  ).toBe(false);
});

it("identifies reached limits and shows meters only for positive caps", async () => {
  const user = userEvent.setup();
  responses["/ops/llm-usage"] = {
    ...usage,
    daily_usd_cap: null,
    max_daily_requests: 0,
    max_daily_tokens: 500,
  };
  render(<App />);
  await screen.findByText(
    /Workspace limit reached · Daily tokens, Daily requests/,
  );
  await user.click(await button("View usage"));
  expect(location.pathname).toBe("/usage");
  const meters = screen.getAllByRole("progressbar");
  expect(meters).toHaveLength(2);
  expect(
    screen
      .getByRole("progressbar", { name: "Daily tokens" })
      .getAttribute("value"),
  ).toBe("500");
  expect(screen.getAllByText("Limit reached")).toHaveLength(2);
  expect(screen.getByText("/ Unlimited")).toBeTruthy();
  expect(screen.queryByText("View usage")).toBeNull();
});

it("saves unlimited workspace caps without resetting previously unlimited fields", async () => {
  const user = userEvent.setup();
  responses["/connection"] = {
    ...firstRun,
    ready: true,
    has_key: true,
    problem: null,
    max_daily_tokens: null,
    tested_ids: ["p1"],
  };
  responses["/ops/llm-usage"] = { ...usage, max_daily_tokens: null };
  render(<App />);
  await user.click(await link("Usage"));
  expect(await screen.findByText("/ Unlimited")).toBeTruthy();
  await user.click(await link("Settings"));
  await user.click(await button("Models & system"));
  expect(screen.queryByText(/Workspace limit reached/)).toBeNull();
  await user.click(await button("Model connection"));
  await user.click(await screen.findByLabelText("Unlimited: Requests per day"));
  await user.click(screen.getByLabelText("Unlimited: Daily USD"));
  await user.click(await button("Save changes"));
  await waitFor(() =>
    expect(
      calls.find((c) => c.path === "/connection" && c.body)?.body,
    ).toMatchObject({
      max_daily_requests: null,
      max_daily_tokens: null,
      daily_usd_cap: null,
      monthly_usd_cap: "10",
    }),
  );
});

it("saves limits on a known provider without requesting test consent", async () => {
  const user = userEvent.setup();
  responses["/connection"] = {
    ...firstRun,
    ready: true,
    has_key: true,
    problem: null,
    max_daily_requests: 7,
    tested_ids: ["p1"],
  };
  render(<App />);
  await user.click(await link("Settings"));
  await user.click(await button("Models & system"));
  await user.click(await button("Model connection"));
  const requests = await screen.findByLabelText("Requests per day");
  await user.clear(requests);
  await user.type(requests, "17");
  expect(screen.queryByText(/I agree/)).toBeNull();
  const save = await button("Save changes");
  await waitFor(() => expect(save.disabled).toBe(false));
  await user.click(save);
  await waitFor(() =>
    expect(
      calls.find((c) => c.path === "/connection" && c.body)?.body,
    ).toMatchObject({ consent: false, max_daily_requests: "17" }),
  );
});

it("opens Digest for a new workspace and separates settings from activity", async () => {
  history.replaceState(null, "", "/");
  responses["/sources/runs"] = { worker: "online", runs: [] };
  responses["/digests/history"] = [];
  const user = userEvent.setup();
  render(<App />);
  await screen.findByRole("heading", { name: "Digest" });
  expect(
    screen
      .getAllByRole("link")
      .filter((a) => a.closest("nav"))
      .map((a) => [a.textContent, a.getAttribute("href")]),
  ).toEqual([
    ["Digest", "/digest"],
    ["Shortlist", "/shortlist"],
    ["Experience", "/experience"],
    ["Settings", "/settings"],
    ["Usage", "/usage"],
  ]);
  expect(screen.queryByText("Digest delivery")).toBeNull();
  await user.click(await button("Open Experience"));
  expect(location.pathname).toBe("/experience");
  await user.click(await link("Settings"));
  await user.click(await button("Models & system"));
  expect(await button("Model connection")).toBeTruthy();
  expect(screen.queryByText("Recent model runs")).toBeNull();
  await user.click(await link("Usage"));
  for (const name of [
    "Discovery runs",
    "Digest delivery",
    "Recent model runs",
  ]) {
    expect(await screen.findByRole("heading", { name })).toBeTruthy();
  }
  expect(screen.queryByRole("button", { name: "Model connection" })).toBeNull();
});

it.each([
  ["/jobs#q=nurse", "/shortlist#q=nurse", "Shortlist"],
  ["/profile/experience", "/experience/skills", "Experience"],
  ["/sources/models", "/settings/models", "Settings"],
])(
  "preserves the destination of old bookmarks at %s",
  async (oldPath, newPath, page) => {
    history.replaceState(null, "", oldPath);
    render(<App />);
    await screen.findByRole("heading", { name: page, level: 1 });
    expect(location.pathname + location.hash).toBe(newPath);
    expect((await link(page)).getAttribute("href")).toBe(newPath);
  },
);

it("pages through the archive without fetching claims, documents or the full job collection", async () => {
  history.replaceState(null, "", "/shortlist/archive");
  responses["/jobs"] = Array.from({ length: 21 }, (_, i) => ({
    id: String(i),
    title: "Developer " + (i + 1),
    company: "Lake",
    application_state: "completed",
    score: { final_score: 80 },
  }));
  const user = userEvent.setup();
  render(<App />);
  await screen.findByText("Page 1 of 2");
  expect(screen.queryByText("Developer 21")).toBeNull();
  await user.click(await button("Next"));
  await screen.findByText("Developer 21");
  expect(screen.queryByText("Developer 1")).toBeNull();
  expect(
    calls.filter((c) => c.path.startsWith("/jobs/page?")).map((c) => c.path),
  ).toEqual([
    "/jobs/page?view=archive&offset=0&limit=20",
    "/jobs/page?view=archive&offset=20&limit=20",
  ]);
  expect(
    calls.some((c) =>
      ["/jobs", "/claims", "/intake/documents"].includes(c.path),
    ),
  ).toBe(false);
});

it("shows Digest counts while Experience is unavailable, then retries only on demand", async () => {
  history.replaceState(null, "", "/digest");
  responses["/me/summary"] = { claims: 3, unconfirmed: 2, has_criteria: true };
  responses["/claims"] = new Response("Failed", { status: 500 });
  const user = userEvent.setup();
  render(<App />);
  await screen.findByText(/2 details need/);
  expect(calls.some((c) => c.path === "/claims")).toBe(false);
  await user.click(await link("Experience"));
  await screen.findByText("Couldn’t load experience details.");
  responses["/claims"] = [claim];
  await user.click(await button("Try again"));
  await screen.findByText("1 confirmed detail");
  expect(calls.filter((c) => c.path.startsWith("/ops/llm-usage"))).toHaveLength(
    1,
  );
});

it("coalesces refreshes and loads an estimated run's template once on expansion", async () => {
  history.replaceState(null, "", "/usage");
  responses["/ops/llm-usage"] = {
    ...usage,
    recent_runs: [
      {
        id: "r1",
        task_type: "extract_claims",
        prompt_version: "v1",
        prompt_available: true,
        cost_usd: "0",
        model_id: "test",
        diagnostics: { usage_estimated: true, output_limit: 1000 },
      },
    ],
  };
  const template = "/ops/llm-usage/r1/prompt";
  responses[template] = { template: "Only the base prompt" };
  const user = userEvent.setup();
  render(<App />);
  await screen.findByText("Estimated usage");
  expect(calls.some((c) => c.path === template)).toBe(false);
  const toggle = screen.getByText(/View prompt/);
  await user.click(toggle);
  await screen.findByText("Only the base prompt");
  await user.click(toggle);
  await user.click(toggle);
  expect(calls.filter((c) => c.path === template)).toHaveLength(1);
  const usageCalls = () =>
    calls.filter((c) => c.path === "/ops/llm-usage?templates=false");
  expect(usageCalls()).toHaveLength(1);
  await user.click(await button("Refresh"));
  await waitFor(() => expect(usageCalls()).toHaveLength(2));
  responses["/ops/llm-usage"] = new Promise(() => {});
  usageChanged();
  usageChanged();
  expect(usageCalls()).toHaveLength(3);
});

it("opens an archived submitted version from model setup without provider calls", async () => {
  responses["/connection"] = firstRun;
  const job = {
    id: "j",
    title: "Platform engineer",
    company: "Spruce",
    application_state: "completed",
    outcomes: { applied: "2026-01-01" },
    package_built: true,
    submitted_variant_id: "variant",
    submitted_version: 1,
    tracking_revision: 1,
    description_plain: "Build applications",
    extracted_json: {},
    score: {
      profile_version: 1,
      final_score: 80,
      breakdown_json: { filter_reasons: [], unknowns: [] },
    },
  };
  responses["/jobs"] = [job];
  responses["/jobs/j"] = job;
  responses["/jobs/j/variants"] = [
    { ...resume, id: "later", version_num: 2 },
    resume,
  ];
  responses["/variants/variant"] = resume;
  const user = userEvent.setup();
  render(<App />);
  await user.click(await button("Open applications without a provider"));
  await user.click(await button("Archive"));
  await user.click(await button(/Platform engineer/));
  await user.click(await button(/submitted.*v1/i));
  await screen.findByTitle("ATS resume preview");
  expect(calls.some((c) => c.path === "/variants/variant")).toBe(true);
  expect(calls.some((c) => c.path === "/variants/later")).toBe(false);
  expect(
    calls.some((c) => c.path.startsWith("/ops/") || c.method === "POST"),
  ).toBe(false);
  expect(screen.queryByRole("button", { name: "Build resume" })).toBeNull();
});
