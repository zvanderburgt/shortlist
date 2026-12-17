import { afterEach, it, vi, expect } from "vitest";
import { render, screen, cleanup } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Matching } from "./Matching";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("requires consent and sends the reviewed profile hash with separate Go credentials", async () => {
  const user = userEvent.setup();
  const saves: unknown[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit) => {
      expect(url).toBe("/api/sources/matching");
      if (init.method === "PUT") {
        saves.push(JSON.parse(String(init.body)));
        return Response.json({
          mode: "cloud",
          provider: "go",
          model: "text-embedding-3-small",
          price: 0.02,
          approved_hash: "abc",
          dimensions: 1536,
        });
      }
      return Response.json({
        config: { mode: "off" },
        preview: "Warehouse supervisor",
        hash: "abc",
        sample: "Coordinate inventory",
        endpoints: { openai: "openai", go: "go" },
        go_rates: {
          "text-embedding-3-small": 0.02,
          "qwen3-embedding-8b": 0.01,
        },
      });
    }),
  );
  render(<Matching run={(_, fn) => void fn()} />);
  await user.click(screen.getByText("Semantic matching"));
  await user.selectOptions(
    await screen.findByLabelText("Semantic matching mode"),
    "cloud",
  );
  await user.selectOptions(screen.getByLabelText("Embedding provider"), "go");
  expect(screen.getByText("Warehouse supervisor")).toBeTruthy();
  await user.type(screen.getByLabelText("Embedding API key"), "demo");
  await user.click(
    screen.getByRole("button", { name: "Test and enable Cloud" }),
  );
  expect(saves).toHaveLength(0);
  await user.click(screen.getByRole("checkbox"));
  await user.click(
    screen.getByRole("button", { name: "Test and enable Cloud" }),
  );
  await screen.findByText(/Saved. Choose Rank/);
  expect(saves).toEqual([
    {
      mode: "cloud",
      provider: "go",
      model: "text-embedding-3-small",
      key: "demo",
      price: 0.02,
      approved_hash: "abc",
      consent: true,
    },
  ]);
  expect(
    (screen.getByLabelText("Embedding API key") as HTMLInputElement).value,
  ).toBe("");
});

it("reuses a saved OpenCode Go connection without asking for an API key", async () => {
  const user = userEvent.setup();
  const saves: unknown[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit) => {
      expect(url).toBe("/api/sources/matching");
      if (init.method === "PUT") {
        saves.push(JSON.parse(String(init.body)));
        return Response.json({
          mode: "cloud",
          provider: "go",
          model: "text-embedding-3-small",
          price: 0.02,
          saved_id: "p1",
          approved_hash: "abc",
          dimensions: 1536,
        });
      }
      return Response.json({
        config: { mode: "off" },
        preview: "Warehouse supervisor",
        hash: "abc",
        sample: "Coordinate inventory",
        endpoints: { openai: "openai", go: "go" },
        go_rates: {
          "text-embedding-3-small": 0.02,
          "qwen3-embedding-8b": 0.01,
        },
        connections: [{ id: "p1", provider: "go", slots: ["fast", "deep"] }],
      });
    }),
  );
  render(<Matching run={(_, fn) => void fn()} />);
  await user.click(screen.getByText("Semantic matching"));
  await user.selectOptions(
    await screen.findByLabelText("Semantic matching mode"),
    "cloud",
  );
  expect(
    (screen.getByLabelText("Embedding provider") as HTMLSelectElement).value,
  ).toBe("go");
  expect(
    (screen.getByLabelText("API credentials") as HTMLSelectElement).value,
  ).toBe("p1");
  expect(screen.queryByLabelText("Embedding API key")).toBeNull();
  await user.click(screen.getByRole("checkbox"));
  await user.click(
    screen.getByRole("button", { name: "Test and enable Cloud" }),
  );
  await screen.findByText(/Saved. Choose Rank/);
  expect(saves).toEqual([
    {
      mode: "cloud",
      provider: "go",
      model: "text-embedding-3-small",
      saved_id: "p1",
      price: 0.02,
      approved_hash: "abc",
      consent: true,
    },
  ]);
  await user.selectOptions(screen.getByLabelText("API credentials"), "");
  expect(screen.getByLabelText("Embedding API key")).toBeTruthy();
});
