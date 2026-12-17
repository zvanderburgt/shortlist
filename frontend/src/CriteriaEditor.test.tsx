import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { useState } from "react";
import { Criteria, CriteriaPreset } from "./api";
import { CriteriaEditor } from "./CriteriaEditor";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const software: Criteria = {
  version: 1,
  title_include: ["developer"],
  title_exclude: [],
  level_reject: [],
  level_bands: [],
  core: [
    { name: "React", pattern: "react" },
    { name: "Python", pattern: "python" },
  ],
  adjacent: [],
  gaps: [],
  requirements: [],
  allow_cities: [],
  match_min_core_hits: 2,
  match_min_score: 55,
};

function Form() {
  const [value, change] = useState<Criteria | null>(null);
  return (
    <>
      <CriteriaEditor value={value} change={change} cities={[]} />
      <output data-testid="active">{value?.match_min_score ?? "off"}</output>
    </>
  );
}

it("loads editable copies, saves, renames, duplicates and removes only a named preset", async () => {
  const user = userEvent.setup();
  let saved: CriteriaPreset[] = [];
  const request = vi.fn(async (url: string, opts: RequestInit) => {
    if (opts.method === "GET")
      return Response.json({ software, personal: saved });
    if (opts.method === "DELETE") {
      expect(url).toBe("/api/profile/presets/2?revision=1");
      saved.pop();
      return new Response(null, { status: 204 });
    }
    const body = JSON.parse(String(opts.body));
    if (opts.method === "PUT") {
      expect(url).toBe("/api/profile/presets/1");
      expect(body.revision).toBe(1);
      saved[0] = { ...body, id: "1", revision: 2 };
      return Response.json(saved[0]);
    }
    const entry = { ...body, id: String(saved.length + 1), revision: 1 };
    saved.push(entry);
    return Response.json(entry);
  });
  vi.stubGlobal("fetch", request);
  render(<Form />);
  const click = async (name: string) =>
    user.click(await screen.findByRole("button", { name }));
  const type = async (label: string, text: string) => {
    const field = screen.getByLabelText(label);
    await user.clear(field);
    await user.type(field, text);
  };
  expect(request).not.toHaveBeenCalled();
  await user.click(screen.getByText(/Discovery criteria/));
  await click("Load preset");
  await type("Minimum stack score for Match", "64");
  await type("Preset name", "Backend");
  await click("Save as new preset");
  expect(saved[0].criteria.match_min_score).toBe(64);
  await type("Preset name", "Platform");
  await click("Update Backend");
  expect(saved[0].name).toBe("Platform");
  await type("Minimum stack score for Match", "70");
  await type("Preset name", "Copy");
  await click("Save as new preset");
  await click("Delete preset");
  await click("Confirm deletion of Copy");
  expect(saved).toHaveLength(1);
  expect(screen.getByTestId("active").textContent).toBe("70");
  await user.selectOptions(screen.getByLabelText("Criteria preset"), "1");
  await click("Load preset");
  expect(screen.getByTestId("active").textContent).toBe("64");
  await user.click(screen.getByLabelText(/Use these criteria/));
  expect(screen.getByTestId("active").textContent).toBe("off");
  expect(software.match_min_score).toBe(55);
});

it("previews locally and clears outdated results when a sample changes", async () => {
  const user = userEvent.setup();
  vi.stubGlobal("fetch", async (url: string, opts: RequestInit) => {
    if (opts.method === "GET") return Response.json({ software, personal: [] });
    expect(url).toBe("/api/profile/criteria/preview");
    expect(JSON.parse(String(opts.body)).posting.title).toBe("Developer");
    return Response.json({
      decision: "watch",
      reason: "thin_stack_signal",
      stack_score: 36,
      reasons: [],
      requirements: [],
      gaps: [],
      core: ["React"],
      adjacent: [],
    });
  });
  render(<Form />);
  await user.click(screen.getByText(/Discovery criteria/));
  await user.click(await screen.findByText("Load preset"));
  await user.click(screen.getByText("Try a posting"));
  await user.type(screen.getByLabelText("Sample title"), "Developer");
  await user.type(screen.getByLabelText("Sample company"), "Example");
  await user.type(screen.getByLabelText("Sample description"), "React");
  await user.click(screen.getByText("Preview decision"));
  expect(await screen.findByText(/WATCH · thin stack signal/)).toBeTruthy();
  await user.type(screen.getByLabelText("Sample description"), " and Python");
  await waitFor(() => expect(screen.queryByText(/WATCH/)).toBeNull());
});
