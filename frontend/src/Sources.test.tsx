import { DiscoveryRuns } from "./Discovery";
import { afterEach, it, expect, vi } from "vitest";
import { render, screen, cleanup, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Sources, sourceOf } from "./Sources";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it("saves a company follow, pauses its source and supports unfollowing", async () => {
  const user = userEvent.setup();
  const board = { name: "Pine", url: "https://jobs.lever.co/pine" };
  let preferences = {
    version: 0,
    schedule: { enabled: false, at: "02:30", timezone: "America/Toronto" },
    disabled: [],
    followed: [],
    followed_only: false,
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url, init) => {
      if (url === "/api/sources/runs")
        return Response.json({ worker: "online", runs: [] });
      expect(url).toBe("/api/sources");
      if (init.method === "PUT")
        preferences = {
          ...JSON.parse(init.body),
          version: preferences.version + 1,
        };
      return Response.json({
        preferences,
        catalog: [board],
        hosts: { "jobs.lever.co": "Lever" },
      });
    }),
  );
  render(<Sources run={(_, fn) => void fn()} />);
  await user.click(await screen.findByRole("button", { name: "Follow Pine" }));
  await screen.findByRole("button", { name: "Unfollow Pine" });
  expect(preferences.followed).toEqual([board]);
  await user.click(screen.getByLabelText("Lever"));
  await screen.findByText(/Source disabled/);
  await user.click(screen.getByLabelText("Search only companies I follow"));
  await waitFor(() => expect(preferences.followed_only).toBe(true));
  await user.click(screen.getByRole("button", { name: "Unfollow Pine" }));
  await screen.findByRole("button", { name: "Follow Pine" });
  expect(preferences.followed).toEqual([]);
});

it("preserves unsaved digest settings and polls only on schedules", async () => {
  const user = userEvent.setup();
  const request = vi.fn(async (url: string) =>
    Response.json(
      url === "/api/sources"
        ? {
            preferences: {
              version: 1,
              disabled: [],
              followed: [],
              schedule: {},
            },
            catalog: [],
            hosts: {},
          }
        : { at: "08:00", timezone: "UTC", min_fit: 55, limit: 5, mail: null },
    ),
  );
  vi.stubGlobal("fetch", request);
  render(<Sources run={(_, fn) => void fn()} />);
  await user.click(await screen.findByText("Digest & email"));
  const fit = await screen.findByLabelText("Minimum fit");
  await user.clear(fit);
  await user.type(fit, "7");
  await user.click(screen.getByText("Boards & feeds"));
  await user.click(screen.getByText("Digest & email"));
  expect((screen.getByLabelText("Minimum fit") as HTMLInputElement).value).toBe(
    "7",
  );
  expect(request.mock.calls.map(([url]) => url)).toEqual([
    "/api/sources",
    "/api/digests/settings",
  ]);
});

it("saves a local schedule, queues a check and shows its result", async () => {
  const user = userEvent.setup();
  let preferences = {
    version: 0,
    disabled: [],
    followed: [],
    followed_only: false,
    schedule: { enabled: false, at: "02:30", timezone: "America/Toronto" },
  };
  let queued = false;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url, init) => {
      if (url === "/api/sources/runs") {
        if (init.method === "POST") {
          queued = true;
          return Response.json({ id: "one" });
        }
        return Response.json({
          worker: "online",
          next_at: preferences.schedule.enabled ? "2026-11-01T07:30:00Z" : null,
          runs: queued
            ? [
                {
                  id: "one",
                  queued_at: "2026-10-31T07:30:00Z",
                  trigger: "manual",
                  status: "completed",
                  report: { boards: 4, feeds: 2, sources: ["Lever"] },
                },
              ]
            : [],
        });
      }
      if (init.method === "PUT") preferences = JSON.parse(init.body);
      return Response.json({ preferences, catalog: [], hosts: {} });
    }),
  );
  render(<Sources run={(_, fn) => void fn()} />);
  await user.click(
    await screen.findByRole("button", { name: "Search & schedules" }),
  );
  await screen.findByText("Worker online");
  await user.click(screen.getByLabelText("Default schedule"));
  await user.selectOptions(screen.getByLabelText("Time zone"), "UTC");
  await user.click(screen.getByRole("button", { name: "Save schedule" }));
  await screen.findByText(/Next run.*UTC/);
  expect(preferences.schedule).toEqual({
    enabled: true,
    at: "02:30",
    timezone: "UTC",
  });
  await user.click(screen.getByRole("button", { name: "Run now" }));
  expect(screen.queryByText("Discovery runs")).toBeNull();
  render(<DiscoveryRuns run={(_, fn) => void fn()} />);
  await screen.findByText("Manual · completed");
  expect(fetch).toHaveBeenCalledWith(
    "/api/sources/runs",
    expect.objectContaining({
      method: "POST",
      keepalive: true,
      signal: undefined,
    }),
  );
  expect(screen.getByText(/4 boards · 2 feeds/)).toBeTruthy();
});

