// CG 2.6 document dates: the pure helpers the Library / dossier / Ask share, the correction's
// request shape, and the mock engine's contract (every document row carries as_of + older, and a
// correction round-trips).
//
// DELIBERATE BREAK (applied, saw fail, restored): `compareByDate` returning `ka - kb` (oldest
// first) — "sorts newest first, undated last" failed with the Feb 2021 report at the top.
import { beforeEach, describe, expect, it } from "vitest";
import { setTransport, type Transport } from "../src/lib/transport";
import {
  asOfLabel,
  asOfPhrase,
  basisText,
  compareByDate,
  dateApi,
  dateCounts,
  dateDetail,
  dateLine,
  matchesDateFilter,
  olderCitations,
  olderNote,
} from "../src/lib/docdates";
import { isNewerSource } from "../src/lib/conflicts";
import type { DocDate, DocumentRow, Passage } from "../src/lib/types";

const ord = (y: number, m: number) => y * 12 + m - 1;
const dd = (display: string, y: number, m: number, extra: Partial<DocDate> = {}): DocDate => ({
  label: `${y}-${String(m).padStart(2, "0")}`, display, precision: "month", basis: "filename", from_month: ord(y, m), to_month: ord(y, m), ...extra,
});
const row = (doc_id: string, as_of: DocDate | null, older = false): DocumentRow => ({
  doc_id, as_of, older: older ? { months_behind: 60, sentence: "Dated Feb 2021 — 5 years older than …", newest: { doc_id: "n", display: "Jul 2026" } } : null,
});

describe("document date helpers", () => {
  it("labels, phrases and explains a date — and says Undated rather than guessing", () => {
    const d = dd("Feb 2021", 2021, 2, { note: "the file's own stamp says 22 Jun 2026 — ignored" });
    expect(asOfLabel(d)).toBe("Feb 2021");
    expect(asOfLabel(null)).toBe("Undated");
    expect(asOfPhrase(d)).toBe("as of Feb 2021");
    expect(asOfPhrase(null)).toBe("");
    expect(basisText(d)).toBe("the file name");
    expect(basisText({ ...d, basis_text: "the cover" })).toBe("the cover");
    expect(dateLine(d)).toBe("Feb 2021 · month · from the file name");
    expect(dateLine(null)).toMatch(/^Undated/);
    expect(dateDetail(d)).toContain("ignored");
    expect(dateDetail({ ...d, basis: "user", automatic: { label: "2025", display: "2025", precision: "year" } })).toContain("Automatic date was 2025");
  });

  it("filters All / Older / Undated", () => {
    const rows = [row("a", dd("Feb 2021", 2021, 2), true), row("b", null), row("c", dd("Jul 2026", 2026, 7))];
    expect(rows.filter((r) => matchesDateFilter(r, "all")).map((r) => r.doc_id)).toEqual(["a", "b", "c"]);
    expect(rows.filter((r) => matchesDateFilter(r, "older")).map((r) => r.doc_id)).toEqual(["a"]);
    expect(rows.filter((r) => matchesDateFilter(r, "undated")).map((r) => r.doc_id)).toEqual(["b"]);
    expect(dateCounts(rows)).toEqual({ dated: 2, undated: 1, older: 1 });
  });

  it("sorts newest first, undated last, and a year sorts after a month inside it", () => {
    const year = { ...dd("2025", 2025, 1), precision: "year" as const, to_month: ord(2025, 12) };
    const rows = [row("old", dd("Feb 2021", 2021, 2)), row("none", null), row("new", dd("Jul 2026", 2026, 7)), row("y", year), row("mar", dd("Mar 2025", 2025, 3))];
    expect([...rows].sort(compareByDate).map((r) => r.doc_id)).toEqual(["new", "y", "mar", "old", "none"]);
  });

  it("finds the cited older sources and writes one line about them", () => {
    const ps = [
      { text: "", score: 1, mentions: [], as_of: { label: "2026-07", display: "Jul 2026", precision: "month" } },
      { text: "", score: 1, mentions: [], as_of: { label: "2021-02", display: "Feb 2021", precision: "month" }, older: "Dated Feb 2021 — …" },
    ] as Passage[];
    expect(olderCitations(ps, [1, 2, 2])).toEqual([2]);
    expect(olderCitations(ps, [1], [2])).toEqual([2]);          // the engine's list wins
    expect(olderNote(ps, [2])).toBe("[2] (Feb 2021) is from an older document — may be out of date.");
    expect(olderNote(ps, [])).toBe("");
  });

  it("recognises a conflict the engine settled by document dates", () => {
    expect(isNewerSource({ verdict: "change_over_time", basis: "newer_source", current: 1 })).toBe(true);
    expect(isNewerSource({ verdict: "change_over_time" })).toBe(false);
    expect(isNewerSource({ verdict: "conflict", basis: "newer_source", current: 0 })).toBe(false);
  });
});

describe("the correction's request shape", () => {
  const calls: Record<string, unknown>[] = [];
  beforeEach(() => {
    calls.length = 0;
    setTransport({ kind: "mock", async invoke<T>(_c: string, a?: Record<string, unknown>) { calls.push(a ?? {}); return {} as T; }, listen() {}, onDragDrop() {} } as Transport);
  });
  it("posts the typed date, or revert, to the document's date route", async () => {
    await dateApi.set("Harbor review.pdf", "Feb 2021");
    await dateApi.revert("a/b.md");
    expect(calls).toEqual([
      { path: "/api/v1/documents/Harbor%20review.pdf/date", body: { date: "Feb 2021" } },
      { path: "/api/v1/documents/a%2Fb.md/date", body: { revert: true } },
    ]);
  });
});

describe("the mock engine serves the date contract", () => {
  it("dates every document, badges the older ones, and a correction round-trips", async () => {
    // the mock installs a dev hook on `window`; node has none
    (globalThis as unknown as { window?: unknown }).window ??= globalThis;
    const { mockTransport } = await import("../src/mocks/transport");
    const t = mockTransport();
    const call = <T>(path: string, body?: unknown) => t.invoke<T>("cg_call", body === undefined ? { path } : { path, body });
    const res = await call<{ documents: DocumentRow[]; dates: { dated: number; undated: number; older: number } }>("/api/v1/documents?limit=200");
    expect(res.documents.every((d) => d.as_of !== undefined && d.older !== undefined)).toBe(true);
    expect(res.dates.older).toBeGreaterThanOrEqual(2);
    expect(res.dates.undated).toBeGreaterThanOrEqual(1);
    const bases = new Set(res.documents.map((d) => d.as_of?.basis).filter(Boolean));
    for (const b of ["filename", "title", "metadata_created", "user"]) expect(bases.has(b)).toBe(true);
    expect(res.documents.some((d) => d.as_of?.fiscal)).toBe(true);

    const id = res.documents.find((d) => d.as_of?.basis !== "user" && d.as_of)!.doc_id;
    const set = await call<{ as_of: DocDate }>(`/api/v1/documents/${encodeURIComponent(id)}/date`, { date: "2019-05-04" });
    expect(set.as_of.basis).toBe("user");
    expect(set.as_of.display).toBe("4 May 2019");
    expect(set.as_of.automatic).toBeTruthy();
    const back = await call<{ as_of: DocDate }>(`/api/v1/documents/${encodeURIComponent(id)}/date`, { revert: true });
    expect(back.as_of.basis).not.toBe("user");
    await expect(call(`/api/v1/documents/${encodeURIComponent(id)}/date`, { date: "sometime" })).rejects.toBeTruthy();
  }, 15000);
});
