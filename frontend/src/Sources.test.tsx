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
  await user.click(await screen.findByText(/Employer catalog/));
  await user.click(await screen.findByRole("button", { name: "Follow Pine" }));
  await screen.findByRole("button", { name: "Unfollow Pine" });
  expect(preferences.followed).toEqual([board]);
  await user.click(screen.getByText(/Advanced · employer platforms/));
  await user.click(screen.getByLabelText("Lever"));
  await screen.findByText(/Source disabled/);
  await user.click(
    screen.getByLabelText("Exclude built-in catalog and remote feeds"),
  );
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

it("separates the last Fast failure from rejected reviews across the run", async () => {
  vi.stubGlobal("fetch", async () =>
    Response.json({
      runs: [
        {
          id: "review",
          trigger: "ranking",
          queued_at: "2026-12-21T15:41:00Z",
          status: "partial",
          report: {
            kind: "discovery",
            results: [],
            ranking: {
              mode: "opportunity",
              fallback: "fast_unavailable",
              fast_error: "no_valid_reviews",
              invalid_streak: 5,
              review_rejections: { passage: 4, evidence: 2 },
            },
          },
        },
      ],
    }),
  );
  render(<DiscoveryRuns run={(_, fn) => void fn()} />);
  await screen.findByText(/5 consecutive requests.*last reply/);
  screen.getByText(
    /Rejected reviews this run · invalid job description quote: 4.*invalid verified claim quote: 2/,
  );
  const request = vi.fn(async () => Response.json({ status: "partial" }));
  vi.stubGlobal("fetch", request);
  const createObjectURL = vi.fn(() => "blob:diagnostics");
  vi.stubGlobal(
    "URL",
    class extends URL {
      static createObjectURL = createObjectURL;
      static revokeObjectURL = vi.fn();
    },
  );
  const click = vi
    .spyOn(HTMLAnchorElement.prototype, "click")
    .mockImplementation(() => {});
  try {
    await userEvent.click(
      screen.getByRole("button", { name: "Export diagnostics" }),
    );
    await waitFor(() => expect(click).toHaveBeenCalledOnce());
    expect(request).toHaveBeenCalledWith(
      "/api/sources/runs/review/diagnostics",
      expect.anything(),
    );
    expect(createObjectURL).toHaveBeenCalledWith(
      expect.objectContaining({ type: "application/json" }),
    );
  } finally {
    click.mockRestore();
  }
});

it("separates first-pass queues, scored upgrades and failed actions without guessing legacy counts", async () => {
  const ranking = {
    mode: "opportunity",
    fallback: "skipped_jobs",
    count: 20,
    reviewed: 14,
    pending: 6,
    cached: 8,
  };
  const run = {
    trigger: "ranking",
    queued_at: "2026-12-21T15:41:00Z",
    status: "partial",
  };
  vi.stubGlobal("fetch", async () =>
    Response.json({
      runs: [
        {
          ...run,
          id: "mixed",
          report: {
            kind: "discovery",
            results: [],
            ranking: {
              ...ranking,
              failed_initial: 1,
              failed_upgrade: 2,
              queue_states: {
                initial: {
                  ready: 3,
                  cooling: 2,
                  exhausted: 1,
                  next_retry_at: "2026-12-21T16:12:00Z",
                },
                upgrade: { ready: 8, cooling: 0, exhausted: 2 },
              },
            },
          },
        },
        {
          ...run,
          id: "legacy",
          report: {
            kind: "discovery",
            results: [],
            ranking: { ...ranking, exhausted: 4 },
          },
        },
      ],
    }),
  );
  render(<DiscoveryRuns run={(_, fn) => void fn()} />);
  await screen.findByText(
    /First pass · 6 pending without a score · 3 ready · 2 in cooldown.*earliest retry: .*UTC.*1 exhausted/,
  );
  screen.getByText(
    /Possible upgrades \(already scored\) · 8 ready · 0 in cooldown · 2 exhausted.*not a guaranteed upgrade/,
  );
  screen.getByText(
    /Failed review actions this run · First pass: 1 · Upgrades: 2.*existing scores kept/,
  );
  screen.getByText(
    /exhausted for 3 jobs.*don’t reset automatically.*full review from the Inbox/,
  );
  screen.getByText(/14 unique jobs reviewed · 6 pending · 0 full reviews/);
  screen.getByText(/exhausted for 4 jobs/);
  screen.getByText(
    /Rank unranked jobs.*never upgrades.*Rank existing jobs.*earn credit.*Daily continuation is opt-in/,
  );
  expect(screen.queryByText(/Choose Rank unranked jobs to retry/)).toBeNull();
});

