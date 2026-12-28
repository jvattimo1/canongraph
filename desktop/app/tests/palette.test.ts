import { describe, expect, it } from "vitest";
import { KNOWN_SLOTS, PALETTE_SIZE, hash32, typeIndex, typeLabel, typeVar } from "../src/lib/palette";

describe("type palette", () => {
  it("is deterministic across calls and case", () => {
    for (const t of ["person", "widget", "Supply_Chain", "x"]) {
      expect(typeIndex(t)).toBe(typeIndex(t));
      expect(typeIndex(t.toUpperCase())).toBe(typeIndex(t));
    }
  });

  it("stays inside the palette", () => {
    for (let i = 0; i < 500; i++) {
      const k = typeIndex("type" + i);
      expect(k).toBeGreaterThanOrEqual(0);
      expect(k).toBeLessThan(PALETTE_SIZE);
    }
  });

  it("gives the common types distinct colours", () => {
    const slots = Object.values(KNOWN_SLOTS);
    expect(new Set(slots).size).toBe(slots.length);
  });

  it("uses a stable hash (FNV-1a)", () => {
    expect(hash32("")).toBe(0x811c9dc5);
    expect(hash32("a")).toBe(0xe40c292c);
  });

  it("keeps documents neutral", () => {
    expect(typeVar("document")).toBe("--type-document");
    expect(typeVar("person")).toMatch(/^--type-\d$/);
  });
});

describe("type display labels", () => {
  it("shows the stored `deal` type as Project, without touching its key or colour slot", () => {
    expect(typeLabel("deal")).toBe("Project");
    expect(typeLabel("Deal")).toBe("Project");
    expect(typeIndex("deal")).toBe(KNOWN_SLOTS.deal);
    expect(typeLabel("risk")).toBe("Risk");
    expect(typeLabel("health_condition")).toBe("Health condition");
  });
});
