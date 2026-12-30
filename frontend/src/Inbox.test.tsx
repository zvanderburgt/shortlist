import { afterEach, it, vi, expect } from "vitest";
import {
  act,
  render,
  screen,
  cleanup,
  within,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Inbox } from "./Inbox";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it("separates qualification from estimates and only shows confirmed evidence", async () => {
  const required = {
    matches: { SQL: ["1"] },
    partial: { Python: ["2"] },
    gaps: ["Go"],
  };
  const assessment = {
    qualification: 50,
    preference_fit: 90,
    required,
    preferred: { matches: {}, gaps: [], ratio: null },
  };
  const items = [
    { fit: 50, fit_detail: { mode: "fast", assessment } },
    { fit: 75, fit_detail: { mode: "provisional" } },
    {
      fit: null,
      decision: "watch",
      fit_detail: {
        mode: "fast",
        clarification: ["insufficient_requirements"],
        assessment: { ...assessment, qualification: null },
      },
    },
    { fit: -1 },
  ].map((row, id) => ({
    ...row,
    id: String(id),
    last_seen: "2026-01-01",
    posting: { title: `Job ${id}`, url: "https://example.com/job" },
  }));
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => Response.json({ items })),
  );
  const navigate = vi.fn();
  const claim = {
    id: "1",
    category: "skill",
    employer_or_context: "Lab",
    date_range: null,
    claim_text: "Wrote queries",
    verified_by_user: true,
  };
  render(
    <Inbox
      navigate={navigate}
      claims={[
        claim,
        {
          ...claim,
          id: "2",
          claim_text: "Unconfirmed",
          verified_by_user: false,
        },
      ]}
    />,
  );
  await screen.findByText("Qualification · 50/100");
  screen.getByText("Provisional estimate · 75/100");
  screen.getByText("Excluded");
  screen.getByText(/Not enough information/);
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Job 2" }));
  screen.getByText(/Reviewed · Too few requirements to score/);
  await user.click(screen.getByRole("button", { name: "Job 0" }));
  await user.click(
    screen.getAllByText("Match evidence and scoring details")[0],
  );
  screen.getAllByText("Preference fit · 90/100");
  screen.getAllByText("Python · partial");
  screen.getAllByText("Missing evidence · Go");
  screen.getAllByText("Lab · Wrote queries");
  expect(screen.queryByText(/Unconfirmed/)).toBeNull();
  await user.click(
    within(screen.getAllByRole("article")[0]).getByRole("button", {
      name: "Add experience",
    }),
  );
  expect(navigate).toHaveBeenCalledWith("/experience/skills");
});

it("keeps previous postings during filtering and distinguishes failure from no matches", async () => {
  const user = userEvent.setup();
  const load = vi
    .fn()
    .mockResolvedValueOnce(
      Response.json({
        items: [
          {
            id: "1",
            posting: { title: "Designer", url: "https://example.com/job" },
            last_seen: "2026-01-01",
          },
        ],
      }),
    )
    .mockRejectedValueOnce(new Error("offline"))
    .mockResolvedValueOnce(Response.json({ items: [] }));
  vi.stubGlobal("fetch", load);
  render(<Inbox />);
  const results = screen.getByRole("region", { name: "Postings" });
  expect(results.getAttribute("aria-busy")).toBe("true");
  await screen.findByText("Designer");
  await user.type(screen.getByRole("searchbox"), "x");
  expect(screen.getByText("Updating postings…")).toBeTruthy();
  expect(screen.getByText("Designer")).toBeTruthy();
  await screen.findByText(/Showing previous results/);
  expect(results.getAttribute("aria-busy")).toBe("false");
  expect(screen.queryByText(/No jobs match/)).toBeNull();
  await user.click(screen.getByText("Refresh"));
  await screen.findByText(/No jobs match/);
  expect(screen.queryByText("Designer")).toBeNull();
});

