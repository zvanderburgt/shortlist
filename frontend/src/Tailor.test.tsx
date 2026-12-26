import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Tailor } from "./Tailor";
import type { Claim, Data, Variant } from "./api";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function evidence(id: string, fact: string) {
  const claim: Claim = {
    id,
    category: "project",
    employer_or_context: "Maple",
    claim_text: fact,
    verified_by_user: true,
    date_range: null,
  };
  return { id, group: "maple", supports: ["maple"], originals: [claim] };
}
const choices = [
  evidence("a", "Built APIs"),
  evidence("b", "Tested APIs"),
  evidence("c", "Managed releases"),
];
function coverage(built: boolean, tested: boolean) {
  return {
    version: 1,
    complete: true,
    items: ["Build APIs", "Test APIs"].map((label, i) => {
      const displayed = i === 0 ? built : tested;
      return {
        id: String(i),
        label,
        priority: "required" as const,
        available: "demonstrated",
        displayed: displayed ? "demonstrated" : "mentioned",
        evidence_ids: [choices[i].id],
        displayed_ids: displayed ? [choices[i].id] : [],
      };
    }),
  };
}
function saved(number: number): Variant {
  return {
    id: "v" + number,
    version_num: number,
    job_id: "j",
    kind: "export",
    profile_version: 1,
    created_at: "2026-06-01T00:00:00Z",
    evidence_status: "current",
    gap_flags_json: [],
    tailoring_plan_json: {
      selected_claim_ids: number === 1 ? ["b"] : ["a", "c"],
    },
    validation_report_json: {
      choices,
      responsibilities: coverage(number !== 1, number === 1),
    },
    rendered_markdown:
      "# Ada\n" + (number === 1 ? "- Tested routes" : "- Implemented routes"),
    rendered_html: "<p>Résumé</p>",
  };
}
function setup(variantId?: string, submitted?: string) {
  const user = userEvent.setup();
  const versions = [3, 2, 1].map(saved);
  const response = new Map<string, unknown>(
    versions.map((v) => ["/api/variants/" + v.id, v]),
  );
  response.set("/api/jobs/j/variants", versions);
  const fetch = vi.fn(async (path: string, init: RequestInit) => {
    expect(init.method).toBe(path.endsWith("/preview") ? "POST" : "GET");
    return response.has(path)
      ? Response.json(response.get(path))
      : Response.json({}, { status: 404 });
  });
  vi.stubGlobal("fetch", fetch);
  const navigate = vi.fn();
  const data: Data = {
    locations: [],
    usage: {} as Data["usage"],
    docs: [],
    claims: choices.flatMap((r) => r.originals),
    profile: { preferences: {} } as Data["profile"],
    jobs: [
      {
        id: "j",
        title: "Engineer",
        company: "Maple",
        submitted_variant_id: submitted,
        outcomes: submitted ? { applied: "2026-07-01" } : {},
      } as Data["jobs"][number],
    ],
  };
  const view = (id = variantId, building = false) => (
    <Tailor
      active
      local={!building}
      data={data}
      job="j"
      variantId={id}
      navigate={navigate}
      run={(_, fn) => void fn()}
      updateClaims={vi.fn()}
      buildResume={vi.fn()}
      building={building}
      consume={vi.fn()}
      markBuilt={vi.fn()}
      retainDraft={vi.fn()}
      jobs={vi.fn()}
    />
  );
  const { rerender } = render(view());
  return { user, navigate, fetch, response, rerender, view };
}

it("updates the deep link after switching copies and disables a second build while work is running", async () => {
  const { user, navigate, rerender, view, fetch } = setup("v1");
  await screen.findByText(/ATS export · v1/);
  await user.selectOptions(screen.getByLabelText("Variant history"), "v2");
  await screen.findByText(/ATS export · v2/);
  expect(navigate).toHaveBeenCalledWith("/shortlist/j/tailor#variant=v2", true);
  rerender(view("v2", true));
  expect(
    screen.getByRole<HTMLButtonElement>("button", { name: "Build resume" })
      .disabled,
  ).toBe(true);
  rerender(view("v2"));
  await screen.findByText("Choose version");
  expect(
    screen.getByLabelText<HTMLSelectElement>("Variant history").value,
  ).toBe("v2");
  expect(
    fetch.mock.calls.filter(([path]) => path.endsWith("/v1")),
  ).toHaveLength(1);
});

