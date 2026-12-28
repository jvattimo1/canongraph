// cg183: a number field whose text is not a number reports value "" (WebKit lets letters be typed
// into <input type="number">). That must not be read as "empty = no limit" and clear a saved limit.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { parseDayLimit } from "../src/lib/readingLimit";

const panel = readFileSync(new URL("../src/components/ReadingPanel.svelte", import.meta.url), "utf8");

describe("the day's limit field with text that is not a number", () => {
  it("an empty value from a field the browser marks as bad input is refused, not saved as no limit", () => {
    expect(parseDayLimit("", true)).toBeUndefined();
    expect(parseDayLimit("", false)).toBeNull();
    expect(parseDayLimit("12", false)).toBe(12);
  });
  it("the panel passes the field's badInput to the parser", () => {
    expect(panel).toContain("validity.badInput");
    expect(panel).toContain("parseDayLimit(S.limitText, limitBad)");
  });
});
