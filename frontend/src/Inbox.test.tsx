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
  await user.click(await screen.findByText(posting.title));
  expect(screen.getByRole("link").getAttribute("href")).toBe(posting.url);
  expect(score).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "Score with Fast" }));
  expect(score).toHaveBeenCalledWith(posting);
});
