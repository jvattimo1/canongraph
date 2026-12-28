// cg316: the search check line on the Documents screen: the line, the warning, the list of misses.
// Rendered on the server side of Svelte from invented data.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { render } from "svelte/server";
import { recallLine, recallMisses, recallWarning, type RecallResult, type RecallStatus } from "../src/lib/recallCheck";

const result = (found: number, probes: number): RecallResult => ({
  at: "2027-03-03T10:00:00+00:00", fingerprint: "f", probes, found, pct: (100 * found) / probes,
  by_kind: { cell: { probes, found }, heading: { probes: 0, found: 0 } },
  by_document: [
    { doc_id: "a.xlsx", name: "nursery.xlsx", probes: 6, found: 2 },
    { doc_id: "b.docx", name: "planting-guide.docx", probes: 3, found: 3 },
    { doc_id: "c.xlsx", name: "orchard.xlsx", probes: 3, found: 2 },
  ],
  missed: [],
});
const status = (r: RecallResult): RecallStatus => ({ result: r, line: null, warning: recallWarning(r), stale: false, running: false, note: "", advice: "" });

async function html(r: RecallResult): Promise<string> {
  const { default: C } = await import("../src/components/RecallCheck.svelte");
  return render(C, { props: { initial: status(r) } }).body;
}

describe("the line", () => {
  it("says found N of M and the percentage", () => {
    expect(recallLine(result(56, 60))).toBe("Search check: found 56 of 60 facts it looked for (93%)");
  });
  it("says so when nothing could be looked for", () => {
    expect(recallLine({ ...result(0, 1), probes: 0 })).toContain("no facts");
  });
});

describe("the warning", () => {
  it("is off at 80% and over, on below", () => {
    expect(recallWarning(result(48, 60))).toBe(false);
    expect(recallWarning(result(47, 60))).toBe(true);
  });
  it("shows the advice only under 80%", async () => {
    expect(await html(result(56, 60))).not.toContain("hard to find");
    const low = await html(result(30, 60));
    expect(low).toContain("Some documents may be hard to find. Re-importing them, or importing the original files, usually helps.");
    expect(low).toMatch(/class="recall [^"]*\bwarn"/);
  });
});

describe("the list of what was missed", () => {
  it("names the documents with misses, most first, with how many of how many", async () => {
    expect(recallMisses(result(7, 12)).map((m) => m.name)).toEqual(["nursery.xlsx", "orchard.xlsx"]);
    const h = await html(result(7, 12));
    expect(h).toContain("What was missed");
    expect(h).toContain("nursery.xlsx: 2 of 6 found");
    expect(h).not.toContain("planting-guide.docx");
  });
  it("says plainly what the number is and is not, and has a Check again button", async () => {
    const h = await html(result(7, 12));
    expect(h).toContain("It does not measure answers to free questions.");
    expect(h).toContain("Check again");
  });
});

describe("the route", () => {
  it("is named by the page and listed", () => {
    expect(readFileSync(new URL("../src/lib/recallCheck.ts", import.meta.url), "utf8")).toContain('"/api/v1/recall_check"');
    expect(readFileSync(new URL("../../src-tauri/allowed_routes.txt", import.meta.url), "utf8")).toContain("GET /api/v1/recall_check");
  });
});