it("shows digest filters without covering results and removes them independently", async () => {
  const user = userEvent.setup();
  const fetch = vi.fn(async (_url: string) =>
    Response.json({ items: [], total: 0 }),
  );
  vi.stubGlobal("fetch", fetch);
  render(<Inbox initialDecision="match" initialMinFit={75} />);
  const toggle = screen.getByRole("button", {
    name: "Filters & sorting",
    expanded: false,
  });
  expect(screen.queryByRole("spinbutton", { name: "Minimum fit" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Remove Fit 75+" }));
  expect(document.activeElement).toBe(toggle);
  await screen.findByText(/No jobs match/);
  const url = new URL(fetch.mock.calls.at(-1)![0], "https://example.com");
  expect(url.searchParams.has("min_fit")).toBe(false);
  expect(url.searchParams.get("decision")).toBe("match");
  await user.click(toggle);
  await user.keyboard("{Escape}");
  expect(toggle.getAttribute("aria-expanded")).toBe("false");
  await user.click(toggle);
  await user.selectOptions(screen.getByLabelText("Work mode"), "remote");
  await user.keyboard("{Escape}");
  expect(document.activeElement).toBe(toggle);
  expect(toggle.getAttribute("aria-expanded")).toBe("false");
  await user.click(toggle);
  await user.click(screen.getByRole("button", { name: "Show results" }));
  expect(document.activeElement).toBe(toggle);
  await user.click(screen.getByRole("button", { name: "Clear filters" }));
  expect(screen.queryByRole("button", { name: /Remove/ })).toBeNull();
  await screen.findByText("Show all jobs");
  expect(fetch.mock.calls.at(-1)![0]).toContain("fit=eligible");
});

it("discards filter counts when leaving the Inbox to edit preferences", async () => {
  const user = userEvent.setup();
  vi.stubGlobal("fetch", async (url: string) =>
    Response.json(
      url === "/api/profile/simulate" ? { total: 0 } : { items: [] },
    ),
  );
  const score = vi.fn();
  const { rerender } = render(<Inbox score={score} />);
  await user.click(screen.getByRole("button", { name: "Filters & sorting" }));
  await user.click(screen.getByText("Why jobs are filtered"));
  await user.click(screen.getByText("Preview filter impact"));
  await screen.findByText("0 distinct postings checked");
  rerender(<Inbox score={score} active={false} />);
  rerender(<Inbox score={score} />);
  expect(screen.queryByText("0 distinct postings checked")).toBeNull();
});

it("refreshes until the background run finishes", async () => {
  vi.useFakeTimers();
  const fetchPage = vi.fn(async () =>
    Response.json({ items: [], more: false, run_active: false }),
  );
  fetchPage.mockResolvedValueOnce(
    Response.json({ items: [], more: false, run_active: true }),
  );
  vi.stubGlobal("fetch", fetchPage);
  render(<Inbox />);
  const advance = (ms: number) =>
    act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  await advance(200);
  expect(screen.getByText(/refresh automatically/)).toBeTruthy();
  await advance(5000);
  await advance(200);
  expect(screen.queryByText(/refresh automatically/)).toBeNull();
  await advance(10000);
  expect(fetchPage).toHaveBeenCalledTimes(2);
});

it("confirms clearing all pages and hides the action in read-only mode", async () => {
  const user = userEvent.setup();
  const deleted: string[] = [];
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    if (init.method === "DELETE") {
      deleted.push(url);
      return new Response(null, { status: 204 });
    }
    return Response.json({ items: [], more: false });
  });
  const { rerender } = render(<Inbox />);
  const action = "Clear all discovered jobs";
  expect(screen.queryByText(action)).toBeNull();
  rerender(<Inbox score={vi.fn()} />);
  await user.click(screen.getByText(action));
  await user.click(screen.getByText("Cancel"));
  expect(deleted).toEqual([]);
  await user.click(screen.getByText(action));
  await user.click(screen.getByText("Permanently clear all"));
  await screen.findByText("Discovered jobs cleared.");
  expect(deleted).toEqual(["/api/sources/listings?confirm=all"]);
});

it("searches unranked postings and scores only an explicitly chosen posting", async () => {
  const posting = {
    title: "Maintenance lead",
    company: "Pine",
    location: "Toronto",
    description:
      "About us: Pine has a long history. About the role: Schedule repairs. Requirements: • Field experience",
    salary_min: 80000,
    salary_max: 95000,
    salary_currency: "CAD",
    salary_period: "year",
    url: "https://jobs.lever.co/pine/abc",
  };
  const fetch = vi.fn(async (url: string) =>
    Response.json({
      more: false,
      items: url.includes("Toronto")
        ? [
            {
              id: "1",
              decision: "watch",
              decision_detail: {
                reason: "thin_stack_signal",
                stack_score: 9,
                core: ["C#"],
                adjacent: ["Docker"],
                gaps: ["AWS"],
                requirements: [],
              },
              source: "Lever",
              last_seen: "2026-11-01T07:30:00Z",
              posting,
            },
          ]
        : [],
    }),
  );
  vi.stubGlobal("fetch", fetch);
  const score = vi.fn(),
    user = userEvent.setup();
  render(<Inbox score={score} />);
  await user.type(screen.getByRole("searchbox"), "Toronto");
  const title = await screen.findByRole("button", {
    name: posting.title,
    expanded: false,
  });
  expect(screen.getByText("watch")).toBeTruthy();
  screen.getByText("Salary · 80,000–95,000 CAD / year");
  screen.getByText("Schedule repairs.");
  expect(screen.queryByText(/Field experience/)).toBeNull();
  expect(screen.queryByText(/thin stack signal/)).toBeNull();
  await user.click(title);
  screen.getByText("thin stack signal · Stack 9 / 100");
  screen.getByText("Field experience");
  expect(title.getAttribute("aria-expanded")).toBe("true");
  await user.click(title);
  await screen.findByRole("button", { name: posting.title, expanded: false });
  await user.click(title);
  expect(screen.getByText("Core skills · C#")).toBeTruthy();
  expect(screen.getByText("Adjacent skills · Docker")).toBeTruthy();
  expect(screen.getByText("Gaps at assessment · AWS")).toBeTruthy();
  expect(
    screen.getByRole("link", { name: /View on Lever/ }).getAttribute("href"),
  ).toBe(posting.url);
  expect(score).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "Score with Fast" }));
  expect(score).toHaveBeenCalledWith(posting);
});

