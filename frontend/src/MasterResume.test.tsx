import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { MasterResume } from "./MasterResume";
import { api, type Run } from "./api";

vi.mock("./api", () => ({ api: vi.fn() }));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});
const run: Run = (_, fn) => {
  void fn();
};

it("loads the preference on demand without showing obsolete previews or starting a build", async () => {
  const request = vi
    .mocked(api)
    .mockResolvedValueOnce({ automatic: false, markdown: "obsolete" })
    .mockResolvedValueOnce({ automatic: true });
  const user = userEvent.setup();
  render(<MasterResume active run={run} />);
  expect(request).not.toHaveBeenCalled();
  await user.click(screen.getByText("Background suggestions"));
  const checkbox = await screen.findByRole<HTMLInputElement>("checkbox");
  expect(checkbox.checked).toBe(false);
  expect(screen.queryByText("obsolete")).toBeNull();
  expect(screen.getByText(/may incur charges/)).toBeTruthy();
  await user.click(checkbox);
  await waitFor(() => expect(checkbox.checked).toBe(true));
  expect(request.mock.calls.filter(([, body]) => body)).toEqual([
    ["/master", { enabled: true, suggestions: true }, "PUT"],
  ]);
});

it("only retries on request and allows turning background updates off", async () => {
  const request = vi
    .mocked(api)
    .mockRejectedValueOnce(new Error("offline"))
    .mockResolvedValueOnce({ automatic: true })
    .mockResolvedValueOnce({ automatic: false });
  const user = userEvent.setup();
  render(<MasterResume active run={run} />);
  await user.click(screen.getByText("Background suggestions"));
  await user.click(await screen.findByText("Retry loading preference"));
  const checkbox = await screen.findByRole<HTMLInputElement>("checkbox");
  expect(checkbox.checked).toBe(true);
  await user.click(checkbox);
  await waitFor(() => expect(checkbox.checked).toBe(false));
  expect(request).toHaveBeenCalledWith("/master", { enabled: false }, "PUT");
});
