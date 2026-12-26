import { afterEach, it, vi, expect } from "vitest";
import { render, screen, cleanup, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { DiscoveryHistory } from "./DiscoveryHistory";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("filters gap history using current evidence", async () => {
  const user = userEvent.setup();
  const fetch = vi.fn(async (url: string) =>
    Response.json({
      items: url.includes("still_missing=true")
        ? []
        : [{ skill: "Kotlin", count: 2, examples: [] }],
    }),
  );
  vi.stubGlobal("fetch", fetch);
  render(<DiscoveryHistory changed={vi.fn()} />);
  await user.click(screen.getByText("Skill gap history"));
  expect(await screen.findByText("Kotlin · 2 jobs")).toBeTruthy();
  await user.click(
    screen.getByLabelText("Still missing from verified experience"),
  );
  expect(await screen.findByText(/No gaps recorded/)).toBeTruthy();
});

it("reviews normalized imports, invalidates edited previews and removes saved entries", async () => {
  const user = userEvent.setup(),
    changed = vi.fn();
  let saved = false;
  const entry = { kind: "company", value: "lake" };
  const fetch = vi.fn(async (_url: string, init: RequestInit) => {
    if (init.method === "DELETE") {
      saved = false;
      return new Response(null, { status: 204 });
    }
    if (init.method === "POST") {
      const body = JSON.parse(String(init.body));
      if (body.confirmation === "ok") {
        saved = true;
        return Response.json({ added: 1 });
      }
      return Response.json({
        entries: [entry],
        duplicates: 0,
        confirmation: "ok",
      });
    }
    return Response.json(saved ? [{ id: "one", ...entry }] : []);
  });
  vi.stubGlobal("fetch", fetch);
  render(<DiscoveryHistory changed={changed} />);
  await user.click(screen.getByText("External application packages"));
  await user.selectOptions(
    await screen.findByLabelText("Record type"),
    "company",
  );
  const input = screen.getByLabelText(/One value per line/);
  await user.type(input, "Lak");
  await user.click(screen.getByText("Review import"));
  expect(await screen.findByText(/Flag possible matches/)).toBeTruthy();
  expect(changed).not.toHaveBeenCalled();
  await user.type(input, "e");
  expect(screen.queryByText("Confirm import")).toBeNull();
  await user.click(screen.getByText("Review import"));
  await user.click(await screen.findByText("Confirm import"));
  vi.stubGlobal(
    "confirm",
    vi.fn().mockReturnValueOnce(false).mockReturnValueOnce(true),
  );
  const remove = await screen.findByRole("button", {
    name: "Remove Company phrase · lake",
  });
  await user.click(remove);
  expect(changed).toHaveBeenCalledTimes(1);
  await user.click(remove);
  await waitFor(() => expect(changed).toHaveBeenCalledTimes(2));
  expect(
    fetch.mock.calls.some(
      ([url, init]) =>
        url === "/api/sources/handled/one" && init.method === "DELETE",
    ),
  ).toBe(true);
});

it("searches private experience locally and keeps learning goals outside claims", async () => {
  const user = userEvent.setup();
  const goal = { skill: "Kotlin", key: "kotlin" };
  const fetch = vi.fn(async (_url: string, init: RequestInit) => {
    if (init.method === "PUT")
      return Response.json(JSON.parse(String(init.body)).enabled ? [goal] : []);
    return Response.json({
      items: [{ ...goal, count: 2, examples: [] }],
      goals: [],
    });
  });
  vi.stubGlobal("fetch", fetch);
  const navigate = vi.fn();
  render(
    <DiscoveryHistory
      changed={vi.fn()}
      navigate={navigate}
      claims={[
        {
          id: "one",
          category: "project",
          claim_text: "Created a Kotlin app",
          employer_or_context: "Personal",
          verified_by_user: false,
          date_range: null,
          experience: { use: "private" },
        },
      ]}
    />,
  );
  await user.click(screen.getByText("Skill gap history"));
  await user.click(await screen.findByText("Kotlin · 2 jobs"));
  await user.click(screen.getByText("Find evidence"));
  expect(screen.getByText("Created a Kotlin app")).toBeTruthy();
  expect(screen.getByText(/Needs review · Private/)).toBeTruthy();
  await user.type(screen.getByRole("searchbox"), " native");
  expect(screen.queryByText("Created a Kotlin app")).toBeNull();
  await user.click(screen.getByText("Review in Experience & Skills"));
  expect(navigate).toHaveBeenCalledWith("/experience/skills");
  expect(fetch).toHaveBeenCalledTimes(1);
  await user.click(screen.getByText("Add to learning goals"));
  await screen.findByText("Kotlin added to learning goals.");
  await user.click(screen.getByLabelText("Remove Kotlin from learning goals"));
  await screen.findByText("Kotlin removed from learning goals.");
  expect(
    fetch.mock.calls
      .slice(1)
      .map(([url, init]) => [url, JSON.parse(String(init.body))]),
  ).toEqual([
    ["/api/sources/gaps/goal", { skill: "Kotlin", enabled: true }],
    ["/api/sources/gaps/goal", { skill: "Kotlin", enabled: false }],
  ]);
});
