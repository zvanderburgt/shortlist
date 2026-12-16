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
    disabled: [],
    followed: [],
    followed_only: false,
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url, init) => {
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
