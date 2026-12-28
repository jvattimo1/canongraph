// cg331 — a document the call re-check moved can be put back as a call from Documents, after the notice was dismissed.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
const lib = readFileSync(new URL("../src/screens/Library.svelte", import.meta.url), "utf8");
const store = readFileSync(new URL("../src/lib/stores/calls.svelte.ts", import.meta.url), "utf8");
const api = readFileSync(new URL("../src/lib/calls.ts", import.meta.url), "utf8");
describe("This is a call", () => {
  it("asks the engine for the dismissed ones too and offers the existing undo", () => {
    expect(api).toContain("/api/v1/calls/recheck?all=1");
    expect(store).toContain("callsApi.recheckAll()");
    expect(store).toMatch(/thisIsACall[\s\S]*undoRecheck\(row\)/);
  });
  it("is shown only when can_undo is true", () => {
    expect(store).toMatch(/filter\(\(m\) => m\.can_undo\)/);
    expect(store).toMatch(/m\.doc_id === docId && m\.can_undo/);
  });
  it("is on the row and on the open document", () => {
    expect(lib).toContain('data-testid="this-is-a-call-row"');
    expect(lib).toContain('data-testid="this-is-a-call"');
    expect(lib).toContain("callsStore.movedFor(");
  });
});
