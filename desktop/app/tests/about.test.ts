import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { APP_VERSION, findLines, noUpdater, summarizeNotices, updateSentence } from "../src/lib/about";

const NOTICES = readFileSync(new URL("../../../legal/THIRD_PARTY_NOTICES.txt", import.meta.url), "utf8");

describe("about", () => {
  it("reads the version from package.json", () => {
    expect(APP_VERSION).toMatch(/^\d+\.\d+\.\d+/);
  });

  it("summarizes the generated notices header", () => {
    const s = summarizeNotices(NOTICES);
    expect(s.fingerprint).toMatch(/^[0-9a-f]{64}$/);
    expect(s.bundled).toBeGreaterThan(100);
    expect(s.downloaded).toBeGreaterThan(0);
  });

  it("credits the Apache-2.0 contributors", () => {
    expect(NOTICES).toContain("@samjatkinson1");
    expect(NOTICES).toContain("@mistakeknot");
  });

  it("finds lines case-insensitively, capped", () => {
    expect(findLines("a\nOnnxRuntime\nb\nonnxruntime", "ONNXRUNTIME")).toEqual([1, 3]);
    expect(findLines("x\nx\nx", "x", 2)).toEqual([0, 1]);
    expect(findLines("x", "  ")).toEqual([]);
  });

  it("the default update hook explains there is no updater", async () => {
    expect(await noUpdater()).toMatch(/not available/);
  });
});

describe("about → the real updater", () => {
  it("says what the updater found", () => {
    expect(updateSentence({ current: "2.1.0", available: true, version: "2.2.0" })).toBe("CanonGraph 2.2.0 is available (you have 2.1.0).");
    expect(updateSentence({ current: "2.1.0", available: false, version: null })).toMatch(/up to date — CanonGraph 2\.1\.0/);
  });
  it("the panel defaults to the shell updater inside the app", async () => {
    const { readFileSync } = await import("node:fs");
    const src = readFileSync(new URL("../src/components/AboutPanel.svelte", import.meta.url), "utf8");
    expect(src).toMatch(/checkForUpdates = hasTauri\(\) \? shellUpdater : noUpdater/);
    expect(src).toMatch(/shell\.updateCheck\(\)/);
    expect(src).toMatch(/shell\.updateInstall\(\)/);
  });
});
