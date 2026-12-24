import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ErrorNotice } from "./ErrorNotice";

afterEach(cleanup);

it("shows short guidance directly and leaves recovery actions accessible", async () => {
  const retry = vi.fn();
  render(
    <ErrorNotice message="Check the URL and try again.">
      <button onClick={retry}>Retry</button>
    </ErrorNotice>,
  );
  expect(screen.getByRole("alert").textContent).toBe(
    "Check the URL and try again.",
  );
  expect(screen.queryByText("Details")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(retry).toHaveBeenCalledOnce();
});

it("discloses the full error on demand and collapses a new failure", async () => {
  const user = userEvent.setup();
  const message = "Check your connection. " + "A".repeat(600);
  const view = render(<ErrorNotice message={message} />);
  expect(screen.getByRole("alert").textContent).toBe("Check your connection.");
  const details = screen.getByText("Details").closest("details")!;
  expect(details.open).toBe(false);
  await user.click(screen.getByText("Details"));
  expect(details.open).toBe(true);
  expect(details.textContent).toContain(message);
  view.rerender(<ErrorNotice message="TypeError: Failed to fetch" />);
  expect(screen.getByText("Details").closest("details")!.open).toBe(false);
  expect(screen.getByRole("alert").textContent).not.toContain("TypeError");
});