it("distinguishes different application links from the same source", async () => {
  const source = "Google Jobs";
  const links = [
    { source, url: "https://jobs.example.com/apply/1" },
    { source, url: "https://jobs.example.com/apply/2" },
    { source, url: "https://other.example/jobs/123" },
  ];
  const item = {
    id: "1",
    posting: { title: "Dispatcher", url: links[0].url },
    last_seen: "2026-01-01",
    source,
    links,
  };
  vi.stubGlobal("fetch", async () => Response.json({ items: [item] }));
  render(<Inbox />);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Dispatcher" }));
  const destinations = screen.getAllByRole("link", { name: /via Google Jobs/ });
  expect(destinations.map((link) => link.textContent)).toEqual([
    "View on jobs.example.com (via Google Jobs) · Link 1 ↗",
    "View on jobs.example.com (via Google Jobs) · Link 2 ↗",
    "View on other.example (via Google Jobs) ↗",
  ]);
  expect(destinations.map((link) => link.getAttribute("href"))).toEqual(
    links.map((link) => link.url),
  );
});

it("keeps Adzuna results separate and requires a pasted description", async () => {
  const user = userEvent.setup(),
    score = vi.fn();
  const job = {
    company: "Pine",
    title: "Analyst",
    location: "Kitchener",
    url: "https://www.adzuna.ca/land/ad/123",
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      Response.json({
        items: url.endsWith("/adzuna") ? [job] : [],
        more: false,
      }),
    ),
  );
  render(<Inbox score={score} />);
  await user.click(screen.getByText(/Search Adzuna Canada/));
  await user.type(screen.getByLabelText("Adzuna app ID"), "demo");
  await user.type(screen.getByLabelText("Adzuna app key"), "example");
  await user.type(screen.getByLabelText("Keywords"), "analyst");
  await user.click(screen.getByRole("button", { name: "Search Adzuna" }));
  await user.click(await screen.findByText("Paste full description to score"));
  expect(
    (screen.getByLabelText("Adzuna app key") as HTMLInputElement).value,
  ).toBe("");
  await user.click(screen.getByRole("button", { name: "Score with Fast" }));
  expect(score).not.toHaveBeenCalled();
  await user.type(
    screen.getByLabelText("Full job description"),
    "Support customers",
  );
  await user.click(screen.getByRole("button", { name: "Score with Fast" }));
  expect(score).toHaveBeenCalledWith({
    ...job,
    description: "Support customers",
  });
});

