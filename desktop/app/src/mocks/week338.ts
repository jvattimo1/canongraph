// cg338 — mock data for the "This week" tab. Invented names only.
import type { WeekView } from "../lib/week";

export function weekView(kind: string): WeekView {
  const base = { from: "2026-03-13T12:00:00Z", to: "2026-03-20T12:00:00Z", days: 7 };
  if (kind === "empty") return { ...base, sections: [], skipped: [], empty: true, text: "This week: 2026-03-13 to 2026-03-20\n\nNothing new in the last 7 days." };
  const sections = [
    { key: "documents", title: "Documents added", more: 3, lines: [
      { text: "New document: Larch greenhouse lease (12 Mar 2026).", doc_id: "larch-lease.pdf" },
      { text: "New version of Alder stock list.", doc_id: "alder-stock.xlsx" },
    ] },
    { key: "calls", title: "Calls", more: 0, lines: [{ text: "Call: Birch supplier review (2026-03-18), 3 action items.", doc_id: "calls/birch-review" }] },
    { key: "opened", title: "Actions and questions opened", more: 0, lines: [
      { text: "Action: Send the marked-up lease to Linden Mill (Hazel Birchfield), from Birch supplier review.", doc_id: "calls/birch-review", locator: "00:05" },
      { text: "Question: Is the cap acceptable to the insurer? (from Birch supplier review).", doc_id: "calls/birch-review", locator: "02:00" },
    ] },
    { key: "closed", title: "Closed or answered", more: 0, lines: [
      { text: "Request answered: 1.1 Provide the greenhouse lease (Larch greenhouse lease).", doc_id: "larch-lease.pdf" },
      { text: "2 requests are still outstanding.", note: true },
    ] },
    { key: "figures", title: "Figures that changed", more: 0, lines: [{ text: "Alder's revenue is now 2.4 million, down from 2.6 million.", doc_id: "alder-stock.xlsx", locator: "Sheet1!B4" }] },
    { key: "disagreements", title: "Disagreements to check", more: 0, lines: [{ text: "Sorrel headcount: 40 conflicts with 44.", doc_id: "larch-lease.pdf" }] },
    { key: "ai_apps", title: "Added by AI apps", more: 0, lines: [{ text: "Claude: added a tab for the nursery.", }] },
  ];
  const skipped = kind === "skipped" ? ["figures"] : [];
  const text = ["This week: 2026-03-13 to 2026-03-20", ...sections.flatMap((s) => ["", s.title, ...s.lines.filter((l) => !(l as { note?: boolean }).note).map((l) => `- ${l.text}`), ...(s.more ? [`- and ${s.more} more`] : []), ...s.lines.filter((l) => (l as { note?: boolean }).note).map((l) => l.text)]), ...(skipped.length ? ["", `Could not be read this time: ${skipped.join(", ")}.`] : [])].join("\n");
  return { ...base, sections, skipped, empty: false, text };
}
