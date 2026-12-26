import { afterEach, it, expect, vi } from "vitest";
import { render, screen, cleanup } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { DeliveryHistory, DigestSettings, MorningDigest } from "./Digest";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("shows an empty delivery history only after a successful retry", async () => {
  const user = userEvent.setup();
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce(Response.json([])),
  );
  render(<DeliveryHistory />);
  expect(screen.getByText("Loading delivery history…")).toBeTruthy();
  await screen.findByText(/Couldn’t load delivery history/);
  expect(screen.queryByText("No reports or tests yet.")).toBeNull();
  await user.click(screen.getByText("Retry"));
  await screen.findByText("No reports or tests yet.");
});

it("saves personalized report content without an email account", async () => {
  const user = userEvent.setup();
  const save = vi.fn();
  vi.stubGlobal("fetch", async (_url: string, init: RequestInit) => {
    if (init.method === "PUT") {
      const body = JSON.parse(String(init.body));
      save(body);
      return Response.json(body);
    }
    return Response.json({
      version: 0,
      enabled: false,
      empty: false,
      personalized: false,
      at: "07:00",
      timezone: "UTC",
      min_fit: 50,
      limit: 5,
      mail: null,
    });
  });
  render(<DigestSettings expanded run={(_, fn) => void fn()} />);
  const personalized = await screen.findByRole("checkbox", {
    name: "Personalized matches",
    description: /profile in the report/,
  });
  expect(
    screen.getByLabelText<HTMLInputElement>("Email the daily digest").disabled,
  ).toBe(true);
  await user.click(personalized);
  await user.click(screen.getByText("Save digest"));
  await screen.findByText("Digest settings saved.");
  expect(save).toHaveBeenCalledWith(
    expect.objectContaining({ personalized: true, mail: null, enabled: false }),
  );
});

it("saves Resend with daily delivery off and only tests on request", async () => {
  const user = userEvent.setup();
  const post = vi.fn();
  const initial = {
    version: 0,
    enabled: false,
    empty: false,
    personalized: false,
    at: "07:00",
    timezone: "UTC",
    min_fit: 50,
    limit: 5,
    mail: null,
  };
  const save = vi.fn();
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    if (init.method === "GET") return Response.json(initial);
    if (init.method === "PUT") {
      const { password, ...body } = JSON.parse(String(init.body));
      save(body, password);
      return Response.json({ ...body, version: 1 });
    }
    post(url);
    return Response.json({ status: "sent" });
  });
  render(<DigestSettings run={(_, fn) => void fn()} />);
  await user.click(screen.getByText("Morning digest & email"));
  await user.selectOptions(
    await screen.findByLabelText("Email account"),
    "resend",
  );
  await user.type(screen.getByLabelText("Resend API key"), "demo");
  await user.type(screen.getByLabelText("Sender email"), "a@example.com");
  await user.type(screen.getByLabelText("Recipient email"), "b@example.com");
  const watch = screen.getByLabelText(/Include Watch jobs/) as HTMLInputElement;
  expect(watch.checked).toBe(false);
  await user.click(watch);
  await user.click(screen.getByText("Save digest"));
  await screen.findByText("Digest settings saved.");
  expect(save).toHaveBeenCalledWith(
    expect.objectContaining({
      enabled: false,
      include_watch: true,
      personalized: false,
      mail: expect.objectContaining({
        host: "smtp.resend.com",
        port: 587,
        username: "resend",
      }),
    }),
    "demo",
  );
  expect(screen.queryByDisplayValue("demo")).toBeNull();
  expect(post).not.toHaveBeenCalled();
  await user.click(screen.getByText("Send test email"));
  await screen.findByText("Accepted by mail server");
  expect(post).toHaveBeenCalledWith("/api/digests/test");
});

it("keeps the scheduled report separate from current inbox results", async () => {
  const user = userEvent.setup();
  const date = new Date().toISOString();
  const report = {
    start: date,
    end: date,
    matches: 0,
    new: 2,
    fetched: 3,
    tokens: 20,
    usd: 0,
    min_fit: 50,
    top: [],
    warnings: ["budget_cap_reached"],
  };
  vi.stubGlobal("fetch", async () =>
    Response.json({
      next_at: date,
      preview: report,
      latest: {
        ...report,
        matches: 1,
        top: [
          {
            title: "Nurse",
            company: "Pine",
            source: "Lever",
            fit: 70,
            url: "https://jobs.lever.co/pine",
          },
        ],
      },
    }),
  );
  const browse = vi.fn();
  const configure = vi.fn();
  render(<MorningDigest browse={browse} configure={configure} />);
  await screen.findByText(/Top matches/);
  expect(
    screen
      .getByRole("link", { name: "Lever · Nurse at Pine" })
      .getAttribute("href"),
  ).toBe("https://jobs.lever.co/pine");
  expect(
    screen.queryByText(/Check Sources and Ops|budget cap reached/),
  ).toBeNull();
  await user.click(screen.getByText("Review discovered jobs"));
  expect(browse).toHaveBeenCalledWith(undefined, 50);
  expect(screen.queryByText(/No recommendations/)).toBeNull();
  await user.click(screen.getByText("Preview last 24 hours"));
  await user.click(
    screen.getByRole("button", { name: "Browse current inbox" }),
  );
  expect(browse).toHaveBeenLastCalledWith();
  await user.click(screen.getByRole("button", { name: "Digest settings" }));
  expect(configure).toHaveBeenCalledOnce();
  expect(
    screen.getByRole("button", { name: /0 Matches scoring 50/ }),
  ).toBeTruthy();
});

it("links new recommendations to exact posting IDs and preserves older source links", async () => {
  const user = userEvent.setup();
  const openListing = vi.fn();
  const now = new Date().toISOString();
  const match = {
    title: "Developer",
    company: "Lake",
    source: "Lever",
    fit: 87,
    url: "https://example.com/1",
  };
  vi.stubGlobal("fetch", async () =>
    Response.json({
      latest: null,
      next_at: now,
      preview: {
        start: now,
        end: now,
        matches: 2,
        new: 2,
        fetched: 3,
        tokens: 10,
        usd: 0,
        min_fit: 50,
        top: [
          { ...match, listing_id: "one" },
          { ...match, title: "Earlier listing", url: "https://example.com/2" },
        ],
        watch: [
          {
            ...match,
            title: "Watch listing",
            listing_id: "three",
            url: "https://example.com/3",
          },
        ],
        watch_count: 1,
      },
    }),
  );
  render(<MorningDigest browse={vi.fn()} openListing={openListing} />);
  const link = await screen.findByRole("link", { name: "Developer" });
  expect(link.getAttribute("href")).toBe("/shortlist#listing=one");
  await user.click(link);
  expect(openListing).toHaveBeenCalledWith("one");
  expect(screen.queryByRole("link", { name: "Earlier listing" })).toBeNull();
  expect(
    screen
      .getByRole("link", { name: "Lever · Earlier listing at Lake" })
      .getAttribute("href"),
  ).toBe("https://example.com/2");
  await user.click(screen.getByText("Watch jobs (1)"));
  await user.click(screen.getByRole("link", { name: "Watch listing" }));
  expect(openListing).toHaveBeenLastCalledWith("three");
});
