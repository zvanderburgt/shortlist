import { afterEach, it, expect, vi } from "vitest";
import { render, screen, cleanup, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Sources } from "./Sources";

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
  await screen.findByText("Worker online");
  await user.click(screen.getByLabelText("Daily schedule"));
  await user.selectOptions(screen.getByLabelText("Time zone"), "UTC");
  await user.click(screen.getByRole("button", { name: "Save schedule" }));
  await screen.findByText(/Next run.*UTC/);
  expect(preferences.schedule).toEqual({
    enabled: true,
    at: "02:30",
    timezone: "UTC",
  });
  await user.click(screen.getByRole("button", { name: "Run now" }));
  await screen.findByText("Manual · completed");
  expect(screen.getByText(/4 boards · 2 feeds/)).toBeTruthy();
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
    "Gamma, https://jobs.ashbyhq.com/gamma{enter}https://jobs.lever.co/delta-labs",
  );
  await user.click(screen.getByRole("button", { name: "Import boards" }));
  await waitFor(() => expect(preferences.followed).toHaveLength(2));
  expect(preferences.followed).toEqual([
    { name: "Gamma", url: "https://jobs.ashbyhq.com/gamma" },
    { name: "Delta Labs", url: "https://jobs.lever.co/delta-labs" },
  ]);
});
