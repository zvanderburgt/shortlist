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