it("compares only enrolled compression batches of the same size on demand", async () => {
  const user = userEvent.setup();
  const group = {
    requests: 2,
    attempted_jobs: 6,
    succeeded: 2,
    validated_batches: 2,
    valid_reviews: 6,
    zero_batches: 0,
    latency_ms: 4000,
    cost_usd: "0.004",
    tokens_per_valid_review: 2000,
    compression_arm: "ordinary",
    batch_size: 3,
  };
  const request = vi.fn(async (url: string) => {
    if (url === "/api/sources/runs/trial/diagnostics")
      return Response.json({
        aggregates: [
          {
            ...group,
            compression_arm: "shared",
            valid_reviews: 5,
            rejections: { evidence: 1 },
          },
          group,
          { ...group, batch_size: 4, attempted_jobs: 8 },
          { ...group, compression_arm: undefined, attempted_jobs: 99 },
        ],
      });
    return Response.json({
      runs: [
        {
          id: "trial",
          trigger: "ranking",
          status: "completed",
          queued_at: "2026-12-22T02:44:05Z",
          report: {
            kind: "discovery",
            results: [],
            ranking: { mode: "opportunity", compare_shared_passages: true },
          },
        },
      ],
    });
  });
  vi.stubGlobal("fetch", request);
  render(<DiscoveryRuns run={(_, fn) => void fn()} />);
  const toggle = await screen.findByText("Compression comparison");
  expect(request.mock.calls.some(([url]) => url.endsWith("/diagnostics"))).toBe(
    false,
  );
  await user.click(toggle);
  await screen.findByText("3 jobs per batch · Shared");
  screen.getByText(/5\/6 valid \(83%\).*Citation errors: 1/);
  screen.getByText(/6\/6 valid \(100%\)/);
  screen.getByText(/No matching batch in the other format/);
  expect(screen.queryByText(/99 valid/)).toBeNull();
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
  await user.click(await screen.findByText(/Employer catalog/));
  await screen.findByRole("button", { name: "Follow Alpha" });
  expect(screen.getAllByLabelText("Greenhouse")).toHaveLength(1);
  expect(screen.getByLabelText("Himalayas")).toBeTruthy();
  await user.selectOptions(screen.getByLabelText("Provider"), "Workable");
  expect(screen.queryByRole("button", { name: "Follow Alpha" })).toBeNull();
  expect(screen.getByRole("button", { name: "Follow Beta" })).toBeTruthy();
  await user.click(screen.getByText("Bulk import boards"));
  await user.click(screen.getByLabelText("Board links (one per line)"));
  await user.paste(
    "Gamma, https://jobs.ashbyhq.com/gamma\nhttps://jobs.lever.co/delta-labs\nhttps://jobs.dayforcehcm.com/en-US/example/careers",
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
  const target = screen.getByLabelText("Board or source");
  await user.selectOptions(target, "Lever");
  expect(screen.queryByText(/Next run.*UTC/)).toBeNull();
  await user.selectOptions(target, board.url);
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
        if (JSON.parse(init.body).company === "SmallCo")
          return Response.json({ candidates: [], reason: "Not found" });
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
  const company = await screen.findByLabelText("Company to find");
  await user.type(company, "SmallCo");
  await user.click(screen.getByRole("button", { name: "Find board" }));
  await screen.findByText(/1 of 1 lookups returned no boards/);
  await user.clear(company);
  await user.type(company, "BigCo");
  await user.click(screen.getByRole("button", { name: "Find board" }));
  await screen.findByText(/Backend Engineer · Toronto/);
  expect(screen.getByText(/1 of 2 lookups returned no boards/)).toBeTruthy();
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
    screen.getByRole("button", { name: "Activate Google Jobs search" }),
  );
  await screen.findByText("full stack Ontario · CA");
  expect(
    screen.getByText("Manual only · 0 scheduled requests/month"),
  ).toBeTruthy();
  expect(preferences.searches).toEqual([
    { query: "full stack Ontario", country: "ca" },
  ]);
});

it("uses server exclusions for remote feeds and searches in the schedule editor", async () => {
  const user = userEvent.setup();
  const search =
    "https://jsearch.p.rapidapi.com/search?query=Editor&country=ca&date_posted=week&num_pages=1";
  vi.stubGlobal("fetch", async (url: string) =>
    Response.json(
      url.endsWith("/runs")
        ? { worker: "online", runs: [] }
        : {
            catalog: [],
            hosts: {},
            search_key: false,
            preferences: {
              version: 1,
              disabled: [],
              followed: [],
              searches: [{ query: "Editor", country: "ca" }],
              schedule: { enabled: true, at: "08:00", timezone: "UTC" },
            },
            target_profile: {
              target_roles: ["Editor"],
              target_locations: ["Ottawa"],
              work_modes: ["hybrid"],
              hometown: "Gatineau",
              canada_remote_ok: false,
              commute_radius: 30,
              commute_unit: "minutes",
            },
            scope: {
              targets: [
                {
                  url: "https://remotive.com/remote-jobs/feed",
                  origin: "feed",
                  reason: "remote_off",
                },
                { url: search, origin: "search", reason: "needs_key" },
              ],
            },
          },
    ),
  );
  render(<Sources run={(_, fn) => void fn()} />);
  await screen.findByText("Run now · 0 ready");
  expect(screen.getByText(/· Ottawa/)).toBeTruthy();
  expect(screen.getByText(/· hybrid/)).toBeTruthy();
  expect(screen.getByText(/· Gatineau · Commute: 30 minutes/)).toBeTruthy();
  expect(screen.getByText(/Canada remote off/)).toBeTruthy();
  expect(screen.getByText(/Excluded by job preferences/)).toBeTruthy();
  await user.click(screen.getByText("Search & schedules"));
  const target = await screen.findByLabelText("Board or source");
  for (const value of ["Remotive", search, "Google Jobs"]) {
    await user.selectOptions(target, value);
    expect(
      screen.getByText("Excluded by current source selection"),
    ).toBeTruthy();
  }
});