it("dismisses only selected jobs and undoes the batch", async () => {
  const user = userEvent.setup();
  const items = ["One", "Two", "Three"].map((id) => ({
    id,
    posting: { title: id, company: "Pine", url: `https://example.com/${id}` },
    source: "Lever",
    last_seen: "2026-01-01",
  }));
  const updates = vi.fn();
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    if (init.method === "PUT") {
      updates(url, JSON.parse(String(init.body)));
      return Response.json({});
    }
    return Response.json({
      items: updates.mock.calls.length === 1 ? items.slice(2) : items,
    });
  });
  render(<Inbox score={vi.fn()} />);
  await user.click(await screen.findByLabelText("Select all on this page"));
  await user.click(screen.getByLabelText("Select Three at Pine"));
  await user.click(screen.getByText("Dismiss selected"));
  await user.type(screen.getByLabelText(/Why skip/), "Too far");
  await user.click(screen.getByText("Confirm dismissal"));
  await user.click(await screen.findByText("Undo"));
  expect(updates.mock.calls).toEqual([
    [
      expect.stringContaining("/sources/listings/reviews"),
      {
        ids: ["One", "Two"],
        state: "dismissed",
        dismissal: { note: "Too far", lower: null },
      },
    ],
    [
      expect.stringContaining("/sources/listings/reviews"),
      { ids: ["One", "Two"], state: "inbox" },
    ],
  ]);
  await screen.findByLabelText("Select One at Pine");
});

it("offers all locations and keeps the dismissal note on failure", async () => {
  const user = userEvent.setup();
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    if (init.method === "PUT")
      return Response.json({ detail: "Try again" }, { status: 500 });
    return Response.json({
      items: url.includes("fit=all")
        ? [
            {
              id: "one",
              posting: {
                title: "Designer",
                company: "Pine",
                url: "https://example.com/job",
              },
              source: "Lever",
              last_seen: "2026-01-01",
            },
          ]
        : [],
    });
  });
  render(<Inbox score={vi.fn()} />);
  await user.click(
    await screen.findByRole("button", { name: "Show all jobs" }),
  );
  await user.click(await screen.findByRole("button", { name: "Dismiss" }));
  await user.type(screen.getByLabelText(/Why skip/), "Too far");
  await user.click(screen.getByText("Confirm dismissal"));
  await screen.findByText(/Couldn’t save the dismissal/);
  expect(screen.getByDisplayValue("Too far")).toBeTruthy();
});

it("filters, saves, dismisses and restores a grouped match without scoring", async () => {
  const user = userEvent.setup(),
    score = vi.fn();
  let state = "inbox";
  const item = {
    id: "abc",
    source: "Lever",
    last_seen: "2026-11-01T07:30:00Z",
    posting: {
      title: "Warehouse lead",
      company: "Pine",
      description: "Fleet planning",
      url: "https://jobs.lever.co/pine/123",
    },
    fit: 71,
    fit_detail: {
      profile_version: 1,
      rules: 71,
      matched: ["fleet"],
      role: "Manager",
      filters: [],
      points: { role: 30, evidence: 25, location: 12, mode: 4 },
    },
    evidence: {
      fleet: {
        context: "Depot",
        text: "Scheduled fleet maintenance",
        alias: false,
      },
    },
    links: [
      { source: "Lever", url: "https://jobs.lever.co/pine/123" },
      { source: "Remotive", url: "https://remotive.com/remote-jobs/warehouse" },
    ],
  };
  let params = new URLSearchParams();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit) => {
      if (init.method === "PUT") {
        expect(url).toBe("/api/sources/listings/abc/review");
        state = JSON.parse(String(init.body)).state;
        return Response.json({ state });
      }
      params = new URL(url, "http://localhost").searchParams;
      const items = params.get("view") === state ? [item] : [];
      return Response.json({ items, total: items.length, more: false });
    }),
  );
  render(<Inbox score={score} />);
  const click = async (name: string) =>
    user.click(await screen.findByRole("button", { name }));
  await click("Filters & sorting");
  await user.selectOptions(
    screen.getByLabelText("Discovery decision"),
    "watch",
  );
  const decision = screen.getByLabelText("Discovery decision");
  await user.selectOptions(decision, "");
  screen.getByRole("button", { name: "Filters & sorting", expanded: true });
  await user.selectOptions(decision, "watch");
  await user.selectOptions(screen.getByLabelText("Work mode"), "remote");
  await user.selectOptions(screen.getByLabelText("Source"), "Lever");
  await user.type(screen.getByLabelText("Minimum fit"), "60");
  await screen.findByText("Warehouse lead");
  await waitFor(() => expect(params.get("min_fit")).toBe("60"));
  expect(params.get("decision")).toBe("watch");
  expect(params.get("source")).toBe("Lever");
  expect(params.get("work_mode")).toBe("remote");
  await click("Warehouse lead");
  await user.click(screen.getByText("Match evidence and scoring details"));
  expect(screen.getByRole("link", { name: /View on Remotive/ })).toBeTruthy();
  await user.click(screen.getByText("Confirmed experience"));
  expect(screen.getByText(/Scheduled fleet maintenance/)).toBeTruthy();
  await click("Save");
  await click("Undo");
  expect(state).toBe("inbox");
  await click("Save");
  await click("Saved");
  await click("Dismiss");
  await click("Confirm dismissal");
  await click("Dismissed");
  await click("Restore to inbox");
  await click("Inbox");
  await screen.findByText("Warehouse lead");
  expect(score).not.toHaveBeenCalled();
}, 10000);

