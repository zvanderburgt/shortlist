import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { FeedbackReport, HistoryEditor } from "./Outcomes";
import { DismissJob } from "./DismissJob";
import type { Job, Run } from "./api";

const run: Run = (_, action) => void action();
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("records only supplied dates and allows removing a milestone", async () => {
  const user = userEvent.setup();
  const job = {
    id: "one",
    outcomes: { applied: "2025-01-01", screen: "2025-01-05" },
  } as Job;
  const saved = vi.fn();
  const fetch = vi.fn(async () => Response.json(job));
  vi.stubGlobal("fetch", fetch);
  render(<HistoryEditor job={job} run={run} saved={saved} />);
  await user.click(screen.getByText(/Application history/));
  fireEvent.change(screen.getByLabelText("Screening"), {
    target: { value: "" },
  });
  fireEvent.change(screen.getByLabelText("Interview"), {
    target: { value: "2025-01-06" },
  });
  await user.click(screen.getByRole("button", { name: "Save history" }));
  await screen.findByText("Application history saved.");
  expect(fetch).toHaveBeenCalledWith(
    "/api/jobs/one/outcomes",
    expect.objectContaining({
      method: "PUT",
      body: JSON.stringify({
        outcomes: { applied: "2025-01-01", interview: "2025-01-06" },
      }),
    }),
  );
  expect(saved).toHaveBeenCalledWith(job);
});

it("keeps dismissal reasons separate from ranking penalties", async () => {
  const user = userEvent.setup();
  const dismiss = vi.fn();
  render(<DismissJob title="Analyst" active dismiss={dismiss} />);
  await user.click(screen.getByText("Dismiss"));
  await user.selectOptions(screen.getByLabelText(/Main reason/), "commute");
  await user.click(screen.getByText("Confirm dismissal"));
  expect(dismiss).toHaveBeenCalledWith(
    { reason: "commute", lower: null, note: "" },
    expect.any(Function),
  );
});

it("shows local suggestions on request and links to settings without saving", async () => {
  const user = userEvent.setup();
  const navigate = vi.fn();
  const fetch = vi.fn(async () =>
    Response.json({
      first: "2025-02-01",
      last: "2025-03-01",
      totals: { applied: 11, progressed: 6, rejected: 5 },
      qualification: {
        progressed: { count: 6, mean: 85 },
        rejected: { count: 5, mean: 60 },
      },
      cohorts: [
        { mode: "remote", known: 5, progressed: 4 },
        { mode: "hybrid", known: 5, progressed: 2 },
      ],
      recurring: [{ reason: "commute", count: 3 }],
    }),
  );
  vi.stubGlobal("fetch", fetch);
  render(<FeedbackReport run={run} navigate={navigate} />);
  await user.click(screen.getByText(/Application results and dismissal/));
  await user.click(screen.getByText("Show results"));
  await screen.findByText(/Consider prioritizing remote jobs/);
  screen.getByText(/Try sorting by Qualification/);
  screen.getByText(/Review your commute radius/);
  await user.click(screen.getByText("Review job preferences"));
  expect(navigate).toHaveBeenCalledWith("/experience/preferences");
  expect(fetch).toHaveBeenCalledTimes(1);
});
