// s8 b4b L2 (+ review L5): the recording consent dialog answers Escape like "Not now"; focus starts on the dialog
// itself, never on "I understand", and Tab stays inside it.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { trapTab } from "../src/lib/focustrap";

describe("s8 L2 consent dialog keyboard", () => {
  const src = readFileSync("src/components/RecordPanel.svelte", "utf8");
  it("listens for Escape while the dialog is open and closes it", () => {
    expect(src).toMatch(/<svelte:window onkeydown=\{onKey\} \/>/);
    expect(src).toMatch(/e\.key === "Escape"[\s\S]{0,120}R\.consentOpen = false/);
  });
  it("focus goes to the dialog, not to the affirmative button", () => {
    expect(src).toMatch(/consentEl\.focus\(\)/);
    expect(src).toMatch(/tabindex="-1" bind:this=\{consentEl\}/);
    expect(src).not.toMatch(/bind:this=\{consentBtn\}/);
  });
});

describe("s8 review L5 trapTab", () => {
  const dialog = { n: "dialog" }; const notNow = { n: "notNow" }; const ok = { n: "ok" }; const outside = { n: "outside" };
  const inside = (el: unknown) => el === dialog || el === notNow || el === ok;
  const t = (active: unknown, shift: boolean) => trapTab([notNow, ok], dialog, active as never, shift, inside as never);
  it("from the dialog, Tab goes to the first control and Shift+Tab to the last", () => {
    expect(t(dialog, false)).toBe(notNow);
    expect(t(dialog, true)).toBe(ok);
  });
  it("wraps at both ends and lets the browser move inside", () => {
    expect(t(ok, false)).toBe(notNow);
    expect(t(notNow, true)).toBe(ok);
    expect(t(notNow, false)).toBeNull();
    expect(t(ok, true)).toBeNull();
  });
  it("focus that got outside is pulled back in", () => {
    expect(t(outside, false)).toBe(notNow);
    expect(t(null, true)).toBe(ok);
  });
});
