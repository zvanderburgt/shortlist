import { afterEach, it, vi, expect } from "vitest";
import { render, screen, cleanup } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Matching } from "./Matching";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("opts into Fast with discovery limits and allows switching back to local", async () => {
  const user = userEvent.setup();
  const saves: unknown[] = [];
  vi.stubGlobal("fetch", async (url: string, options: RequestInit) => {
    expect(url).toBe("/api/sources/matching");
    if (options.method === "PUT") {
      saves.push(JSON.parse(String(options.body)));
      return new Response(String(options.body));
    }
    return Response.json({
      config: { mode: "off", daily_requests: 50, daily_usd: "0.50" },
    });
  });
  render(<Matching run={(_, fn) => void fn()} />);
  await user.click(screen.getByText("Discovery scoring"));
  const mode = await screen.findByLabelText("Scoring mode");
  expect((mode as HTMLSelectElement).value).toBe("off");
  const review = screen.getByLabelText<HTMLInputElement>(/Opportunity review/);
  expect(review.disabled).toBe(true);
  await user.selectOptions(mode, "fast");
  expect(review.disabled).toBe(false);
  const related = screen.getByLabelText("Related experience");
  expect((related as HTMLInputElement).checked).toBe(false);
  await user.click(related);
  await user.click(screen.getByLabelText("Semantic screening"));
  await user.click(screen.getByLabelText(/Include Watch/));
  await user.click(screen.getByLabelText(/Skip all daily limits/));
  await user.click(
    screen.getByRole("checkbox", { name: /Unlimited: Daily discovery budget/ }),
  );
  const requests = screen.getByLabelText("Daily Fast discovery requests");
  await user.clear(requests);
  await user.type(requests, "2500");
  await user.click(screen.getByText("Save scoring"));
  await screen.findByRole("status");
  expect(saves).toEqual([
    {
      mode: "fast",
      daily_requests: "2500",
      daily_usd: null,
      semantic: true,
      related_experience: true,
      opportunity_review: false,
      compare_shared_passages: false,
      screening: "balanced",
      rescue: true,
      newest: false,
      include_watch: false,
      resume_daily: false,
      skip_daily_limits: true,
    },
  ]);
  expect(screen.queryByLabelText("Compare description formats")).toBeNull();
  await user.click(screen.getByLabelText(/Opportunity review/));
  const compare = screen.getByLabelText<HTMLInputElement>(
    "Compare description formats",
  );
  expect(compare.checked).toBe(false);
  await user.click(compare);
  await user.click(screen.getByText("Save scoring"));
  await screen.findByRole("status");
  expect(saves[1]).toMatchObject({
    opportunity_review: true,
    compare_shared_passages: true,
  });
  await user.selectOptions(screen.getByLabelText("Scoring mode"), "off");
  await user.click(screen.getByText("Save scoring"));
  expect(saves[2]).toMatchObject({
    mode: "off",
    compare_shared_passages: false,
  });
});
