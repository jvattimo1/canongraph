// cg327 - when the re-check moved several documents, the person can still undo each one. Names are invented.
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";

type Row = { doc_id: string; name: string; project: string | null; can_undo?: boolean };
const sent: { path: string; body: unknown }[] = [];
let rows: Row[] = [];
const lineOf = (r: Row[]) => (r.length ? `${r.length} documents were listed as calls by mistake` : null);
vi.mock("../src/lib/api", () => ({
  call: (path: string, body?: unknown) => {
    sent.push({ path, body });
    if (path === "/api/v1/calls/recheck") return Promise.resolve({ moved: rows, line: lineOf(rows) });
    if (path === "/api/v1/calls/recheck/undo") {
      const id = (body as { id: string }).id;
      rows = rows.filter((r) => r.doc_id !== id);
      return Promise.resolve({ doc_id: id, restored: true });
    }
    return Promise.resolve({ calls: [], total: 0 });
  },
}));

import { CallsStore } from "../src/lib/stores/calls.svelte";

const src = readFileSync("src/screens/Calls.svelte", "utf8");

describe("several moved documents", () => {
  beforeEach(() => {
    sent.length = 0;
    rows = [
      { doc_id: "alder-agenda.docx", name: "alder-agenda.docx", project: "tidewater", can_undo: true },
      { doc_id: "birch-plan.json", name: "birch-plan.json", project: "copperline", can_undo: true },
      { doc_id: "cedar-notes.txt", name: "cedar-notes.txt", project: "tidewater", can_undo: false },
    ];
  });

  it("each can be undone on its own, in its own project, and the others stay listed", async () => {
    const s = new CallsStore();
    await s.loadRecheck();
    expect(await s.undoRecheck(s.recheck.moved[1])).toBe(true);
    expect(sent.find((x) => x.path === "/api/v1/calls/recheck/undo")?.body).toEqual({ id: "birch-plan.json", project: "copperline" });
    expect(s.recheck.moved.map((r) => r.doc_id)).toEqual(["alder-agenda.docx", "cedar-notes.txt"]);
  });

  it("the page lists every moved document with its own Undo when the undo can work", () => {
    const block = src.match(/\{#if C\.recheck\.line\}[\s\S]*?<\/div>\n    \{\/if\}/)?.[0] ?? "";
    expect(block).toMatch(/\{#each C\.recheck\.moved as m/);
    expect(block).toMatch(/\{#if m\.can_undo\}/);
    expect(block).toMatch(/C\.undoRecheck\(m\)/);
    expect(block).toMatch(/<QuietNote/);                                     // cg331: the quiet note carries role="status"
    expect(readFileSync(new URL("../src/components/QuietNote.svelte", import.meta.url), "utf8")).toMatch(/role="status"/);
    expect(block).not.toMatch(/role="dialog"|confirm\(|alert\(/);
  });
});
