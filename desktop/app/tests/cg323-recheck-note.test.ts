// cg323 - the one quiet line when the engine's re-check moved a document back out of the calls:
// it says what moved, offers Undo (one document) and is said once. Names are invented.
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";

const sent: { path: string; body: unknown }[] = [];
let notice = { moved: [{ doc_id: "alder-agenda.docx", name: "alder-agenda.docx", project: "tidewater", can_undo: true }] as { doc_id: string; name: string; project: string | null; can_undo?: boolean }[], line: "1 document was listed as a call by mistake and is now a document again: alder-agenda.docx." as string | null };
vi.mock("../src/lib/api", () => ({
  call: (path: string, body?: unknown) => {
    sent.push({ path, body });
    if (path === "/api/v1/calls/recheck") return Promise.resolve(notice);
    if (path === "/api/v1/calls/recheck/dismiss") { notice = { moved: [], line: null }; return Promise.resolve(notice); }
    if (path === "/api/v1/calls/recheck/undo") { notice = { moved: [], line: null }; return Promise.resolve({ doc_id: "alder-agenda.docx", restored: true }); }
    return Promise.resolve({ calls: [], total: 0 });
  },
}));

import { CallsStore } from "../src/lib/stores/calls.svelte";

const src = readFileSync("src/screens/Calls.svelte", "utf8");

describe("the re-check's quiet line", () => {
  beforeEach(() => {
    sent.length = 0;
    notice = { moved: [{ doc_id: "alder-agenda.docx", name: "alder-agenda.docx", project: "tidewater", can_undo: true }], line: "1 document was listed as a call by mistake and is now a document again: alder-agenda.docx." };
  });

  it("is read from the engine and holds the sentence as the engine wrote it", async () => {
    const s = new CallsStore();
    await s.loadRecheck();
    expect(s.recheck.line).toBe("1 document was listed as a call by mistake and is now a document again: alder-agenda.docx.");
  });

  it("Undo sends the document and its project, then the line is gone", async () => {
    const s = new CallsStore();
    await s.loadRecheck();
    expect(await s.undoRecheck()).toBe(true);
    expect(sent.find((x) => x.path === "/api/v1/calls/recheck/undo")?.body).toEqual({ id: "alder-agenda.docx", project: "tidewater" });
    expect(s.recheck.line).toBeNull();
  });

  it("OK says it was seen, once", async () => {
    const s = new CallsStore();
    await s.loadRecheck();
    await s.recheckSeen();
    expect(s.recheck.moved).toEqual([]);
    await s.loadRecheck();
    expect(s.recheck.line).toBeNull();
  });

  it("is a quiet note on the page, not a dialog, and Undo is offered for one document only", () => {
    const block = src.match(/\{#if C\.recheck\.line\}[\s\S]*?<\/div>\n    \{\/if\}/)?.[0] ?? "";
    expect(block).toMatch(/<QuietNote/);                                     // cg331: the quiet note carries role="status"
    expect(readFileSync(new URL("../src/components/QuietNote.svelte", import.meta.url), "utf8")).toMatch(/role="status"/);
    expect(block).not.toMatch(/role="dialog"|confirm\(|alert\(/);
    expect(block).toMatch(/C\.recheck\.moved\.length === 1/);
    expect(block).toMatch(/C\.undoRecheck\(\)/);
    expect(block).toMatch(/C\.recheckSeen\(\)/);
  });
});
