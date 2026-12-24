import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { GenerationDetails } from "./GenerationDetails";

afterEach(cleanup);

const legacy = {
  sent: 4,
  ranked: 3,
  proposed: 2,
  local: 1,
  page_excluded: 1,
  estimated_points: 650,
  limit_points: 683,
};

it("does not invent usage or omission counts for legacy downloads", () => {
  const { container } = render(<GenerationDetails generation={legacy} />);
  expect(container.textContent).toBe("");
});

it("separates missing review usage from completed writer usage", () => {
  render(
    <GenerationDetails
      generation={{
        ...legacy,
        review: "unavailable",
        unapproved: 2,
        restricted: 3,
        outcomes: { not_ranked: 1 },
        omitted_promotions: 0,
        pages: { page_options: 4 },
        paper_points: { Letter: 650, A4: 690 },
        elapsed_ms: 2000,
        passes: {
          writer: {
            model: "local",
            prompt_version: "v9",
            attempts: 2,
            repair: true,
            input_tokens: 112,
            output_tokens: 57,
            latency_ms: 1100,
            cost_usd: "0.003",
          },
        },
      }}
    />,
  );
  expect(screen.getByText(/1 left unranked/)).toBeTruthy();
  expect(screen.getByText(/4 page options compared/)).toBeTruthy();
  expect(screen.getByText(/2 attempts including repair/).textContent).toContain(
    "$0.003",
  );
  expect(screen.queryByText(/Reviewer ·/)).toBeNull();
});

it("reports retained unclassified facts, master reuse and cuts for a Deep build", () => {
  render(
    <GenerationDetails
      generation={{
        ...legacy,
        mode: "draft",
        outcomes: { not_ranked: 2 },
        unapproved: 0,
        restricted: 1,
        unclassified: 3,
        master_reused: true,
        removed_sources: ["C1", "C2"],
        removed_intro: true,
        before_cut_points: 700,
        elapsed_ms: 2000,
        passes: {
          fit: {
            model: "local",
            prompt_version: "v1",
            attempts: 1,
            repair: false,
            input_tokens: 90,
            output_tokens: 15,
            latency_ms: 700,
            cost_usd: "0.002",
          },
        },
      }}
    />,
  );
  expect(screen.getByText(/3 unclassified in the master/)).toBeTruthy();
  expect(screen.getByText(/Reused the current master/).textContent).toContain(
    "2 source records and the introduction",
  );
  expect(screen.getByText(/Page cuts · local · v1/)).toBeTruthy();
  expect(screen.queryByText(/candidate limit/)).toBeNull();
  expect(screen.getByText(/Check Usage for failed requests/)).toBeTruthy();
});

it("counts failed provider attempts even when review reverted to originals", () => {
  render(
    <GenerationDetails
      generation={{
        ...legacy,
        mode: "draft",
        outcomes: {},
        elapsed_ms: 1300,
        totals: {
          attempts: 3,
          failed: 2,
          input_tokens: 350,
          output_tokens: 60,
          latency_ms: 1000,
          cost_usd: "0.014",
        },
      }}
    />,
  );
  const summary = screen.getByText(/3 provider attempts/).textContent;
  expect(summary).toContain("2 failed");
  expect(summary).toContain("350 input and 60 output tokens");
  expect(summary).toContain("$0.014 recorded");
});