it("shows the effective quota before saving a paused draft and requires consent to activate it with a key", async () => {
  const user = userEvent.setup();
  const search =
    "https://jsearch.p.rapidapi.com/search?query=Editor&country=ca&date_posted=week&num_pages=1";
  let key = false;
  const daily = { enabled: true, at: "09:00", timezone: "UTC" };
  let preferences = {
    version: 1,
    disabled: [],
    followed: [],
    followed_only: true,
    searches: [{ query: "Editor", country: "ca" }],
    schedule: { ...daily, enabled: false },
    overrides: {
      "Google Jobs": { ...daily, recurrence: "weekdays" },
      [search]: daily,
    },
  };
  const request = vi.fn(async (url, init) => {
    if (url.endsWith("/search-key")) {
      key = init.method === "PUT";
      return Response.json({ search_key: key });
    }
    if (init.method === "PUT") preferences = JSON.parse(init.body);
    return Response.json({
      preferences,
      catalog: [],
      hosts: {},
      search_key: key,
      scope: {
        targets: preferences.searches.map((item) => ({
          url: search.replace("Editor", item.query),
          origin: "search",
          reason: key ? null : "needs_key",
        })),
      },
    });
  });
  vi.stubGlobal("fetch", request);
  render(<Sources run={(_, fn) => void fn()} />);
  await screen.findByText(
    /If activated: Daily at 09:00 UTC · ≈ 30 requests\/month/,
  );
  expect(
    screen.getByText(
      /If activated · Weekdays at 09:00 UTC · ≈ 22 requests\/month/,
    ),
  ).toBeTruthy();
  await user.type(screen.getByLabelText("Search query"), "Reporter");
  await user.click(screen.getByRole("button", { name: "Save paused search" }));
  await screen.findByText("Reporter · CA");
  expect(preferences.followed_only).toBe(true);
  expect(request).toHaveBeenCalledTimes(2);
  await user.type(screen.getByLabelText("RapidAPI JSearch key"), "example");
  const save = screen.getByRole("button", {
    name: "Save key and activate searches",
  });
  await user.click(save);
  expect(key).toBe(false);
  await user.click(screen.getByLabelText(/Activate all 2 saved searches/));
  await user.click(save);
  await screen.findByText("Run now · 2 ready");
  const keySave = request.mock.calls.find(([url]) =>
    url.endsWith("/search-key"),
  );
  expect(JSON.parse(keySave![1].body).version).toBe(preferences.version);
  await user.click(screen.getByRole("button", { name: "Remove key" }));
  await screen.findByText("Run now · 0 ready");
  expect(preferences.searches).toHaveLength(2);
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
          : [{ query: "Technical Lead hybrid Ottawa", reason: "Target role" }],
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
    screen.getByRole("button", {
      name: "Review search for Technical Lead hybrid Ottawa",
    }),
  );
  const draft = screen.getByLabelText("Search query") as HTMLInputElement;
  expect(draft.value).toBe("Technical Lead hybrid Ottawa");
  await user.clear(draft);
  await user.paste("Technical Lead remote Canada");
  expect(request.mock.calls.map(([url]) => url)).toEqual([
    "/api/sources",
    "/api/sources/suggestions",
  ]);
  await user.click(
    screen.getByRole("button", { name: "Activate Google Jobs search" }),
  );
  await waitFor(() =>
    expect(preferences.searches).toEqual([
      { query: "Technical Lead remote Canada", country: "ca" },
    ]),
  );
  await user.click(await screen.findByText(/Additional employer boards/));
  await user.click(screen.getByRole("button", { name: "Follow Geotab" }));
  await screen.findByRole("button", { name: "Unfollow Geotab" });
  expect(preferences.followed).toEqual([board]);
});

it("opens digest settings independently when sources are unavailable", async () => {
  const request = vi.fn(async (url: string) =>
    url === "/api/digests/settings"
      ? Response.json({
          at: "08:00",
          timezone: "UTC",
          min_fit: 55,
          limit: 5,
          mail: null,
        })
      : Response.json(
          { detail: "Source catalog unavailable" },
          { status: 503 },
        ),
  );
  vi.stubGlobal("fetch", request);
  render(
    <Sources panelId="digest" navigate={vi.fn()} run={(_, fn) => void fn()} />,
  );
  await screen.findByLabelText("Minimum fit");
  expect(request.mock.calls.map(([url]) => url)).toEqual([
    "/api/digests/settings",
  ]);
  expect(
    screen.getByRole("link", { name: "Job preferences" }).getAttribute("href"),
  ).toBe("/experience/preferences");
});