it("filters Dayforce and keeps provider evidence outside manual scoring", async () => {
  const user = userEvent.setup();
  const score = vi.fn();
  const posting = {
    company: "Example",
    title: "Developer",
    description: "Build APIs",
    location: "Canada",
    url: "https://jobs.dayforcehcm.com/en-US/example/main/jobs/42",
  };
  vi.stubGlobal("fetch", async (url: string) =>
    Response.json({
      more: false,
      items: url.includes("source=Dayforce")
        ? [
            {
              id: "42",
              source: "Dayforce",
              posting,
              last_seen: "2026-11-01T07:30:00Z",
              expires_at: "2099-01-01T00:00:00Z",
              source_metadata: {
                confirm_location: true,
                virtual: true,
                requisition_id: "15",
              },
            },
          ]
        : [],
    }),
  );
  render(<Inbox score={score} />);
  await user.click(screen.getByRole("button", { name: "Filters & sorting" }));
  await user.selectOptions(screen.getByLabelText("Source"), "Dayforce");
  await user.click(await screen.findByRole("button", { name: posting.title }));
  await user.click(screen.getByText("Match evidence and scoring details"));
  expect(
    screen.getByText(/Confirm location and remote eligibility/),
  ).toBeTruthy();
  expect(screen.getByText("Requisition 15")).toBeTruthy();
  expect(screen.getByText(/Posting expires/)).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Score with Fast" }));
  expect(score).toHaveBeenCalledWith(posting);
});

it("shows opportunity evidence and allows requesting a full review below the preferred tier", async () => {
  const user = userEvent.setup();
  const load = vi.fn(async (_url: string, options: RequestInit) => {
    if (options.method === "POST") return Response.json({ id: "queued" });
    return Response.json({
      run_active: false,
      opportunity_pending: 1,
      items: [
        {
          id: "abc",
          fit: 25,
          posting: { title: "Developer", url: "https://example.com/role" },
          last_seen: "2026-01-01",
          fit_detail: {
            mode: "opportunity",
            clarification: ["confirm_remote_eligibility"],
            opportunity: {
              tier: "unclear",
              depth: "initial",
              reason: "Check product scope",
              passage: "Build APIs",
              concern: "SDK ownership",
            },
          },
        },
      ],
    });
  });
  vi.stubGlobal("fetch", load);
  const { rerender } = render(<Inbox />);
  await user.click(await screen.findByRole("button", { name: "Developer" }));
  await screen.findByText("Check product scope");
  expect(
    screen.queryByRole("button", { name: "Request full review with Fast" }),
  ).toBeNull();
  rerender(<Inbox score={vi.fn()} />);
  screen.getByText(/1 awaiting opportunity review/);
  screen.getByText(
    /Reviewed · Confirm whether you can work remotely from Canada/,
  );
  expect(screen.queryByText(/25\/100/)).toBeNull();
  await user.click(
    screen.getByRole("button", { name: "Request full review with Fast" }),
  );
  expect(
    load.mock.calls.some(
      ([url, opts]) =>
        url === "/api/sources/listings/abc/opportunity" &&
        opts.method === "POST",
    ),
  ).toBe(true);
});

