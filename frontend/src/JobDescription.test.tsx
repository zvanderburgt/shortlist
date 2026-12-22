import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { JobDescription, rolePreview } from "./JobDescription";

it("keeps long postings short even without visual line clamping", () => {
  const text = "Build APIs. ".repeat(100);
  expect(rolePreview(text)).toBe(text.slice(0, 299) + "…");
});

it("formats flattened postings without breaking salary ranges or ordinary prose", () => {
  render(
    <JobDescription text="We offer benefits to all staff. Salary: $80,000 - $95,000 Requirements • 3+ years in sales • Fluent French" />,
  );
  expect(screen.getByText("We offer benefits to all staff.")).toBeTruthy();
  expect(screen.getByRole("heading", { name: "Requirements" })).toBeTruthy();
  expect(screen.getAllByRole("listitem").map((li) => li.textContent)).toEqual([
    "3+ years in sales",
    "Fluent French",
  ]);
  expect(screen.getByText("3+ years").tagName).toBe("STRONG");
  expect(screen.getByText("$80,000").parentElement?.textContent).toBe(
    "$80,000 - $95,000",
  );
});
