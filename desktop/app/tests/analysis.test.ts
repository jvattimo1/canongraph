// G1: "our analysis" — the pure helper, the class label, the store's mark/unmark, and the mock
// engine's round trip. DELIBERATE BREAK (applied, saw fail, restored): `isOurAnalysis` returning
// `!!d?.doc_type` made the "other types are not our analysis" case fail.
import { describe, expect, it } from "vitest";
import { classLabel } from "../src/lib/conflicts";
import { isOurAnalysis, OUR_ANALYSIS } from "../src/lib/analysis";
import type { DocumentRow } from "../src/lib/types";

describe("our analysis", () => {
  it("is read from the document's type, and only that one", () => {
    expect(isOurAnalysis({ doc_type: { type: OUR_ANALYSIS } })).toBe(true);
    expect(isOurAnalysis({ doc_type: { type: "board_pack" } })).toBe(false);
    expect(isOurAnalysis({ doc_type: null })).toBe(false);
    expect(isOurAnalysis(undefined)).toBe(false);
  });

  it("labels the deliberate comparison, not a contradiction", () => {
    expect(classLabel("different_view")).toBe("Independent view vs management");
  });

  it("the mock engine marks and unmarks a document", async () => {
    (globalThis as unknown as { window?: unknown }).window ??= globalThis;
    const { mockTransport } = await import("../src/mocks/transport");
    const t = mockTransport();
    const call = <T>(path: string, body?: unknown) => t.invoke<T>("cg_call", body === undefined ? { path } : { path, body });
    const res = await call<{ documents: DocumentRow[] }>("/api/v1/documents?limit=200");
    expect(res.documents.every((d) => !isOurAnalysis(d))).toBe(true);
    const id = res.documents[0].doc_id;
    const url = `/api/v1/documents/${encodeURIComponent(id)}/type`;
    const on = await call<{ doc_type: DocumentRow["doc_type"] }>(url, { type: OUR_ANALYSIS });
    expect(isOurAnalysis({ doc_type: on.doc_type })).toBe(true);
    const again = await call<{ documents: DocumentRow[] }>("/api/v1/documents?limit=200");
    expect(isOurAnalysis(again.documents.find((d) => d.doc_id === id))).toBe(true);
    const off = await call<{ doc_type: DocumentRow["doc_type"] }>(url, { revert: true });
    expect(isOurAnalysis({ doc_type: off.doc_type })).toBe(false);
    await expect(call(url, { type: "nonsense" })).rejects.toBeTruthy();
  }, 15000);
});
