import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "./App";
import { unlock } from "./api";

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
const bullet = {
  id: "b1",
  eligible: true,
  originals: [claim],
  proposed_text: "Built APIs",
  employer_or_context: "Lake",
  issues: [],
};
const draft = {
  id: "variant",
  version_num: 1,
  kind: "draft",
  job_id: "j",
  profile_version: 1,
  gap_flags_json: ["Rust unavailable"],
  validation_report_json: {
    bullets: [
      bullet,
      { ...bullet, id: "b2", eligible: false, issues: ["unverified_metric"] },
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
  "/profile": profile,
  "/ops/llm-usage": usage,
  "/intake/documents": [],
  "/claims": [],
  "/jobs": [],
  "/intake/scrub-preview": preview,
  "/intake/documents/doc/redaction": {
    ...preview,
    redacted_text: "Built APIs.",
    redacted_sha256: "edited",
  },
  "/intake/documents/doc/confirm": { confirmed_at: "today" },
  "/intake/extract-claims": { claims: [{ ...claim, verified_by_user: false }] },
  "/claims/C1/verify": claim,
  "/jobs/j/variants": [],
  "/jobs/j/tailor": draft,
  "/variants/variant/render": {
    ...draft,
    id: "export",
    kind: "export",
    rendered_html: "<h1>Resume</h1>",
    rendered_markdown: "# Resume",
  },
};
const calls: {
  path: string;
  body?: Record<string, unknown>;
  headers: Headers;
}[] = [];
let responses: Record<string, unknown>;
const button = (name: string | RegExp) =>
  screen.findByRole<HTMLButtonElement>("button", { name });
beforeEach(() => {
  responses = { ...data };
  vi.stubGlobal("scrollTo", vi.fn());
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit) => {
      const path = url.slice(4);
      calls.push({
        path,
        body: init.body ? JSON.parse(String(init.body)) : undefined,
        headers: new Headers(init.headers),
      });
      const res = responses[path];
      if (res instanceof Response) return res.clone();
      return Response.json(res ?? { detail: "Unexpected endpoint" }, {
        status: res ? 200 : 404,
      });
    }),
  );
});
afterEach(() => {
  cleanup();
  unlock("");
  calls.length = 0;
  vi.unstubAllGlobals();
});

describe("Profile and claims", () => {
  it("requires fresh consent after each edit and sends the saved hash before verifying", async () => {
    const user = userEvent.setup();
    render(<App />);
    await user.click(await button(/Save & continue/));
    await user.type(
      await screen.findByRole("textbox", { name: "Full name" }),
      "Alex",
    );
    await user.type(
      screen.getByRole("textbox", { name: "Resume text" }),
      "Alex built APIs",
    );
    await user.click(await button("Preview redactions"));
    const extract = await button("Extract claims");
    expect(extract.disabled).toBe(true);
    const consent = screen.getByRole("checkbox", { name: /I reviewed/ });
    await user.click(consent);
    await user.type(
      screen.getByRole("textbox", { name: "Redacted text" }),
      ".",
    );
    expect(extract.disabled).toBe(true);
    expect(calls.some((c) => c.path.endsWith("extract-claims"))).toBe(false);
    await user.click(consent);
    await user.click(extract);
    await user.click(await button("Verify claim"));
    expect(await button("Unverify")).toBeTruthy();
    const intake = calls.filter((c) => c.path.startsWith("/intake/") && c.body);
    expect(intake.map((c) => c.path.split("/").pop())).toEqual([
      "scrub-preview",
      "redaction",
      "confirm",
      "extract-claims",
    ]);
    expect(intake.at(-1)?.body).toEqual({
      source_doc_id: "doc",
      confirm_redaction_reviewed: true,
      redacted_sha256: "edited",
    });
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
        .find((c) => c.path === "/claims")
        ?.headers.get("X-Shortlist-Passcode"),
    ).toBe("synthetic");
    expect(screen.queryByText("Search preferences")).toBeNull();
  });
});
describe("Draft approval", () => {
  async function start() {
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
    await user.click(await button("Tailor"));
    await user.selectOptions(
      screen.getByRole("combobox", { name: /Target job/ }),
      "j",
    );
    const generate = await button("Generate draft");
    await waitFor(() => expect(generate.matches(":disabled")).toBe(false));
    await user.click(generate);
    return user;
  }
  it("locks blocked items and renders only selected IDs in a sandboxed print frame", async () => {
    const user = await start();
    const create = await button("Create export");
    expect(create.disabled).toBe(true);
    expect(
      screen.getByRole<HTMLInputElement>("checkbox", { name: /Approve b2/ })
        .disabled,
    ).toBe(true);
    await user.click(screen.getByRole("checkbox", { name: /Approve b1/ }));
    await user.click(create);
    const frame = await screen.findByTitle("ATS resume preview");
    expect(frame.getAttribute("sandbox")).toBe(
      "allow-same-origin allow-modals",
    );
    expect(frame.getAttribute("srcdoc")).toContain("default-src 'none'");
    expect(calls.find((c) => c.path.endsWith("/render"))?.body).toEqual({
      approved_bullet_ids: ["b1"],
      contact_source_doc_id: null,
    });
  });
  it("requires a new review after evidence changes", async () => {
    responses["/variants/variant/render"] = Response.json(
      { detail: "Changed" },
      { status: 409 },
    );
    const user = await start();
    await user.click(
      await screen.findByRole("checkbox", { name: /Approve b1/ }),
    );
    await user.click(await button("Create export"));
    expect(await screen.findByText(/Evidence has changed/)).toBeTruthy();
    expect(screen.queryByTitle("ATS resume preview")).toBeNull();
  });
  it("explains a blocked budget without creating a draft", async () => {
    responses["/jobs/j/tailor"] = Response.json(
      { detail: "cap" },
      { status: 429 },
    );
    await start();
    expect((await screen.findByRole("alert")).textContent).toContain("budget");
    expect(screen.queryByText("Create export")).toBeNull();
  });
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
  await user.click(await button("Jobs"));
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
  expect(await screen.findByText("Gaps · Rust")).toBeTruthy();
  expect(calls.find((c) => c.path === "/jobs/manual")?.body).toEqual({
    title: "Developer",
    company: "Lake",
    description: "Build APIs",
    url: null,
  });
  await user.click(await button("Ranked jobs"));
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
  await user.click(await button("Edit"));
  const input = screen.getByRole("textbox", { name: "Claim text" });
  await user.clear(input);
  await user.type(input, "Edited");
  await user.click(await button("Save as draft"));
  expect(await button("Verify claim")).toBeTruthy();
  expect(
    calls.find((c) => c.path === "/claims/C1")?.body?.verified_by_user,
  ).toBe(false);
});
