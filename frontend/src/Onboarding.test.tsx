import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ProfilePage } from "./Profile";
import { App } from "./App";
import { Data } from "./api";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("keeps edits across questions and imports text before saving or extracting", async () => {
  const user = userEvent.setup();
  const profile = {
    version: 1,
    preferences: {
      criteria: {
        version: 1,
        title_include: ["developer"],
        title_exclude: [],
        level_reject: [],
        level_bands: [],
        core: [
          { name: "React", pattern: "react" },
          { name: "SQL", pattern: "sql" },
        ],
        adjacent: [],
        gaps: [],
        requirements: [],
        allow_cities: [],
        match_min_core_hits: 2,
        match_min_score: 68,
      },
      target_roles: [],
      target_locations: [],
      work_modes: [],
      blocked_terms: [],
      blocked_companies: [],
      dealbreakers: [],
      canada_remote_ok: true,
    },
    expanded_roles: {},
    skill_aliases: {},
  };
  const request = vi.fn(async (path: string, _init: RequestInit) => {
    if (path === "/api/profile") return Response.json(profile);
    if (path === "/api/intake/read-file")
      return Response.json({ text: "Imported text" });
    return Response.json({});
  });
  vi.stubGlobal("fetch", request);
  vi.stubGlobal("scrollTo", vi.fn());
  render(
    <ProfilePage
      data={{ profile, locations: [], docs: [], claims: [] } as unknown as Data}
      patch={vi.fn()}
      run={(_, fn) => void fn()}
      next={vi.fn()}
    />,
  );
  await user.click(screen.getByRole("button", { name: "Job Preferences" }));
  const radius = screen.getByLabelText(/Commute radius/);
  await user.type(radius, "0");
  await user.click(screen.getByText("Guide me through setup"));
  const next = () => user.click(screen.getByText("Next question"));
  await next();
  expect(screen.getByText(/Question 2 of/)).toBeTruthy();
  await next();
  expect(screen.getByText(/Question 2 of/)).toBeTruthy();
  await user.clear(radius);
  await next();
  await next();
  await user.type(screen.getByLabelText("Minimum annual salary (CAD)"), "85K");
  await next();
  await user.click(screen.getByText("Back"));
  expect(screen.getByDisplayValue("85K")).toBeTruthy();
  await next();
  await next();
  await user.click(screen.getByText(/Save & continue/));
  const save = request.mock.calls.find(([path]) => path === "/api/profile")!;
  expect(JSON.parse(String(save[1].body)).preferences.min_salary_cad).toBe(
    "85K",
  );
  expect(JSON.parse(String(save[1].body)).preferences.criteria).toEqual(
    profile.preferences.criteria,
  );
  await user.click(screen.getByText("Yes, use my résumé"));
  const file = new File(["sample"], "resume.pdf", { type: "application/pdf" });
  await user.upload(await screen.findByLabelText(/Import PDF or DOCX/), file);
  expect(await screen.findByDisplayValue("Imported text")).toBeTruthy();
  expect(request.mock.calls.at(-1)?.[1].body).toBe(file);
  await user.type(screen.getByLabelText("Resume text"), " edited");
  expect(request.mock.calls.filter(([, init]) => init.body)).toHaveLength(2);
});

it("uses the server challenge to sign in and revokes the session on lock", async () => {
  const user = userEvent.setup();
  vi.stubGlobal("scrollTo", vi.fn());
  vi.stubGlobal("location", new URL("https://shortlist.example"));
  let signed = false;
  const request = vi.fn(async (path: string, _init: RequestInit) => {
    if (path === "/api/auth/login" || path === "/api/auth/logout") {
      signed = path.endsWith("login");
      return new Response(null, { status: 204 });
    }
    if (path === "/api/me" && !signed)
      return Response.json(
        { detail: "Sign in" },
        { status: 401, headers: { "WWW-Authenticate": "ShortlistPassword" } },
      );
    if (path === "/api/me") return Response.json({ auth_mode: "password" });
    if (path === "/api/connection") return Response.json({ ready: true });
    if (path === "/api/profile")
      return Response.json({
        version: 1,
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
      });
    if (path === "/api/digests") {
      const now = new Date().toISOString();
      return Response.json({
        latest: null,
        next_at: now,
        preview: {
          start: now,
          end: now,
          matches: 0,
          new: 0,
          top: [],
          tokens: 0,
          usd: 0,
          min_fit: 50,
          fetched: 0,
        },
      });
    }
    if (path.includes("llm-usage"))
      return Response.json({
        daily_cost_usd: "0",
        daily_usd_cap: "2",
        daily_tokens: 0,
        daily_requests: 0,
        recent_runs: [],
      });
    return Response.json([]);
  });
  vi.stubGlobal("fetch", request);
  render(<App />);
  await user.type(await screen.findByLabelText("Password"), "example");
  await user.click(screen.getByText("Unlock"));
  await user.click(await screen.findByText("Lock"));
  await screen.findByLabelText("Password");
  expect(signed).toBe(false);
  expect(
    request.mock.calls.every(
      ([, options]) =>
        !new Headers(options.headers).has("X-Shortlist-Passcode"),
    ),
  ).toBe(true);
});
