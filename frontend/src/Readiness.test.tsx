import { afterEach, it, expect, vi } from "vitest";
import {
  cleanup,
  render,
  screen,
  fireEvent,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { BuildEstimate, JobReadiness } from "./JobReadiness";
import { useResumeBuild } from "./ResumeBuild";
import type { Job, Claim } from "./api";

const roles = [
  {
    id: "role",
    employer_or_context: "Lake",
    kind: "heading",
    claim_text: "Backend developer",
    category: "role",
    verified_by_user: true,
  },
] as Claim[];
const job = {
  id: "example",
  score: {
    profile_version: 2,
    breakdown_json: {
      qualification: 0,
      preference_fit: 60,
      required: { matches: {}, gaps: ["SQL"] },
    },
  },
} as Job;
const noDrafts: string[] = [];
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  history.replaceState(null, "", "/");
});

it("explains changed skill matches and links a missing duty to a chosen project locally", async () => {
  const user = userEvent.setup();
  const navigate = vi.fn();
  const fetch = vi.fn(async () =>
    Response.json({
      profile_version: 3,
      items: [
        { label: "Design APIs", available: "missing", priority: "required" },
        {
          label: "SQL",
          available: "demonstrated",
          priority: "required",
          example: "Used SQL at Lake",
        },
      ],
      fit: {
        qualification: 100,
        preference_fit: 70,
        filter_reasons: [],
        required: { matched: ["SQL"], partial: [], missing: [] },
        preferred: { matched: [], partial: [], missing: [] },
      },
      estimate: { tokens: 5000, usd: null },
      complete: true,
    }),
  );
  vi.stubGlobal("fetch", fetch);
  render(
    <JobReadiness
      job={job}
      claims={roles}
      profileVersion={3}
      active
      navigate={navigate}
    />,
  );
  await user.click(await screen.findByText("Compare current fit with intake"));
  expect(screen.getByText("SQL · missing → matched")).toBeTruthy();
  await user.click(screen.getByText(/Résumé evidence/));
  expect(screen.getByText(/Used SQL at Lake/)).toBeTruthy();
  expect(screen.getByText(/no metered price available/)).toBeTruthy();
  await user.selectOptions(screen.getByRole("combobox"), "role");
  await user.click(
    screen.getByRole("button", { name: "Strengthen this experience" }),
  );
  expect(navigate).toHaveBeenCalledWith("/experience/skills#strengthen=role");
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(fetch).toHaveBeenCalledWith(
    "/api/jobs/example/readiness",
    expect.objectContaining({ method: "GET" }),
  );
});

function Build() {
  const { controls, built, buildResume } = useResumeBuild(
    "example",
    () => {},
    noDrafts,
  );
  return (
    <>
      {controls}
      <button onClick={() => buildResume("example")}>Start</button>
      {built && <span>Built {built.id}</span>}
    </>
  );
}
const running = {
  id: "ticket",
  job_id: "example",
  stage: "writer",
  status: "running",
};
it("requests one background build, then retrieves the saved result by ID", async () => {
  history.replaceState(null, "", "/shortlist/example/tailor");
  let started = false;
  const fetch = vi.fn(async (url: string, init: RequestInit) => {
    if (url.endsWith("/tailor")) {
      expect(new Headers(init.headers).get("Prefer")).toBe("respond-async");
      started = true;
      return Response.json(running, { status: 202 });
    }
    if (url.endsWith("/variants/final"))
      return Response.json({ id: "final", job_id: "example" });
    return Response.json({
      build: started
        ? { ...running, status: "completed", variant_id: "final" }
        : null,
    });
  });
  vi.stubGlobal("fetch", fetch);
  render(<Build />);
  fireEvent.click(screen.getByText("Start"));
  await screen.findByText(/Writing résumé/);
  await screen.findByText("Built final", {}, { timeout: 4000 });
  expect(
    fetch.mock.calls.filter(([, init]) => init.method === "POST"),
  ).toHaveLength(1);
});

it("reconnects to an existing build and cancels that attempt without resubmitting", async () => {
  let cancelled = false;
  const fetch = vi.fn(async (url: string, init: RequestInit) => {
    if (init.method === "POST") {
      cancelled = url.endsWith("/jobs/example/builds/ticket/cancel");
      return Response.json({ ...running, status: "cancelled" });
    }
    return Response.json({
      build: { ...running, status: cancelled ? "cancelled" : "running" },
    });
  });
  vi.stubGlobal("fetch", fetch);
  render(<Build />);
  fireEvent.click(await screen.findByRole("button", { name: "Cancel build" }));
  await waitFor(() => expect(cancelled).toBe(true));
  await screen.findByText(/Last build cancelled/, {}, { timeout: 4000 });
  expect(
    fetch.mock.calls.filter(([, init]) => init.method === "POST"),
  ).toHaveLength(1);
});

it("stops watching a completed build even if the saved version cannot be opened", async () => {
  let checks = 0;
  const fetch = vi.fn(async (url: string) => {
    if (url.endsWith("/variants/final"))
      return new Response(null, { status: 503 });
    return Response.json({
      build:
        ++checks === 1
          ? running
          : { ...running, status: "completed", variant_id: "final" },
    });
  });
  vi.stubGlobal("fetch", fetch);
  render(<Build />);
  await screen.findByText(/New résumé saved/, {}, { timeout: 4000 });
  expect(screen.queryByText("Cancel build")).toBeNull();
  expect(screen.queryByText("Reconnect")).toBeNull();
  expect(
    fetch.mock.calls.filter(([url]) => url.endsWith("/variants/final")),
  ).toHaveLength(1);
});

it("distinguishes the Deep estimate from optional scoring in Inbox", async () => {
  const fetch = vi.fn(async () =>
    Response.json({ estimate: { tokens: 4200, usd: "0.015000" } }),
  );
  vi.stubGlobal("fetch", fetch);
  render(<BuildEstimate listing="listing" active />);
  await screen.findByText(/Fast scoring, if needed, is additional/);
  expect(screen.getByText(/0.0150 USD/)).toBeTruthy();
  expect(fetch).toHaveBeenCalledWith(
    "/api/jobs/listings/listing/estimate",
    expect.objectContaining({ method: "GET" }),
  );
});
