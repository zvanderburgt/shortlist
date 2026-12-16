import { expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { RunDetails } from "./App";
import type { Usage } from "./api";

it("shows zero reasoning, first text, claim count and the unrendered template", async () => {
  const run: Usage["recent_runs"][number] = {
    id: "x",
    model_id: "fake",
    slot: "fast",
    status: "succeeded",
    task_type: "extract_claims",
    created_at: "",
    error_code: null,
    chatgpt: false,
    codex_device: false,
    cost_usd: "0",
    latency_ms: 300,
    input_tokens: 10,
    output_tokens: 12,
    prompt_version: "v2",
    prompt_template: "Extract {redacted_text}",
    diagnostics: {
      thinking: "disabled",
      output_limit: 16384,
      reservation_only: false,
      reasoning_tokens: 0,
      visible_tokens: 12,
      first_text_ms: 10,
      finish_reason: "stop",
      claims_extracted: 1,
    },
  };
  const view = render(<RunDetails run={run} />);
  expect(screen.getByText(/0 reasoning/).textContent).toContain(
    "First text 10 ms",
  );
  expect(screen.getByText(/0 reasoning/).textContent).toContain(
    "1 detail extracted",
  );
  await userEvent.click(screen.getByText(/View prompt/));
  expect(
    screen.getByText("Extract {redacted_text}").closest("details")?.open,
  ).toBe(true);
  view.rerender(
    <RunDetails run={{ ...run, diagnostics: null, prompt_template: null }} />,
  );
  expect(screen.queryByText(/0 reasoning/)).toBeNull();
  expect(screen.getByText(/Template unavailable/)).toBeTruthy();
});
