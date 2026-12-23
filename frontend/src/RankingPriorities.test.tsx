import { afterEach, it, vi, expect } from "vitest";
import { render, screen, cleanup, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Inbox } from "./Inbox";
import type { Priorities } from "./RankingPriorities";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("applies custom priorities locally, shows missing factors and keeps required preferences separate", async () => {
  const user = userEvent.setup();
  const navigate = vi.fn();
  let priorities: Priorities = { preset: "legacy" };
  const save = vi.fn();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, request: RequestInit) => {
      if (url === "/api/sources/priorities") {
        priorities = JSON.parse(String(request.body));
        save(priorities, request.method);
        return Response.json(priorities);
      }
      if (!url.startsWith("/api/sources/listings?")) return Response.json({});
      return Response.json({
        priorities,
        priority_presets: {
          balanced: { fit: 50, role: 50 },
          remote: { fit: 25, remote: 75 },
        },
        items: [
          {
            id: "x",
            posting: {
              title: "Analyst",
              company: "Example",
              url: "https://example.com/job",
            },
            fit: 60,
            fit_detail: { mode: "provisional", factors: { remote: 100 } },
            scores:
              priorities.preset === "custom"
                ? priorities.weights?.remote
                  ? { priority: 80, desirability: 100 }
                  : { priority: 60, desirability: null }
                : null,
          },
        ],
      });
    }),
  );
  render(<Inbox navigate={navigate} score={vi.fn()} />);
  await user.click(screen.getByRole("button", { name: "Filters & sorting" }));
  await user.click(await screen.findByText(/Ranking priorities · Original/));
  await user.selectOptions(screen.getByLabelText("Ranking preset"), "remote");
  const fit = screen.getByRole("spinbutton", { name: /Discovery fit/ });
  const remote = screen.getByRole("spinbutton", { name: /Remote work/ });
  await user.clear(fit);
  await user.clear(remote);
  expect((fit as HTMLInputElement).value).toBe("");
  screen.getByText("Give at least one factor a positive weight.");
  await user.type(fit, "25");
  await user.type(remote, "25");
  await user.click(screen.getByRole("button", { name: "Save priorities" }));
  await waitFor(() =>
    expect(save).toHaveBeenCalledWith(
      { preset: "custom", weights: { fit: 25, remote: 25 } },
      "PUT",
    ),
  );
  await screen.findByText("Provisional estimate · 60/100");
  await user.click(screen.getByRole("button", { name: "Analyst" }));
  await screen.findByText("Priority · 80/100");
  screen.getByText("Desirability · 100/100");
  await user.click(screen.getByText("Match evidence and scoring details"));
  screen.getByText(/Pay target unknown/);
  await user.clear(remote);
  await user.click(screen.getByRole("button", { name: "Save priorities" }));
  await screen.findByText("Desirability · Not weighted");
  await user.click(
    screen.getByRole("button", { name: "Edit required job preferences" }),
  );
  expect(navigate).toHaveBeenCalledWith("/experience/preferences");
});
