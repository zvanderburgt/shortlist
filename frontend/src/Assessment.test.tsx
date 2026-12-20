import { expect, it, vi } from "vitest";
import { render, screen, cleanup } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Evidence, Rating } from "./Assessment";
import type { Assessment } from "./api";

it("explains category and transferable credit and dismisses a match", async () => {
  const assessment: Assessment = {
    qualification: 87.5,
    preference_fit: 100,
    required: {
      matches: {},
      gaps: [],
      related: {
        "Cloud concepts": {
          key: "abc",
          level: "covered",
          credit: 1,
          years: 0,
          reason: "Provisioned virtual networks.",
          claim_id: "1",
        },
        "Frontend frameworks": {
          key: "def",
          level: "transferable",
          credit: 0.75,
          years: 0,
          reason: "Similar components.",
          claim_id: "2",
        },
      },
    },
    preferred: { matches: {}, gaps: ["Azure"] },
  };
  const request = vi.fn(async () => Response.json({ dismissed: true }));
  vi.stubGlobal("fetch", request);
  try {
    render(
      <>
        <Rating assessment={assessment} />
        <Evidence assessment={assessment} />
      </>,
    );
    screen.getByText(/1 matched · 1 partial · 0 gaps/);
    const user = userEvent.setup();
    await user.click(screen.getByText(/Cloud concepts · covered · 100%/));
    screen.getByText(/Provisioned virtual networks/);
    screen.getByText(/Frontend frameworks · transferable · 75%/);
    await user.click(
      screen.getByRole("button", { name: "Dismiss match for Cloud concepts" }),
    );
    await screen.findByText(/Dismissed for future scores/);
    expect(request).toHaveBeenCalledWith(
      "/api/jobs/related/abc/dismiss",
      expect.objectContaining({ method: "POST" }),
    );
  } finally {
    cleanup();
    vi.unstubAllGlobals();
  }
});
