// cg291 — "It is a call: import it anyway": only the person's click on the tray row sends it; the list says
// "Imported at your word". Invented names.
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";

const sent: { path: string; body: unknown }[] = [];
vi.mock("../src/lib/api", async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
  call: (path: string, body?: unknown) => {
    sent.push({ path, body });
    return Promise.resolve({ doc_id: "forum-agenda.vtt", at_your_word: true });
  },
}));

import { callsApi } from "../src/lib/calls";
import { sourceLabel } from "../src/lib/calllist";
import { CALL_REFUSED_LINE, IMPORT_ANYWAY_LABEL, callRefused, fromEngineItem, importer, type ImportItem } from "../src/lib/stores/importer.svelte";

const tray = readFileSync("src/components/ImportTray.svelte", "utf8");

const row = (patch: Partial<ImportItem> = {}): ImportItem => ({
  id: "i1", path: "/Users/x/forum-agenda.vtt", name: "forum-agenda.vtt", status: "done",
  result: { extracted: true, doc_id: "forum-agenda.vtt", call_refused: true }, error: null, startedAt: 0, finishedAt: 1, memory: null, ...patch,
});

beforeEach(() => { sent.length = 0; importer.anyway = {}; });

describe("a file refused as an agenda", () => {
  it("is seen on a failed engine row and on a document row", () => {
    const failed = fromEngineItem({ id: 1, path: "/a.vtt", name: "a.vtt", state: "failed", doc_id: null, reason: "x", reason_code: "call_refused", call_refused: true });
    expect(callRefused(failed)).toBe(true);
    const doc = fromEngineItem({ id: 2, path: "/a.json", name: "a.json", state: "searchable", doc_id: "a.json", reason: null, call_refused: true });
    expect(callRefused(doc)).toBe(true);
    const plain = fromEngineItem({ id: 3, path: "/b.json", name: "b.json", state: "searchable", doc_id: "b.json", reason: null });
    expect(callRefused(plain)).toBe(false);
  });

  it("the api sends the path, the id and the project only when there are some", async () => {
    await callsApi.importAnyway("/a.vtt");
    await callsApi.importAnyway("/a.json", "a.json", "tidewater");
    expect(sent).toEqual([
      { path: "/api/v1/calls/import-anyway", body: { path: "/a.vtt" } },
      { path: "/api/v1/calls/import-anyway", body: { path: "/a.json", id: "a.json", project: "tidewater" } },
    ]);
  });

  it("the store sends only for a refused row, once, and remembers it is done", async () => {
    await importer.importAnyway(row({ result: { extracted: true, doc_id: "x" } }));
    expect(sent).toHaveLength(0);
    await importer.importAnyway(row());
    expect(sent).toHaveLength(1);
    expect(importer.anyway["i1"]).toBe("done");
  });

  it("the tray offers exactly one button for it, and nothing sends on its own", () => {
    expect(IMPORT_ANYWAY_LABEL).toBe("It is a call: import it anyway");
    expect(CALL_REFUSED_LINE).toMatch(/agenda or a schedule/);
    expect(tray.match(/importer\.importAnyway\(/g)).toHaveLength(1);
    expect(tray).toContain('data-testid="import-anyway"');
  });

  it("the list says it was imported at the person's word", () => {
    expect(sourceLabel("word")).toBe("Imported at your word");
    expect(sourceLabel("file")).toBe("From a file");
  });
});
