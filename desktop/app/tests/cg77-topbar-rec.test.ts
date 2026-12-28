// cg77 — the top-bar recording pill: compact, never over the search box, hidden on Calls (its own
// badge shows there), visible elsewhere, and a click jumps to the call. The real-layout check is
// `npm run screenshots -- 72-topbar` (1280/1440/2000 px; fails on overlap, a cut pill or a wrap).
// Deliberate break (applied, failed, reverted): dropping `screen !== "calls"` from recIndicatorVisible.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { recIndicatorVisible } from "../src/lib/recorder";

const src = readFileSync(new URL("../src/components/TopBar.svelte", import.meta.url), "utf8");

describe("top-bar recording pill", () => {
  it("shows while recording or paused, on every screen but Calls", () => {
    for (const phase of ["recording", "paused"]) {
      for (const s of ["ask", "activity", "library", "graph", "review", "conflicts", "schema", "settings"]) {
        expect(recIndicatorVisible(phase, s), `${phase}/${s}`).toBe(true);
      }
      expect(recIndicatorVisible(phase, "calls")).toBe(false);
    }
  });
  it("is hidden when nothing records", () => {
    for (const phase of ["idle", "stopped", null, undefined]) expect(recIndicatorVisible(phase, "ask")).toBe(false);
  });
  it("uses that rule and a click goes to the call", () => {
    expect(src).toMatch(/recIndicatorVisible\(recorder\.status\.phase, ui\.route\.screen\)/);
    expect(src).toMatch(/ui\.go\("calls"\);\s*recorder\.openPanel\(\)/);
  });
  it("cannot push the search box: pill does not shrink, the project switcher does", () => {
    expect(src).toMatch(/\.rec-ind \{[^}]*flex: none/);
    expect(src).toMatch(/\.switcher \{[^}]*min-width: 0/);
  });
});