it("opens the linked export, jumps to the omitted fact and previews the current selection only", async () => {
  const { user, navigate, response, fetch } = setup("v2");
  await screen.findByText(/ATS export · v2/);
  expect(screen.queryByText("Build resume")).toBeNull();
  await user.click(screen.getByText("Record application"));
  expect(navigate).toHaveBeenCalledWith("/shortlist/j#record=v2");
  await user.click(screen.getByText(/Job coverage ·/));
  await user.click(screen.getByText(/Test APIs · Mentioned only/));
  await user.click(screen.getByRole("button", { name: "Review this example" }));
  const control = screen.getByLabelText<HTMLInputElement>("Tested APIs");
  expect(document.activeElement).toBe(control);
  expect(control.checked).toBe(false);
  await user.click(control);
  await user.click(screen.getByLabelText("Built APIs"));
  response.set("/api/variants/v2/preview", {
    responsibilities: coverage(false, true),
    check_print_fit: true,
  });
  await user.click(screen.getByText("Preview changes"));
  await screen.findByText("No longer demonstrated · Build APIs");
  screen.getByText("Now demonstrated · Test APIs");
  screen.getByText(/Your selection may exceed/);
  expect(fetch).toHaveBeenLastCalledWith(
    "/api/variants/v2/preview",
    expect.objectContaining({
      body: JSON.stringify({
        selected_claim_ids: ["c", "b"],
        contact_source_doc_id: null,
      }),
    }),
  );
  await user.click(screen.getByLabelText("Built APIs"));
  expect(screen.queryByText(/Your selection may exceed/)).toBeNull();
  expect(fetch.mock.calls.some(([path]) => path.endsWith("/render"))).toBe(
    false,
  );
});

it("compares against the submitted export, warns on stale evidence and preserves the open copy", async () => {
  const { user, response, fetch } = setup(undefined, "v1");
  response.set("/api/variants/v1", { ...saved(1), evidence_status: "stale" });
  await user.click(await screen.findByText("Compare saved résumés"));
  await screen.findByText("Before · v1");
  screen.getByText(/One or both copies have changed/);
  screen.getByText("Now demonstrated · Build APIs");
  screen.getByText("No longer demonstrated · Test APIs");
  screen.getByText("Maple · Tested APIs");
  screen.getByText("Maple · Built APIs");
  screen.getByText("- Tested routes");
  screen.getByText("- Implemented routes");
  await user.selectOptions(screen.getByLabelText("Compare from"), "v2");
  await screen.findByText("Before · v2");
  expect(screen.queryByText("- Tested routes")).toBeNull();
  expect(
    screen.getByLabelText<HTMLSelectElement>("Variant history").value,
  ).toBe("v3");
  expect(fetch.mock.calls.every(([, init]) => init.method === "GET")).toBe(
    true,
  );
});

it("keeps the screening question, draft and citations private and checks withdrawal before copying", async () => {
  const { user, response, fetch } = setup();
  const summary = await screen.findByText("Prepare a screening answer");
  await user.click(summary);
  const panel = within(summary.closest("details")!);
  await user.type(
    panel.getByLabelText("Screening question"),
    "Describe your releases for a confidential team.",
  );
  await user.click(panel.getByText("Find verified examples"));
  const matches = await panel.findAllByRole("checkbox");
  expect(matches).toHaveLength(2);
  expect(matches[0].closest("label")?.textContent).toContain(
    "Managed releases",
  );
  await user.click(matches[0]);
  await user.click(panel.getByText("Draft from selected examples"));
  const answer =
    await panel.findByLabelText<HTMLTextAreaElement>("Your answer");
  expect(answer.value).toBe("Maple — Managed releases");
  panel.getByText("Private citations · v3");
  const review = panel.getByLabelText(/I reviewed the answer/);
  const copy = panel.getByRole<HTMLButtonElement>("button", {
    name: "Copy answer",
  });
  expect(copy.disabled).toBe(true);
  await user.click(review);
  await user.type(answer, ".");
  expect(copy.disabled).toBe(true);
  await user.click(review);
  await user.click(copy);
  await panel.findByText(/Answer copied/);
  expect(await navigator.clipboard.readText()).toBe(
    "Maple — Managed releases.",
  );
  response.set("/api/variants/v3", { ...saved(3), evidence_status: "stale" });
  await navigator.clipboard.writeText("unchanged");
  await user.click(copy);
  await panel.findByText(/evidence for this version has changed/);
  expect(await navigator.clipboard.readText()).toBe("unchanged");
  expect(copy.disabled).toBe(true);
  expect(
    fetch.mock.calls.every(
      ([path, init]) => !path.includes("confidential") && !init.body,
    ),
  ).toBe(true);
});

it("does not substitute the newest export for an unavailable submission", async () => {
  const { fetch } = setup("foreign");
  await screen.findByText(/version is unavailable for this application/);
  expect(screen.queryByTitle("ATS resume preview")).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("focuses the approved rewrite when the original example was shortened", async () => {
  const { user, response } = setup();
  const copy = saved(3);
  copy.validation_report_json.responsibilities = coverage(false, false);
  copy.validation_report_json.suggestions = [
    { kind: "bullet", source_ids: ["a"], text: "API experience." },
  ];
  copy.validation_report_json.automatic_suggestions = [0];
  response.set("/api/variants/v3", copy);
  await user.click(await screen.findByText(/Job coverage ·/));
  const duty = screen.getByText(/Build APIs · Mentioned only/);
  await user.click(duty);
  await user.click(
    within(duty.closest("details")!).getByRole("button", {
      name: "Review this example",
    }),
  );
  const edit = screen.getByLabelText<HTMLInputElement>("Keep automatic edit");
  expect(document.activeElement).toBe(edit);
  expect(edit.checked).toBe(true);
  await user.click(edit);
  expect(screen.getByLabelText<HTMLInputElement>("Built APIs").checked).toBe(
    true,
  );
  screen.getByText("Preview changes");
});
