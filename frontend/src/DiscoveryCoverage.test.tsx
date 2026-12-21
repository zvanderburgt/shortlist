import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { DiscoveryCoverage } from "./DiscoveryCoverage";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("loads local coverage only on open and does not poll on rerender", async () => {
  const user = userEvent.setup();
  const groups = {
    groups: 3,
    eligible: 2,
    outside: 1,
    unassessed: 1,
    copies: 4,
    modes: { hybrid: 2 },
    locations: [["Toronto", 2]],
    outcomes: { applied: 1 },
  };
  const fetch = vi.fn(async () =>
    Response.json({
      days: 30,
      pasted: 1,
      sources: { all: groups, search: groups },
      runs: { complete: 4, empty: 3, searches: 5 },
    }),
  );
  vi.stubGlobal("fetch", fetch);
  const { rerender } = render(<DiscoveryCoverage />);
  expect(fetch).not.toHaveBeenCalled();
  await user.click(screen.getByText("Discovery coverage"));
  expect(
    await screen.findByText(/1 outside catalog · 1 also in catalog/),
  ).toBeTruthy();
  expect(screen.getByText(/2 of 4 postings.*50%/)).toBeTruthy();
  expect(screen.getByText(/Toronto 2.*applied 1/)).toBeTruthy();
  expect(screen.getByText(/3 of 4 fully assessed/)).toBeTruthy();
  expect(screen.getByText(/2.50 per new eligible/)).toBeTruthy();
  rerender(<DiscoveryCoverage />);
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(fetch).toHaveBeenCalledWith(
    "/api/sources/coverage",
    expect.objectContaining({ method: "GET" }),
  );
});

it("does not present pending groups or absent run records as zero yield", async () => {
  const user = userEvent.setup();
  const pending = {
    groups: 2,
    unassessed: 2,
    eligible: 0,
    outside: 0,
    copies: 0,
  };
  vi.stubGlobal("fetch", async () =>
    Response.json({
      days: 30,
      pasted: 0,
      sources: { all: pending, search: pending },
      runs: { complete: 0, empty: null, searches: null },
    }),
  );
  render(<DiscoveryCoverage />);
  await user.click(screen.getByText("Discovery coverage"));
  expect(await screen.findByText(/No assessed groups yet/)).toBeTruthy();
  expect(screen.getByText(/No fully assessed search reports/)).toBeTruthy();
  expect(screen.queryByText(/0 eligible|0 of 0|per new eligible/)).toBeNull();
});
