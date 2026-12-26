import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ProfilePage } from "./Profile";
import { Data } from "./api";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("keeps hard limits and existing profile fields when adding targets", async () => {
  const user = userEvent.setup();
  const profile = {
    version: 1,
    preferences: {
      target_roles: [],
      target_locations: [],
      work_modes: ["remote", "hybrid"],
      blocked_terms: [],
      blocked_companies: [],
      dealbreakers: [],
      min_salary_cad: 70000,
      legacy: "keep",
      resume_contact: "selected",
    },
    expanded_roles: {},
    skill_aliases: {},
  };
  const request = vi.fn(async (_path: string, _init: RequestInit) =>
    Response.json(profile),
  );
  vi.stubGlobal("fetch", request);
  vi.stubGlobal("scrollTo", vi.fn());
  const page = (approved: boolean) => (
    <ProfilePage
      panel="preferences"
      data={
        {
          profile,
          locations: [],
          docs: [
            {
              source_doc_id: "selected",
              filename: "Resume",
              uploaded_at: "2026-04-01",
              confirmed_at: "2026-04-01",
              has_contact: approved,
            },
          ],
          claims: [],
        } as unknown as Data
      }
      patch={vi.fn()}
      run={(_, fn) => void fn()}
      next={vi.fn()}
    />
  );
  const { rerender } = render(page(true));
  rerender(page(false));
  expect(
    screen.getByLabelText<HTMLSelectElement>("Default contact details").value,
  ).toBe("selected");
  await user.click(screen.getByLabelText("Prefer remote"));
  await user.click(screen.getByLabelText("Require a posted salary"));
  await user.click(screen.getByLabelText("senior"));
  await user.type(screen.getByLabelText(/Roles to exclude/), "Sales\nSupport");
  await user.type(
    screen.getByLabelText("Preferred work context"),
    "Small team",
  );
  await user.type(screen.getByLabelText(/Target annual salary from/), "85000");
  const high = screen.getByLabelText(/Target annual salary to/);
  await user.type(high, "9000");
  const save = screen.getByText(/Save & continue/);
  await user.click(save);
  expect(request).not.toHaveBeenCalled();
  await user.type(high, "0");
  await user.click(save);
  expect(JSON.parse(String(request.mock.calls[0][1].body)).version).toBe(1);
  expect(
    JSON.parse(String(request.mock.calls[0][1].body)).preferences,
  ).toMatchObject({
    legacy: "keep",
    resume_contact: "selected",
    min_salary_cad: "70000",
    work_modes: ["remote", "hybrid"],
    preferred_work_modes: ["remote"],
    require_salary: true,
    desired_seniority: ["senior"],
    avoid_roles: ["Sales", "Support"],
    work_context: "Small team",
    target_salary_min_cad: 85000,
    target_salary_max_cad: 90000,
  });
});

it("keeps a conflicting draft until the user chooses to reload the saved limits", async () => {
  const user = userEvent.setup();
  const profile = {
    version: 2,
    preferences: {
      target_roles: [],
      target_locations: [],
      work_modes: [],
      blocked_terms: [],
      blocked_companies: [],
      dealbreakers: [],
      resume_sources: null,
      resume_contact: null,
    },
    expanded_roles: {},
    skill_aliases: {},
  };
  const latest = {
    ...profile,
    version: 3,
    preferences: {
      ...profile.preferences,
      resume_sources: [],
      resume_contact: "",
    },
  };
  const request = vi
    .fn()
    .mockResolvedValueOnce(
      Response.json({ detail: "Conflict" }, { status: 409 }),
    )
    .mockResolvedValueOnce(Response.json(latest));
  vi.stubGlobal("fetch", request);
  const patch = vi.fn();
  const next = vi.fn();
  render(
    <ProfilePage
      panel="preferences"
      data={{ profile, docs: [], claims: [], locations: [] } as unknown as Data}
      patch={patch}
      run={(_, fn) => void fn()}
      next={next}
    />,
  );
  const context = screen.getByLabelText<HTMLTextAreaElement>(
    "Preferred work context",
  );
  await user.type(context, "My draft");
  await user.click(screen.getByText(/Save & continue/));
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("No sources");
  expect(alert.textContent).toContain("No contact details");
  expect(context.value).toBe("My draft");
  expect(patch).not.toHaveBeenCalled();
  expect(next).not.toHaveBeenCalled();
  await user.click(screen.getByText(/Discard draft and reload/));
  expect(patch).toHaveBeenCalledWith({ profile: latest });
  expect(request).toHaveBeenCalledTimes(2);
});
