import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Upgrade } from "./Upgrade";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("requires confirmation and checks for completion after starting", async () => {
  const user = userEvent.setup();
  const posts: string[] = [];
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    if (init.method === "POST") {
      posts.push(url);
      return Response.json({ state: "running" });
    }
    return Response.json({
      state: posts.length ? "updated" : "ready",
      revision: "abc1234",
    });
  });
  render(<Upgrade />);
  await user.click(screen.getByText("Shortlist updates"));
  await user.click(await screen.findByText("Upgrade to latest"));
  await user.click(screen.getByText("Cancel"));
  expect(posts).toEqual([]);
  await user.click(screen.getByText("Upgrade to latest"));
  await user.click(screen.getByText("Confirm upgrade"));
  await screen.findByText("Reload Shortlist");
  expect(posts).toEqual(["/api/ops/upgrade?confirm=main"]);
});