it("explains the remaining workspace allowance and preview deferrals", async () => {
  const user = userEvent.setup();
  vi.stubGlobal("fetch", async (url: string) => {
    if (url === "/api/sources/runs")
      return Response.json({
        worker: "online",
        fast_enabled: true,
        allowance: {
          requests_left: 3,
          discovery_left: 70,
          workspace_left: 3,
          tokens_left: 1200,
          output_reserve: 4096,
          discovery_usd_left: 0.5,
          daily_usd_left: 1,
          monthly_usd_left: 4,
        },
        runs: [
          {
            id: "review",
            trigger: "ranking",
            queued_at: "2026-12-19T00:00:00Z",
            status: "partial",
            report: {
              kind: "discovery",
              results: [],
              ranking: {
                mode: "opportunity",
                count: 4411,
                filtered: 3833,
                computed: 295,
                full: 34,
                reviewed: 261,
                cached: 0,
                pending: 317,
                sources: {},
                clarification: 301,
                clarification_reviewed: 120,
                clarification_reasons: { confirm_salary: 301 },
                fallback: "budget",
                cap: "discovery_requests",
              },
            },
          },
          {
            id: "sources",
            last_fast_error: "http_503",
            trigger: "manual",
            queued_at: "2026-12-18T10:00:00Z",
            status: "partial",
            report: {
              kind: "discovery",
              new: 2,
              seen: 2,
              boards: 2,
              ranking: { mode: "opportunity", fallback: "fast_unavailable" },
              results: [
                { company: "Example", source: "example", error: "timeout" },
                {
                  company: "Other",
                  source: "other",
                  new: 2,
                  seen: 2,
                  skipped: 3,
                },
              ],
            },
          },
          {
            id: "preview",
            trigger: "ranking",
            queued_at: "2026-12-18T00:00:00Z",
            status: "completed",
            report: {
              kind: "discovery",
              preview: true,
              results: [],
              ranking: {
                count: 20,
                section_history: {
                  structured_titles: 12,
                  repeated_sections: 8,
                  protected_sections: 6,
                  limited: false,
                },
                filtered: 2,
                cached: 0,
                pending: 18,
                selected: 12,
                deferred: 6,
                requests: 12,
                today_slots: 3,
                deferred_reasons: { similarity: 1, watch: 2, budget: 3 },
              },
            },
          },
        ],
      });
    return Response.json({
      preferences: {
        version: 0,
        disabled: [],
        followed: [],
        followed_only: false,
        schedule: { enabled: false, at: "02:30", timezone: "UTC" },
      },
      catalog: [],
      hosts: {},
    });
  });
  render(<Sources run={(_, fn) => void fn()} />);
  await user.click(
    await screen.findByRole("button", { name: "Search & schedules" }),
  );
  await screen.findByText(/Up to 3 requests left/);
  expect(screen.getByText(/Not enough tokens/)).toBeTruthy();
  render(<DiscoveryRuns run={(_, fn) => void fn()} />);
  expect(
    await screen.findByText(/Repeated sections · 8.*content checks · 6/),
  ).toBeTruthy();
  expect(
    screen.getByText(
      /261 unique jobs reviewed · 317 pending · 34 full reviews/,
    ),
  ).toBeTruthy();
  expect(
    screen.getByText(/301 need clarification · 120 of these already reviewed/),
  ).toBeTruthy();
  expect(
    screen.getByText(/Last recorded attempt · Fast returned HTTP 503/),
  ).toBeTruthy();
  expect(screen.getByText(/301 need confirmation of salary/)).toBeTruthy();
  expect(
    screen.getByText(
      /Discovery or workspace limit reached.*Discovery daily requests/,
    ),
  ).toBeTruthy();
  expect(
    screen.getByText(/1 source failed. 3 postings were skipped/),
  ).toBeTruthy();
  expect(
    screen.getByText(
      /1 below cutoff.*2 Watch excluded.*3 over request allowance/,
    ),
  ).toBeTruthy();
});

