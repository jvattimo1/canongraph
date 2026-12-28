// cg153 — one status chip in the top bar: Ready / Working: N of M files / Needs attention + reason.
// Deliberate break (applied, failed, reverted): moving the `engineReachable === false` check below
// the progress check → "an unreachable engine needs attention even mid-import" failed.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { statusChip, type ChipInput } from "../src/lib/statusChip";

const base = (o: Partial<ChipInput> = {}): ChipInput => ({
  engineStopped: false,
  engineReachable: true,
  memoryInUse: false,
  engineBusy: false,
  health: "ok",
  healthProblems: 0,
  llm: { text: "off", tone: "off" },
  stages: null,
  queue: { running: 0, done: 0, total: 0, extracting: 0 },
  ...o,
});
const stages = (s: [number, number], e: [number, number]) => ({ searchable: { done: s[0], total: s[1] }, extracted: { done: e[0], total: e[1] } });

describe("status chip", () => {
  it("Ready when all is well, and a local model that is off is not a fault", () => {
    const c = statusChip(base());
    expect(c).toMatchObject({ kind: "ready", text: "Ready", reason: null });
    expect(c.lines.join("\n")).toContain("Local model: off (optional — answers still work)");
    expect(statusChip(base({ llm: { text: "ready", tone: "ok" } })).kind).toBe("ready");
  });
  it("Working: N of M files while files are read, then while facts are found", () => {
    expect(statusChip(base({ stages: stages([412, 803], [0, 412]) }))).toMatchObject({ kind: "working", text: "Working: 412 of 803 files", target: "imports" });
    expect(statusChip(base({ stages: stages([803, 803], [100, 803]) })).text).toBe("Working: 100 of 803 files");
    expect(statusChip(base({ stages: stages([803, 803], [803, 803]) })).kind).toBe("ready");
    // an engine without a queue: the app's own
    expect(statusChip(base({ queue: { running: 3, done: 2, total: 5, extracting: 0 } })).text).toBe("Working: 2 of 5 files");
    expect(statusChip(base({ queue: { running: 0, done: 5, total: 5, extracting: 2 } })).text).toBe("Working: 3 of 5 files");
  });
  it("Needs attention, with the reason, when the engine stopped or cannot be reached", () => {
    expect(statusChip(base({ engineStopped: true }))).toMatchObject({ kind: "attention", text: "Needs attention", reason: "The engine stopped", target: "diagnostics" });
    expect(statusChip(base({ engineReachable: false }))).toMatchObject({ kind: "attention", reason: "The engine cannot be reached" });
    expect(statusChip(base({ memoryInUse: true })).reason).toBe("This project is open somewhere else");
  });
  it("an unreachable engine needs attention even mid-import", () => {
    expect(statusChip(base({ engineReachable: false, stages: stages([1, 9], [0, 1]) })).kind).toBe("attention");
  });
  it("health problems and a failed local model need attention and open their detail", () => {
    expect(statusChip(base({ health: "warn", healthProblems: 2, healthProblem: "A watched folder is not being watched" }))).toMatchObject({
      kind: "attention",
      reason: "A watched folder is not being watched",
      target: "diagnostics",
    });
    expect(statusChip(base({ health: "alert", healthProblems: 1 })).reason).toBe("1 thing to look at");
    expect(statusChip(base({ llm: { text: "stopped after errors", tone: "warn" } }))).toMatchObject({ kind: "attention", reason: "Local model: stopped after errors", target: "models" });
  });
  it("still starting is Working, not a fault", () => {
    expect(statusChip(base({ engineReachable: null, health: null }))).toMatchObject({ kind: "working", text: "Starting…" });
  });
  it("keeps every line the old marks showed in the hover text", () => {
    const c = statusChip(base({ health: "warn", healthProblems: 1, healthProblem: "Low disk", llm: { text: "ready", tone: "ok" }, stages: stages([1, 2], [0, 1]) }));
    expect(c.lines).toEqual(["Engine running on this Mac", "Health: 1 thing to look at (Low disk)", "Local model: ready", "Importing: 1 of 2 files"]);
  });
  it("the top bar shows the chip in place of the three marks, and a click opens the detail", () => {
    const t = readFileSync(new URL("../src/components/TopBar.svelte", import.meta.url), "utf8");
    expect(t).toContain('data-testid="status-chip"');
    expect(t).not.toMatch(/class="health-dot|class="llm-pill|class="engine"/);
    expect(t).toMatch(/chip\.target === "imports" && \(importer\.current\.length \|\| importer\.background\.length\)\) importer\.trayOpen = true/);
    expect(t).toContain('ui.go("settings", "models")');
    expect(t).toContain('ui.go("settings", "diagnostics")');
  });
});
