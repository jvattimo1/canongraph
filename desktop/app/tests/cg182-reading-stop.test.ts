// cg182: Reading can be stopped from the page, and a day's limit in calls is set there (canongraph/reading.py).
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { DAILY_CALLS_MAX, parseDayLimit } from "../src/lib/readingLimit";

const panel = readFileSync(new URL("../src/components/ReadingPanel.svelte", import.meta.url), "utf8");
const api = readFileSync(new URL("../src/lib/api.ts", import.meta.url), "utf8");

describe("the day's limit field", () => {
  it("empty means no limit", () => {
    expect(parseDayLimit("")).toBeNull();
    expect(parseDayLimit("  ")).toBeNull();
  });
  it("takes a whole number from 1 to 100000", () => {
    expect(parseDayLimit("1")).toBe(1);
    expect(parseDayLimit(" 250 ")).toBe(250);
    expect(parseDayLimit(String(DAILY_CALLS_MAX))).toBe(DAILY_CALLS_MAX);
  });
  it("refuses anything else, so nothing wrong is saved", () => {
    for (const t of ["0", "-3", "1.5", "abc", "100001", "1e3"]) expect(parseDayLimit(t)).toBeUndefined();
  });
});

describe("the Reading panel", () => {
  it("shows Stop only while a run is going, disabled and 'Stopping…' once pressed", () => {
    expect(panel).toMatch(/\{#if st\.running\}\s*<button[\s\S]*?disabled=\{S\.stopAsked \|\| st\.stopping\}[\s\S]*?data-testid="reading-stop"/);
    expect(panel).toContain('S.stopAsked || st.stopping ? "Stopping…" : "Stop"');
    expect(panel).toContain("if (!st.running) S.stopAsked = false;");     // back to normal when the run ends
    expect(panel).toContain("reading.stop()");
  });
  it("keeps Read now disabled while running, beside Stop", () => {
    expect(panel).toContain("disabled={busy || st.running}");
    expect(panel.indexOf('data-testid="reading-now"')).toBeLessThan(panel.indexOf('data-testid="reading-stop"'));
  });
  it("shows the calls today and saves the day's limit through the settings call", () => {
    expect(panel).toContain("Calls today: {st.calls_today ?? 0}");
    expect(panel).toContain('data-testid="reading-daily-calls"');
    expect(panel).toContain("save({ daily_calls: v })");
  });
  it("the new wording has no dollars", () => {
    const mine = panel.slice(panel.indexOf("reading-limit") - 40, panel.indexOf("reading-limit") + 400);
    expect(mine).not.toContain("$");
    expect(panel).not.toMatch(/Calls today[^<]*\$/);
  });
});

describe("api", () => {
  it("has the stop route and the new fields", () => {
    expect(api).toContain('"/api/v1/reading/stop"');
    expect(api).toContain("daily_calls: number | null");
    expect(api).toContain("calls_today?: number");
    expect(api).toContain("stopping?: boolean");
  });
});
