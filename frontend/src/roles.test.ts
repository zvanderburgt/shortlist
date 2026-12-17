import { describe, expect, it } from "vitest";
import { adjacentOptions, roles, suggestions } from "./roles";

describe("roles and adjacent suggestions", () => {
  it("includes common target roles like Software Developer alongside non-tech titles", () => {
    expect(roles).toContain("Software Developer");
    expect(roles).toContain("Software Engineer");
    expect(roles).toContain("Registered Nurse");
    expect(roles).toContain("Electrician");
    expect(roles).toContain("Accountant");
  });

  it("keeps adjacent options focused on software roles for Software Developer", () => {
    const options = adjacentOptions(["Software Developer"]);
    expect(options.slice(0, 6)).toEqual([
      "Software Engineer",
      "Full-Stack Developer",
      "Backend Developer",
      "Frontend Developer",
      "Web Developer",
      "Application Developer",
    ]);
    expect(options).toContain("DevOps Engineer");
    expect(options).not.toContain("Software Developer");
    expect(options).not.toContain("Registered Nurse");
    expect(options).not.toContain("Electrician");
    expect(options).not.toContain("Cook");
    expect(options).not.toContain("Cashier");
  });

  it("keeps adjacent options focused on healthcare for Registered Nurse", () => {
    const options = adjacentOptions(["Registered Nurse"]);
    expect(options[0]).toBe("Registered Practical Nurse");
    expect(options).not.toContain("Registered Nurse");
    expect(options).not.toContain("Software Developer");
    expect(options).not.toContain("Electrician");
  });

  it("matches seniority-prefixed and specialized custom targets accurately", () => {
    const react = adjacentOptions(["Senior React Developer"]);
    expect(react).toContain("Frontend Developer");
    expect(react).toContain("Software Developer");
    expect(react).not.toContain("Registered Nurse");

    const icu = adjacentOptions(["ICU Nurse"]);
    expect(icu).toContain("Registered Nurse");
    expect(icu).not.toContain("Software Developer");

    const dataEntry = adjacentOptions(["Data Entry Specialist"]);
    expect(dataEntry).toContain("Administrative Assistant");
    expect(dataEntry).not.toContain("Data Scientist");
  });

  it("interleaves adjacent options across multiple targets and returns empty for no targets", () => {
    expect(adjacentOptions([])).toEqual([]);
    const combined = adjacentOptions(["Registered Nurse", "Electrician"]);
    expect(combined.slice(0, 2)).toEqual([
      "Registered Practical Nurse",
      "Industrial Electrician",
    ]);
    expect(combined).not.toContain("Software Developer");
  });

  it("excludes chosen adjacent roles from quick suggestions", () => {
    const picks = suggestions(["Software Developer"], ["Software Engineer"]);
    expect(picks).toHaveLength(6);
    expect(picks).not.toContain("Software Engineer");
    expect(picks).not.toContain("Software Developer");
    expect(picks[0]).toBe("Full-Stack Developer");
  });
});