it("selects a posting without expanding it and returns focus to results on page changes", async () => {
  const user = userEvent.setup();
  vi.stubGlobal("fetch", async (url: string) => {
    const second = url.includes("offset=10");
    return Response.json({
      items: [
        {
          id: second ? "2" : "1",
          last_seen: "2026-01-01",
          posting: {
            title: second ? "Designer" : "Analyst",
            company: "Pine",
            url: "https://example.com/job",
          },
        },
      ],
      more: !second,
    });
  });
  render(<Inbox score={vi.fn()} />);
  const select = await screen.findByRole<HTMLInputElement>("checkbox", {
    name: "Select Analyst at Pine",
  });
  await user.click(select.labels![0]);
  expect(select.checked).toBe(true);
  expect(
    screen
      .getByRole("button", { name: "Analyst" })
      .getAttribute("aria-expanded"),
  ).toBe("false");
  const results = screen.getByRole("region", { name: "Postings" });
  await user.click(screen.getByRole("button", { name: "Next" }));
  await screen.findByText("Designer");
  expect(document.activeElement).toBe(results);
  await user.click(screen.getByRole("button", { name: "Previous" }));
  await screen.findByText("Analyst");
  expect(document.activeElement).toBe(results);
});

it("saves the checked discoveries and restores the batch with filters intact", async () => {
  const user = userEvent.setup();
  const items = ["One", "Two", "Three"].map((id) => ({
    id,
    posting: { title: id, company: "Pine", url: "https://example.com/" + id },
    source: "Lever",
    last_seen: "2026-01-01",
  }));
  const writes = vi.fn();
  const fetch = vi.fn(async (url: string, init: RequestInit) => {
    if (init.method === "PUT") {
      writes(url, JSON.parse(String(init.body)));
      return Response.json({});
    }
    return Response.json({
      items: writes.mock.calls.length === 1 ? items.slice(2) : items,
    });
  });
  vi.stubGlobal("fetch", fetch);
  const score = vi.fn();
  render(<Inbox score={score} query="q=Pine&work_mode=remote" />);
  await user.click(await screen.findByLabelText("Select all on this page"));
  await user.click(screen.getByLabelText("Select Three at Pine"));
  await user.click(screen.getByRole("button", { name: "Save selected" }));
  await screen.findByText("2 selected jobs · Saved");
  await user.click(await screen.findByText("Undo"));
  await screen.findByText("2 selected jobs · Restored to Inbox");
  await screen.findByLabelText("Select One at Pine");
  expect(writes.mock.calls).toEqual([
    ["/api/sources/listings/reviews", { ids: ["One", "Two"], state: "saved" }],
    ["/api/sources/listings/reviews", { ids: ["One", "Two"], state: "inbox" }],
  ]);
  expect(
    fetch.mock.calls
      .filter(([, init]) => init.method === "GET")
      .every(
        ([url]) => url.includes("work_mode=remote") && url.includes("q=Pine"),
      ),
  ).toBe(true);
  expect(score).not.toHaveBeenCalled();
});

it("opens a digest item in its current group and explains a removed recommendation", async () => {
  const user = userEvent.setup();
  const openRanked = vi.fn();
  vi.stubGlobal("fetch", async (url: string) => {
    if (url === "/api/sources/listings?listing_id=original")
      return Response.json({
        focused_view: "saved",
        items: [
          {
            id: "replacement",
            posting: {
              title: "Analyst",
              company: "Pine",
              description: "Work with data",
              url: "https://example.com/job",
            },
            job_id: "j",
            source: "Lever",
            last_seen: "2026-01-01",
          },
        ],
      });
    if (url === "/api/sources/listings?listing_id=gone")
      return Response.json({ detail: "Gone" }, { status: 404 });
    throw new Error("Unexpected request");
  });
  const { rerender } = render(
    <Inbox score={vi.fn()} query="listing=original" openRanked={openRanked} />,
  );
  await screen.findByText("Work with data");
  expect(screen.getByText("Saved")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Open ranked job" }));
  expect(openRanked).toHaveBeenCalledWith("j");
  rerender(<Inbox score={vi.fn()} query="listing=gone" />);
  await screen.findByText(/no longer in your discovery history/);
  expect(screen.queryByText("Work with data")).toBeNull();
});

it.each([
  [0, ""],
  [20, "offset=10"],
  [23, "offset=20"],
])(
  "redirects a stale page directly to the final page of %i postings",
  async (total, target) => {
    const updateQuery = vi.fn();
    const load = vi.fn(async () => Response.json({ items: [], total }));
    vi.stubGlobal("fetch", load);
    render(<Inbox query="offset=1000" updateQuery={updateQuery} />);
    await waitFor(() => expect(updateQuery).toHaveBeenCalledWith(target));
    expect(load).toHaveBeenCalledOnce();
  },
);