it("filters the catalog by provider, deduplicates EU hosts and bulk imports boards", async () => {
  const user = userEvent.setup();
  const catalog = [
    { name: "Alpha", url: "https://job-boards.greenhouse.io/alpha" },
    { name: "Beta", url: "https://apply.workable.com/beta" },
  ];
  let preferences = {
    version: 0,
    disabled: [],
    followed: [],
    followed_only: false,
    schedule: { enabled: false, at: "02:30", timezone: "America/Toronto" },
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url, init) => {
      if (url === "/api/sources/runs")
        return Response.json({ worker: "online", runs: [] });
      if (init.method === "PUT")
        preferences = {
          ...JSON.parse(init.body),
          version: preferences.version + 1,
        };
      return Response.json({
        preferences,
        catalog,
        hosts: {
          "job-boards.greenhouse.io": "Greenhouse",
          "job-boards.eu.greenhouse.io": "Greenhouse",
          "apply.workable.com": "Workable",
          "jobs.dayforcehcm.com": "Dayforce",
        },
      });
    }),
  );
  render(<Sources run={(_, fn) => void fn()} />);
  await screen.findByRole("button", { name: "Follow Alpha" });
  expect(screen.getAllByLabelText("Greenhouse")).toHaveLength(1);
  expect(screen.getByLabelText("Himalayas")).toBeTruthy();
  await user.selectOptions(screen.getByLabelText("Provider"), "Workable");
  expect(screen.queryByRole("button", { name: "Follow Alpha" })).toBeNull();
  expect(screen.getByRole("button", { name: "Follow Beta" })).toBeTruthy();
  await user.click(screen.getByText("Bulk import boards"));
  await user.type(
    screen.getByLabelText("Board links (one per line)"),
    "Gamma, https://jobs.ashbyhq.com/gamma{enter}https://jobs.lever.co/delta-labs{enter}https://jobs.dayforcehcm.com/en-US/example/careers",
  );
  await user.click(screen.getByRole("button", { name: "Import boards" }));
  await waitFor(() => expect(preferences.followed).toHaveLength(3));
  expect(preferences.followed).toEqual([
    { name: "Gamma", url: "https://jobs.ashbyhq.com/gamma" },
    { name: "Delta Labs", url: "https://jobs.lever.co/delta-labs" },
    {
      name: "Example",
      url: "https://jobs.dayforcehcm.com/en-US/example/careers",
    },
  ]);
});

