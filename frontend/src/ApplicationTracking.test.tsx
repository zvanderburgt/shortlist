import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ActionAgenda, localDate } from "./ActionAgenda";
import { Jobs } from "./Jobs";
import type { Data, JobDetail } from "./api";
import { useNavigation } from "./hooks/useNavigation";

vi.mock("./JobReadiness", () => ({ JobReadiness: () => null }));

afterEach(() => {
  cleanup();
  history.replaceState(null, "", "/");
  vi.unstubAllGlobals();
});

const button = (name: string | RegExp) => screen.findByRole("button", { name });
function item(id: string, changes: Partial<JobDetail> = {}): JobDetail {
  return {
    id,
    title: "Developer " + id,
    company: "Company " + id,
    outcomes: {},
    application_state: "in_progress",
    tracking_revision: 0,
    activity_at: "2025-04-01",
    score: {
      final_score: 80,
      breakdown_json: { filter_reasons: [], unknowns: [] },
    },
    extracted_json: {},
    ...changes,
  } as JobDetail;
}

function mount(jobs: JobDetail[], path = "/shortlist/in_progress") {
  history.replaceState(null, "", path);
  const request = vi.fn(async (url: string, init: RequestInit) => {
    if (url.startsWith("/api/jobs/page?")) {
      const params = new URLSearchParams(url.split("?")[1]);
      const items = jobs.filter(
        (job) =>
          (job.application_state === "in_progress") ===
          (params.get("view") === "in_progress"),
      );
      return Response.json({
        items,
        total: items.length,
        in_progress: jobs.filter(
          (job) => job.application_state === "in_progress",
        ).length,
      });
    }
    const [, , , id, action] = url.split("/");
    const index = jobs.findIndex((job) => job.id === id);
    if (index < 0)
      return Response.json({ detail: "Unknown job" }, { status: 404 });
    if (action === "variants")
      return Response.json(
        [1, 2, 3].map((version_num) => ({
          version_num,
          kind: version_num === 1 ? "draft" : "export",
          id: "v" + version_num,
          created_at: "2025-02-01",
        })),
      );
    const job = jobs[index];
    if (init.body) {
      const body = JSON.parse(String(init.body));
      if (action === "application")
        jobs[index] = { ...job, application_state: body.state };
      if (action === "outcomes") {
        if (body.tracking_revision !== job.tracking_revision)
          return Response.json({ detail: "Changed" }, { status: 409 });
        jobs[index] = {
          ...job,
          ...body,
          tracking_revision: body.tracking_revision + 1,
          submitted_version: body.submitted_variant_id
            ? Number(body.submitted_variant_id.slice(1))
            : null,
        };
      }
    }
    return Response.json(jobs[index]);
  });
  vi.stubGlobal("fetch", request);
  function Harness() {
    const { path, navigate } = useNavigation();
    const [data, update] = useState({
      jobs: [...jobs],
      profile: { preferences: {} },
      claims: [],
    } as unknown as Data);
    return (
      <Jobs
        active
        local
        data={data}
        path={path}
        discovery="/shortlist"
        navigate={navigate}
        run={(_, action) => void action()}
        buildResume={vi.fn()}
        patch={(changes) => update((prev) => ({ ...prev, ...changes }))}
      />
    );
  }
  render(<Harness />);
  return userEvent.setup();
}

it("keeps per-job drafts across returning, Back and archiving, then discards on request", async () => {
  const jobs = [item("A"), item("B")];
  const user = mount(jobs);
  await user.click(await button(/Developer A/));
  await user.click(await button("Record application"));
  fireEvent.change(screen.getByLabelText("Interview"), {
    target: { value: "2025-02-06" },
  });
  await user.click(await button("In progress"));
  await button(/Developer A.*Unsaved changes/);
  await user.click(await button(/Developer B/));
  await user.click(await button("Record application"));
  expect(screen.getByLabelText<HTMLInputElement>("Interview").value).toBe("");
  fireEvent.change(screen.getByLabelText("Screening"), {
    target: { value: "2025-02-03" },
  });
  history.back();
  await button(/Developer B.*Unsaved changes/);
  await user.click(await button(/Developer A/));
  await user.click(await button("Archive application"));
  await user.click(await button(/Developer A.*Unsaved changes/));
  await button("Resume history");
  expect(screen.getByLabelText<HTMLInputElement>("Interview").value).toBe(
    "2025-02-06",
  );
  await user.click(await button("Discard"));
  expect(screen.getByLabelText<HTMLInputElement>("Interview").value).toBe("");
  expect(jobs[0].outcomes).toEqual({});
});

