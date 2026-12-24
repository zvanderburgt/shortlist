import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { MasterResume } from "./MasterResume";
import { api, type Profile, type Run } from "./api";

vi.mock("./api", () => ({ api: vi.fn() }));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});
const run: Run = (_, fn) => {
  void fn();
};
const data = { profile: {} as Profile, docs: [], claims: [] };

it("loads on demand, opts in and drops outdated Markdown after an experience edit", async () => {
  const request = vi.mocked(api);
  request
    .mockResolvedValueOnce({ state: "empty", automatic: false })
    .mockResolvedValueOnce({})
    .mockResolvedValueOnce({
      state: "ready",
      automatic: true,
      markdown: "# Current master",
    })
    .mockResolvedValueOnce({ state: "pending", automatic: true });
  const user = userEvent.setup();
  const view = render(<MasterResume data={data} run={run} />);
  expect(request).not.toHaveBeenCalled();
  await user.click(screen.getByText("Deep master resume"));
  await user.click(await screen.findByRole("checkbox"));
  expect(await screen.findByText("# Current master")).toBeTruthy();
  expect(request).toHaveBeenCalledWith("/master", { enabled: true }, "PUT");
  view.rerender(<MasterResume data={{ ...data, claims: [] }} run={run} />);
  expect(
    await screen.findByText(/Waiting for the background worker/),
  ).toBeTruthy();
  expect(screen.queryByText("# Current master")).toBeNull();
});

it("can build the master without enabling background requests", async () => {
  const request = vi
    .mocked(api)
    .mockResolvedValue({ state: "stale", automatic: false });
  const user = userEvent.setup();
  render(<MasterResume data={data} run={run} />);
  await user.click(screen.getByText("Deep master resume"));
  await user.click(
    await screen.findByRole("button", { name: "Build master now" }),
  );
  await waitFor(() => expect(request).toHaveBeenCalledWith("/master", {}));
  expect(screen.getByRole<HTMLInputElement>("checkbox").checked).toBe(false);
});