it("shows the inherited next run and saves, pauses and removes a weekday board override", async () => {
  const user = userEvent.setup();
  const board = { name: "Pine", url: "https://jobs.lever.co/pine" };
  const schedule = {
    enabled: true,
    at: "09:30",
    recurrence: "daily",
    timezone: "UTC",
  };
  let preferences = {
    version: 0,
    disabled: [],
    followed: [board],
    followed_only: true,
    schedule: { ...schedule, enabled: false },
    overrides: { Lever: schedule } as Record<string, typeof schedule>,
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url, init) => {
      if (url === "/api/sources/runs")
        return Response.json({
          worker: "online",
          runs: [],
          cursors: { Lever: "2026-12-18T09:30:00Z" },
        });
      if (url !== "/api/sources") return Response.json({}, { status: 404 });
      if (init.method === "PUT")
        preferences = {
          ...JSON.parse(init.body),
          version: preferences.version + 1,
        };
      return Response.json({
        preferences,
        catalog: [],
        hosts: { "jobs.lever.co": "Lever" },
      });
    }),
  );
  render(<Sources run={(_, fn) => void fn()} />);
  await user.click(
    await screen.findByRole("button", { name: "Search & schedules" }),
  );
  await user.selectOptions(
    await screen.findByLabelText("Board or source"),
    board.url,
  );
  expect(await screen.findByText(/From Lever · Daily at 09:30/)).toBeTruthy();
  expect(await screen.findByText(/Next run.*UTC/)).toBeTruthy();
  const change = async (value: string) =>
    user.selectOptions(screen.getByLabelText("Schedule mode"), value);
  const save = async () =>
    user.click(screen.getByRole("button", { name: "Save override" }));
  await change("custom");
  await user.selectOptions(screen.getByLabelText("Repeat"), "weekdays");
  await save();
  await screen.findByText(/Custom · Weekdays at 09:30/);
  expect(preferences.overrides[board.url].recurrence).toBe("weekdays");
  await change("paused");
  await save();
  await screen.findByText(/Custom · Paused/);
  expect(preferences.overrides[board.url].enabled).toBe(false);
  await change("inherit");
  await save();
  await screen.findByText(/From Lever · Daily/);
  expect(preferences.overrides).toEqual({ Lever: schedule });
});

it("resolves dynamic tenant hosts, finds boards with Workday scoping and manages Google Jobs", async () => {
  const user = userEvent.setup();
  const hosts = {
    "jobs.lever.co": "Lever",
    ".myworkdayjobs.com": "Workday",
    ".recruitee.com": "Recruitee",
    ".pinpointhq.com": "Pinpoint",
  };
  expect(sourceOf("https://acme.wd5.myworkdayjobs.com/External", hosts)).toBe(
    "Workday",
  );
  expect(sourceOf("https://acme.recruitee.com", hosts)).toBe("Recruitee");
  expect(sourceOf("https://acme.pinpointhq.com", hosts)).toBe("Pinpoint");
  expect(
    sourceOf("https://jsearch.p.rapidapi.com/search?query=python", hosts),
  ).toBe("Google Jobs");

  let searchKey = false;
  let preferences = {
    version: 0,
    disabled: [] as string[],
    followed: [] as { name: string; url: string }[],
    searches: [] as { query: string; country: string }[],
    followed_only: false,
    schedule: { enabled: false, at: "02:30", timezone: "UTC" },
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url, init) => {
      if (url === "/api/sources/find") {
        return Response.json({
          candidates: [
            {
              name: "BigCo",
              url: "https://bigco.wd5.myworkdayjobs.com/Careers",
              provider: "Workday",
              evidence: "website",
              count: 250,
              sample_titles: ["Backend Engineer · Toronto"],
              already_followed: false,
              source_disabled: false,
              note: "Large Workday board (250 jobs).",
            },
          ],
          reason: "",
        });
      }
      if (url === "/api/sources/search-key") {
        searchKey = init.method === "PUT";
        return Response.json({ search_key: searchKey });
      }
      if (url === "/api/sources") {
        if (init?.method === "PUT") {
          preferences = {
            ...JSON.parse(init.body),
            version: preferences.version + 1,
          };
        }
        return Response.json({
          preferences,
          catalog: [],
          hosts,
          search_key: searchKey,
        });
      }
      return Response.json({ worker: "online", runs: [] });
    }),
  );

  render(<Sources run={(_, fn) => void fn()} />);
  await user.type(await screen.findByLabelText("Company to find"), "BigCo");
  await user.click(screen.getByRole("button", { name: "Find board" }));
  await screen.findByText(/Backend Engineer · Toronto/);
  await user.type(
    screen.getByLabelText("Workday keyword filter (?q=...)"),
    "software Toronto",
  );
  await user.click(screen.getByRole("button", { name: "Follow" }));
  await waitFor(() =>
    expect(preferences.followed).toEqual([
      {
        name: "BigCo",
        url: "https://bigco.wd5.myworkdayjobs.com/Careers?q=software+Toronto",
      },
    ]),
  );

  const keyInput = screen.getByLabelText(
    "RapidAPI JSearch key",
  ) as HTMLInputElement;
  await user.type(keyInput, "secret-key-99");
  await user.click(screen.getByRole("button", { name: "Save key" }));
  await screen.findByText("JSearch key saved");
  expect(keyInput.value).toBe("");

  await user.type(screen.getByLabelText("Search query"), "full stack Ontario");
  await user.click(
    screen.getByRole("button", { name: "Add Google Jobs search" }),
  );
  await screen.findByText(/≈ 30 requests\/month/);
  expect(preferences.searches).toEqual([
    { query: "full stack Ontario", country: "ca" },
  ]);
});

