import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { Discovery } from "./Discovery";
import { ScopeSummary, type RunScope } from "./ScopeSummary";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

async function schedules(runs: unknown[], scope?: RunScope) {
  vi.stubGlobal("fetch", async () =>
    Response.json({ worker: "online", runs, scope }),
  );
  render(
    <Discovery
      activePanel
      version={1}
      schedule={{ enabled: false, at: "02:30", timezone: "UTC" }}
      targets={[]}
      overrides={{}}
      saveOverrides={vi.fn()}
      save={vi.fn()}
      run={vi.fn()}
    />,
  );
  await screen.findByText("Worker online");
}

const runNow = () =>
  screen.getByRole<HTMLButtonElement>("button", { name: "Run now" });

it("previews saved targets separately from paused schedules and explains every exclusion", async () => {
  const user = userEvent.setup();
  await schedules([], {
    targets: [
      { url: "https://jobs.lever.co/pine", origin: "followed", reason: null },
      {
        url: "https://jobs.lever.co/oak",
        origin: "catalog",
        reason: "followed_only",
      },
      {
        url: "https://himalayas.app/jobs/rss",
        origin: "feed",
        reason: "remote_off",
      },
      {
        url: "https://remotive.com/remote-jobs/feed",
        origin: "feed",
        reason: "disabled",
      },
      {
        url: "https://jsearch.p.rapidapi.com/search?query=engineer",
        origin: "search",
        reason: "needs_key",
      },
    ],
  });
  expect(runNow().disabled).toBe(false);
  screen.getByText("Run now · 1 ready");
  screen.getByText(
    /Catalog boards: 0 · Followed boards: 1 · Remote feeds: 0 · Google Jobs searches: 0/,
  );
  screen.getByText(/Employer boards only.*local jobs/);
  screen.getByText(/Pausing a schedule does not exclude/);
  await user.click(screen.getByText("4 excluded · Why?"));
  screen.getByText(/Exclude built-in catalog and remote feeds/);
  screen.getByText(/Remote work excluded in Job Preferences/);
  screen.getByText(/Source disabled in Boards/);
  screen.getByText(/needs a JSearch key/);
  expect(screen.getAllByRole("listitem")).toHaveLength(4);
  await user.click(screen.getByText("Source limits"));
  screen.getByText(/one JSearch request.*one page.*past week/);
});

it.each<RunScope>([
  { targets: [] },
  { targets: [{ url: "rss", origin: "feed", reason: "disabled" }] },
])(
  "disables discovery but not ranking with no ready targets: $targets",
  async (scope) => {
    await schedules([], scope);
    expect(runNow().disabled).toBe(true);
    screen.getByText(/No targets ready.*Boards & feeds/);
    expect(
      screen.getByRole<HTMLButtonElement>("button", {
        name: "Rank existing jobs",
      }).disabled,
    ).toBe(false);
  },
);

it("keeps board and non-board counts distinct", () => {
  render(
    <ScopeSummary
      scope={{
        targets: [
          { url: "oak", origin: "catalog", reason: null },
          { url: "pine", origin: "followed", reason: null },
          { url: "rss", origin: "feed", reason: null },
          { url: "query", origin: "search", reason: null },
        ],
      }}
    />,
  );
  screen.getByText(
    /Catalog boards: 1 · Followed boards: 1 · Remote feeds: 1 · Google Jobs searches: 1/,
  );
  expect(screen.queryByText(/Employer boards only/)).toBeNull();
});

const run = {
  trigger: "scheduled",
  status: "partial",
  queued_at: "2026-12-18T10:00:00Z",
  report: {
    kind: "discovery",
    new: 3,
    seen: 6,
    boards: 5,
    results: [
      {
        origin: "catalog",
        company: "Oak",
        source: "Lever",
        new: 1,
        seen: 2,
        skipped: 0,
      },
      {
        origin: "catalog",
        company: "Pine",
        source: "Lever",
        new: 1,
        seen: 1,
        skipped: 2,
      },
      {
        origin: "followed",
        company: "Ash",
        source: "Workday",
        error: "board_too_large",
      },
      { origin: "feed", company: "Remotive", source: "", excluded: true },
      {
        origin: "search",
        company: "QA",
        source: "Google Jobs",
        new: 1,
        seen: 3,
        skipped: 1,
        incomplete: 4,
      },
    ],
    ranking: { count: 140, filtered: 137, clarification: 1 },
    coverage: { eligible: 1, filtered: 3, unassessed: 1 },
  },
};

it("shows the latest finished discovery by recorded origin and its own unique job counts", async () => {
  const user = userEvent.setup();
  await schedules([
    { ...run, trigger: "ranking", status: "completed" },
    { ...run, status: "running" },
    run,
  ]);
  screen.getByText(/Scheduled · partial/);
  screen.getByText(/Catalog boards: 2 succeeded · 2 new · 3 found · 2 skipped/);
  screen.getByText(/Followed boards: 0 succeeded · 1 failed/);
  screen.getByText(/Remote feeds: 0 succeeded · 1 excluded/);
  screen.getByText(
    /Google Jobs searches: 1 succeeded · 1 new · 3 found · 1 skipped · 4 incomplete snippets/,
  );
  screen.getByText(/1 eligible · 3 filtered · 1 unassessed/);
  expect(screen.queryByText(/137 filtered/)).toBeNull();
  await user.click(screen.getByText(/3 new · 6 found · 5\/5 sources/));
  screen.getByText(/Ash · Workday · board too large/);
  screen.getByText(
    /QA · Google Jobs · 1 new of 3 · 1 skipped · 4 incomplete snippets/,
  );
  screen.getByText(/Usage → Discovery runs for full history/);
});

it("does not infer old run origins or eligibility from current settings or the entire ranking", async () => {
  await schedules([
    {
      ...run,
      report: {
        ...run.report,
        coverage: undefined,
        results: [{ company: "Oak", source: "Lever", new: 1, seen: 1 }],
      },
    },
  ]);
  expect(runNow().disabled).toBe(false);
  screen.getByText(/Origin not recorded: 1 succeeded · 1 new · 1 found/);
  screen.getByText(/eligible and filtered counts unknown/);
  expect(screen.queryByText(/137 filtered|incomplete snippets/)).toBeNull();
});
