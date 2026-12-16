import { afterEach, it, vi, expect } from "vitest";
import { render, screen, cleanup } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Inbox } from "./Inbox";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it("searches unranked postings and scores only an explicitly chosen posting", async () => {
  const posting = {
    title: "Maintenance lead",
    company: "Pine",
    location: "Toronto",
    description: "Schedule repairs",
    url: "https://jobs.lever.co/pine/abc",
  };
  const fetch = vi.fn(async (url: string) =>
    Response.json({
      more: false,
      items: url.includes("Toronto")
        ? [
            {
              id: "1",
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
  await screen.findByText(posting.title);
  await user.click(screen.getByText("Review match and posting"));
  expect(
    screen.getByRole("link", { name: /View on Lever/ }).getAttribute("href"),
  ).toBe(posting.url);
  expect(score).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "Score with Fast" }));
  expect(score).toHaveBeenCalledWith(posting);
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
  await user.selectOptions(screen.getByLabelText("Work mode"), "remote");
  await user.selectOptions(screen.getByLabelText("Source"), "Lever");
  await user.type(screen.getByLabelText("Minimum fit"), "60");
  await screen.findByText("Warehouse lead");
  expect(params.get("min_fit")).toBe("60");
  expect(params.get("source")).toBe("Lever");
  expect(params.get("work_mode")).toBe("remote");
  await user.click(screen.getByText("Review match and posting"));
  expect(screen.getByRole("link", { name: /View on Remotive/ })).toBeTruthy();
  await user.click(screen.getByText("Confirmed experience"));
  expect(screen.getByText(/Scheduled fleet maintenance/)).toBeTruthy();
  await click("Save");
  await click("Undo");
  expect(state).toBe("inbox");
  await click("Save");
  await click("Saved");
  await click("Dismiss");
  await click("Dismissed");
  await click("Restore to inbox");
  await click("Inbox");
  await screen.findByText("Warehouse lead");
  expect(score).not.toHaveBeenCalled();
}, 10000);