it("keeps the Usage overview compact and exposes older discovery runs", async () => {
  const user = userEvent.setup();
  const runs = Array.from({ length: 4 }, (_, i) => ({
    id: String(i),
    queued_at: "2026-10-31T07:30:00Z",
    trigger: i === 3 ? "manual" : "scheduled",
    status: "completed",
  }));
  vi.stubGlobal("fetch", async () => Response.json({ worker: "online", runs }));
  render(<DiscoveryRuns run={(_, fn) => void fn()} />);
  const toggle = await screen.findByRole("button", { name: "Show all 4 runs" });
  expect(screen.queryByText("Manual · completed")).toBeNull();
  await user.click(toggle);
  expect(screen.getByText("Manual · completed")).toBeTruthy();
  await user.click(toggle);
  expect(screen.queryByText("Manual · completed")).toBeNull();
});

it("prepares suggested boards and role searches locally until the user saves", async () => {
  const user = userEvent.setup();
  const board = {
    name: "Geotab",
    url: "https://job-boards.greenhouse.io/geotab",
  };
  const employer = {
    name: "Pine",
    url: "https://jobs.lever.co/pine",
    source: "Google Jobs",
    title: "Developer",
    count: 2,
  };
  let preferences = {
    version: 0,
    disabled: [],
    followed: [],
    schedule: {},
    searches: [],
  };
  const request = vi.fn(async (url, init) => {
    if (url === "/api/sources/suggestions")
      return Response.json({
        employers: [employer],
        boards: preferences.followed.length ? [] : [board],
        searches: preferences.searches.length
          ? []
          : [{ query: "Technical Lead", reason: "Adjacent role" }],
      });
    expect(url).toBe("/api/sources");
    if (init.method === "PUT")
      preferences = {
        ...JSON.parse(init.body),
        version: preferences.version + 1,
      };
    return Response.json({
      preferences,
      catalog: [],
      hosts: { "job-boards.greenhouse.io": "Greenhouse" },
      search_key: true,
    });
  });
  vi.stubGlobal("fetch", request);
  render(<Sources run={(_, fn) => void fn()} />);
  await user.click(await screen.findByText("Suggested employers and searches"));
  await user.click(
    await screen.findByRole("button", { name: "Review board for Pine" }),
  );
  expect(
    (screen.getByLabelText("Company to find") as HTMLInputElement).value,
  ).toBe("Pine");
  expect(
    (screen.getByLabelText(/Company website/) as HTMLInputElement).value,
  ).toBe(employer.url);
  await user.click(
    screen.getByRole("button", { name: "Review search for Technical Lead" }),
  );
  expect(
    (screen.getByLabelText("Search query") as HTMLInputElement).value,
  ).toBe("Technical Lead");
  expect(request.mock.calls.map(([url]) => url)).toEqual([
    "/api/sources",
    "/api/sources/suggestions",
  ]);
  await user.click(
    screen.getByRole("button", { name: "Add Google Jobs search" }),
  );
  await waitFor(() =>
    expect(preferences.searches).toEqual([
      { query: "Technical Lead", country: "ca" },
    ]),
  );
  await user.click(await screen.findByText(/Additional employer boards/));
  await user.click(screen.getByRole("button", { name: "Follow Geotab" }));
  await screen.findByRole("button", { name: "Unfollow Geotab" });
  expect(preferences.followed).toEqual([board]);
});
