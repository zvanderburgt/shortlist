import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { FilterSimulation } from "./FilterSimulation";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("simulates only selected relaxations and clears stale counts when the draft changes", async () => {
  const user = userEvent.setup();
  const load = vi.fn().mockResolvedValueOnce(
    Response.json({
      total: 42,
      truncated: true,
      before: { reject: 5, watch: 4, match: 33 },
      after: { reject: 4, watch: 4, match: 34 },
      excluded: { below_min_salary: 5 },
      held: { confirm_salary: 4 },
      transitions: { reject_to_match: 1 },
      examples: [
        {
          company: "Example Co",
          title: "Developer",
          reason: "below_min_salary",
          previous: "reject",
          current: "match",
        },
      ],
    }),
  );
  vi.stubGlobal("fetch", load);
  const navigate = vi.fn();
  render(<FilterSimulation navigate={navigate} />);
  await user.click(screen.getByText("Why jobs are filtered"));
  const salary = screen.getByRole("checkbox", {
    name: /minimum and posted pay/,
  });
  await user.click(salary);
  expect(load).not.toHaveBeenCalled();
  await user.click(
    screen.getByRole("button", { name: "Preview filter impact" }),
  );
  expect(load).toHaveBeenCalledWith(
    "/api/profile/simulate",
    expect.objectContaining({
      method: "POST",
      body: JSON.stringify({ changes: ["salary"] }),
    }),
  );
  await screen.findByText(/Partial sample · 42/);
  screen.getByText(/Developer · Example Co/);
  screen.getByText("33 → 34");
  await user.click(salary);
  expect(screen.queryByRole("status")).toBeNull();
  await user.click(
    screen.getByRole("button", { name: "Edit job preferences" }),
  );
  expect(navigate).toHaveBeenCalledWith("/experience/preferences");
  expect(load).toHaveBeenCalledTimes(1);
});
