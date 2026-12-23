import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { GenerationDetails } from "./GenerationDetails";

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
