// cg49 — the mock engine's "What changed" (fictional): one import of two documents.
import type { ImportsResponse } from "../lib/whatChanged";

const v2 = { doc_id: "IT cost plan v2.pdf", document: "IT cost plan v2", date: "12 Mar 2026", locator: "p.4" };
const v1 = { doc_id: "IT cost plan v1.pdf", document: "IT cost plan v1", date: "3 Feb 2026", locator: "p.14" };
const adv = { doc_id: "Advisor review.docx", document: "Advisor review", date: "20 Mar 2026", locator: "para 41" };

export function imports(): ImportsResponse {
  return {
    head_event_id: 120,
    conflicts_checked: true,
    imports: [{
      import_id: "imp:101", at: new Date(Date.now() - 3 * 3600_000).toISOString(), first_event_id: 101, last_event_id: 104,
      documents: [{ doc_id: v2.doc_id, name: v2.document, date: v2.date, version: 1 }, { doc_id: adv.doc_id, name: adv.document, date: adv.date, version: 1 }],
      counts: { documents: 2, changed: 1, conflicts: 1, explained: 1, new_figures: 3, new_things: 2, agree: 4 },
      more: 0, conflicts_checked: true,
      lines: [
        { kind: "conflict", score: 3.6, text: "Northwind Foods’ one-time separation cost: $11.2M (Advisor review, 20 Mar 2026, para 41) conflicts with $7.7M (IT cost plan v2, 12 Mar 2026, p.4).", citations: [adv, v2] },
        { kind: "changed", score: 2.2, text: "Northwind Foods’ IT run-rate cost is now $6.9M (IT cost plan v2, 12 Mar 2026, p.4), up from $6.4M (IT cost plan v1, 3 Feb 2026, p.14).", citations: [v2, v1], old: 6.4e6, new: 6.9e6 },
        { kind: "explained", score: 1.8, class: "different_basis", text: "Northwind Foods’ IT run-rate cost: Independent analysis (advisor) says $6.90M (Advisor review, 20 Mar 2026, para 41), IT cost plan v2 says $6.42M (IT cost plan v2, 12 Mar 2026, p.4) — the basis differs.", citations: [adv, v2] },
        { kind: "new_figure", score: 1.1, text: "New figure: Northwind Foods’ TSA monthly fee is $0.3M (IT cost plan v2, 12 Mar 2026, p.4) (and 2 more periods).", citations: [v2] },
        { kind: "new_things", score: 0.5, text: "New in the project: Data platform migration, Service desk vendor." },
        { kind: "updated_document", score: 0.4, text: "IT cost plan v2 (12 Mar 2026) is a newer version of IT cost plan v1 (3 Feb 2026).", doc_id: v2.doc_id, replaces: v1.doc_id },
        { kind: "new_document", score: 0.4, text: "New document: Advisor review (20 Mar 2026).", doc_id: adv.doc_id },
        { kind: "agree", score: 0.3, text: "4 figures agree with what the project already held." },
      ],
    }],
  };
}

/** cg70: everything after `since` as one digest (fictional): the same import, plus a stale output. */
export function since(since: number, empty: boolean): Record<string, unknown> {
  if (empty || since >= 120) return { head_event_id: 120, since_event_id: since, lines: [], documents: [], counts: {}, more: 0, nothing_new: true, stale_outputs: [] };
  const cs = imports().imports[0];
  return { ...cs, head_event_id: 120, since_event_id: since, stale_outputs: [{ file: "board-update-20261021-093012.pptx", template: "board-update", built_at: null, changed: 1, removed: 0 }] };
}