it("records a specific export and links to it from the archive without reopening", async () => {
  const jobs = [
    item("A", { package_built: true, source_url: "https://example.com/job" }),
  ];
  const user = mount(jobs, "/shortlist/A#record=v2");
  await screen.findByRole("option", { name: /Saved v2/ });
  expect(screen.queryByRole("option", { name: /Saved v1/ })).toBeNull();
  expect(
    screen.getByLabelText<HTMLSelectElement>("Submitted résumé").value,
  ).toBe("v2");
  expect(
    screen
      .getByRole("link", { name: /Open original posting/ })
      .getAttribute("href"),
  ).toBe("https://example.com/job");
  fireEvent.change(screen.getByLabelText("Applied"), {
    target: { value: "2025-04-01" },
  });
  await user.click(await button("Save history"));
  await screen.findByText("Application history saved.");
  expect(jobs[0].submitted_variant_id).toBe("v2");
  await user.click(await button("Archive application"));
  await user.click(await button(/Developer A/));
  expect(screen.queryByRole("button", { name: "Build resume" })).toBeNull();
  await user.click(await button("Open submitted résumé v2"));
  expect(location.hash).toBe("#variant=v2");
  expect(jobs[0].application_state).toBe("completed");
});

it("preserves the draft while reviewing another tab's changes before an explicit save", async () => {
  const jobs = [item("A")];
  const user = mount(jobs, "/shortlist/A");
  await user.click(await button("Record application"));
  fireEvent.change(screen.getByLabelText("Interview"), {
    target: { value: "2025-02-06" },
  });
  jobs[0] = item("A", {
    tracking_revision: 1,
    outcomes: { applied: "2025-01-10" },
  });
  await user.click(await button("Save history"));
  await screen.findByText("Applied · 2025-01-10");
  expect(screen.getByLabelText<HTMLInputElement>("Interview").value).toBe(
    "2025-02-06",
  );
  await user.click(await button("Keep my draft for review"));
  expect(jobs[0].outcomes).toEqual({ applied: "2025-01-10" });
  fireEvent.change(screen.getByLabelText("Applied"), {
    target: { value: "2025-01-10" },
  });
  await user.click(await button("Save history"));
  await screen.findByText("Application history saved.");
  expect(jobs[0].outcomes).toEqual({
    applied: "2025-01-10",
    interview: "2025-02-06",
  });
});

it("schedules, reschedules and finishes actions without inventing a milestone", async () => {
  const jobs = [item("A")];
  const user = mount(jobs, "/shortlist/A");
  await user.click(await button("Plan next action"));
  fireEvent.change(screen.getByLabelText("Due date"), {
    target: { value: localDate(2) },
  });
  await user.type(screen.getByLabelText("Private note (optional)"), "private");
  await user.click(await button("Save history"));
  await screen.findByText("Application history saved.");
  expect(jobs[0].next_action?.note).toBe("private");
  await user.click(await button("Reschedule"));
  fireEvent.change(screen.getByLabelText("Due date"), {
    target: { value: localDate(3) },
  });
  await user.click(await button("Save history"));
  await waitFor(() => expect(jobs[0].next_action?.due).toBe(localDate(3)));
  await user.click(await button("Done"));
  await user.click(await button("Save history"));
  await waitFor(() => expect(jobs[0].next_action).toBeNull());
  expect(jobs[0].outcomes).toEqual({});
});

it("sends application search, stage and sort options together before pagination", async () => {
  const user = mount([item("A"), item("B")]);
  await button(/Developer A/);
  const latest = () =>
    new URLSearchParams(
      String(vi.mocked(fetch).mock.calls.at(-1)?.[0]).split("?")[1],
    );
  await user.selectOptions(
    screen.getByLabelText("Application status"),
    "awaiting",
  );
  await user.selectOptions(screen.getByLabelText("Sort applications"), "due");
  await user.type(screen.getByLabelText("Search applications"), "company c");
  await waitFor(() =>
    expect(Object.fromEntries(latest())).toMatchObject({
      view: "in_progress",
      status: "awaiting",
      sort: "due",
      search: "company c",
      offset: "0",
    }),
  );
  await user.click(await button("Clear filters"));
  await waitFor(() =>
    expect(Object.fromEntries(latest())).toEqual({
      view: "in_progress",
      limit: "20",
      offset: "0",
    }),
  );
});

it("shows a local seven-day agenda in due order without notes, distant or archived jobs", async () => {
  const jobs = [3, -1, 0, 8, 2].map((offset, i) =>
    item(String(i), {
      next_action: {
        title: "Action " + i,
        due: localDate(offset),
        note: "Secret",
      },
      application_state: i === 4 ? "completed" : "in_progress",
    }),
  );
  const navigate = vi.fn();
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => Response.json(jobs)),
  );
  render(<ActionAgenda navigate={navigate} />);
  await screen.findByText("Upcoming actions");
  expect(
    screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent),
  ).toEqual(["Overdue", "Today", "This week"]);
  expect(
    screen.getAllByText(/^Action/).map((element) => element.textContent),
  ).toEqual(["Action 1", "Action 2", "Action 0"]);
  expect(screen.queryByText(/Secret/)).toBeNull();
  fireEvent.click(await button(/Open Developer 2/));
  expect(navigate).toHaveBeenCalledWith("/shortlist/2#action");
});
