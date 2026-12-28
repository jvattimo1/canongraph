// s2: the "Source cells" of a table answer. The engine's search route sends compact citations
// (cell, column, raw ... but no `row`); the answer route sends the full form (with `row`). A citation
// without a row is shown by its cell reference and highlights no row.
import type { CellCitation } from "./types";

export interface CiteGroup {
  /** one button per group */
  key: string;
  /** the table row, when the citation carries one */
  row: number | null;
  /** what the button says: "row 4", else "cell B7", else the column */
  label: string;
  cites: CellCitation[];
}

const hasRow = (c: CellCitation): c is CellCitation & { row: number } => typeof c.row === "number" && Number.isFinite(c.row);

export function citeGroups(cites: CellCitation[]): CiteGroup[] {
  const out = new Map<string, CiteGroup>();
  for (const c of cites) {
    const row = hasRow(c) ? c.row : null;
    const key = row !== null ? `row:${row}` : `cell:${c.cell ?? c.column ?? ""}`;
    const label = row !== null ? `row ${row}` : c.cell ? `cell ${c.cell}` : c.column ? String(c.column) : "source";
    const g = out.get(key);
    if (g) g.cites.push(c);
    else out.set(key, { key, row, label, cites: [c] });
  }
  return [...out.values()];
}

/** The table rows to emphasise: only the citations that name one (never `undefined`). */
export function focusRowsOf(cites: CellCitation[]): number[] {
  return [...new Set(cites.flatMap((c) => (hasRow(c) ? [c.row] : [])))];
}
