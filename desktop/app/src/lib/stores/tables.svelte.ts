// Tables that stay tables (CanonGraph 2.1 B1): spreadsheets, CSVs and PDF tables become SQL tables
// with a citation for every cell. The catalog per document, and the table viewer's state.

import { tables as api, sqlIdent } from "../api";
import { bus, EVENTS } from "../bus";
import { refreshOn, windowFor } from "../quiet";
import { ui } from "./ui.svelte";
import { errorMessage, parseCallError } from "../errors";
import type { CellCitation, SheetInfo, TableInfo, TableQueryResult } from "../types";

class TablesStore {
  list = $state<TableInfo[]>([]);
  status = $state<"idle" | "loading" | "loaded" | "error" | "unsupported">("idle");

  // viewer
  open = $state<TableInfo | null>(null);
  result = $state<TableQueryResult | null>(null);
  viewStatus = $state<"idle" | "loading" | "loaded" | "error">("idle");
  viewError = $state<string | null>(null);
  sort = $state<{ col: number; dir: 1 | -1 } | null>(null);
  /** [row index in result, column index in result] */
  cell = $state<[number, number] | null>(null);
  /** rows to emphasise (from an Ask table_result's citations) — table row numbers, 1-based */
  focusRows = $state<Set<number>>(new Set());

  /** CG 3.0: a workbook's sheets, per document (loaded when its detail opens) */
  sheetsByDoc = $state<Record<string, SheetInfo[]>>({});

  async loadSheets(docId: string) {
    try {
      const r = await api.sheets(docId);
      this.sheetsByDoc = { ...this.sheetsByDoc, [docId]: r.sheets ?? [] };
    } catch {
      // an engine without the route (or a non-workbook): the flat table list still shows
      this.sheetsByDoc = { ...this.sheetsByDoc, [docId]: [] };
    }
  }

  /** s2: bumped by every list read and every project switch; an older reply is dropped */
  listSeq = 0;
  /** s2: bumped by every open and every project switch; an older table's rows never land under a newer title */
  showSeq = 0;

  async load() {
    const my = ++this.listSeq;
    if (this.status === "idle") this.status = "loading";
    try {
      const r = await api.list();
      if (my !== this.listSeq) return;
      this.list = r.tables ?? [];
      this.status = "loaded";
    } catch (e) {
      if (my !== this.listSeq) return;
      if (parseCallError(e).status === 404) {
        this.status = "unsupported";
        this.list = [];
      } else {
        // s2: one failed read must not blank the catalogue: keep the last list
        this.status = this.list.length ? "loaded" : "error";
      }
    }
  }

  // s8: one pass per list, not one filter per row per render; the same array comes back until the list is replaced
  private byDocFor: TableInfo[] | null = null;
  private byDocLen = -1;
  private byDocMap = new Map<string, TableInfo[]>();
  private static NONE: TableInfo[] = Object.freeze([]) as unknown as TableInfo[];

  forDoc(docId: string | null | undefined): TableInfo[] {
    if (!docId) return [];
    const list = this.list;
    if (this.byDocFor !== list || this.byDocLen !== list.length) {
      const m = new Map<string, TableInfo[]>();
      for (const t of list) {
        const g = m.get(t.doc_id);
        if (g) g.push(t);
        else m.set(t.doc_id, [t]);
      }
      for (const g of m.values()) Object.freeze(g); // s8: shared answer, never to be sorted or changed by a caller
      this.byDocMap = m;
      this.byDocFor = list;
      this.byDocLen = list.length;
    }
    return this.byDocMap.get(docId) ?? TablesStore.NONE;
  }

  byName(sql: string): TableInfo | null {
    return this.list.find((t) => t.sql_name === sql) ?? null;
  }

  async show(sqlName: string, focusRows: number[] = []) {
    const my = ++this.showSeq;
    if (!this.list.length) await this.load();
    if (my !== this.showSeq) return;
    const t = this.byName(sqlName);
    this.open = t ?? { sql_name: sqlName, table_id: "", doc_id: "", source: "", title: sqlName, sheet: null, page: null, columns: [], row_count: 0, truncated: false };
    this.focusRows = new Set(focusRows);
    this.sort = null;
    this.cell = null;
    this.viewStatus = "loading";
    this.viewError = null;
    try {
      const result = await api.query(`SELECT * FROM ${sqlIdent(sqlName)} LIMIT 1000`);
      if (my !== this.showSeq) return;
      this.result = result;
      this.viewStatus = "loaded";
    } catch (e) {
      if (my !== this.showSeq) return;
      this.viewStatus = "error";
      this.viewError = errorMessage(e);
    }
  }

  close() {
    this.showSeq++;
    this.open = null;
    this.result = null;
    this.cell = null;
    this.viewStatus = "idle";
  }

  /** The citation for a cell of the open table (a computed column like `_row` has none). */
  citationAt(ri: number, ci: number): CellCitation | null {
    const r = this.result;
    if (!r) return null;
    const row = r.rows[ri];
    const col = r.columns[ci];
    return row?.citations?.find((c) => c.column === col) ?? null;
  }
}

/** PURE. A workbook's tables grouped under its sheets, in workbook order — every sheet listed, even
 * one with no table (so a hidden or unreadable tab is never silently missing). Tables of a document
 * with no sheet inventory (a PDF, a CSV) come back as one group with `sheet: null`. */
export function groupBySheet(sheets: SheetInfo[], tables: TableInfo[]): { sheet: SheetInfo | null; tables: TableInfo[] }[] {
  if (!sheets.length) return tables.length ? [{ sheet: null, tables }] : [];
  const out = sheets.map((sh) => ({ sheet: sh as SheetInfo | null, tables: tables.filter((t) => t.sheet === sh.name) }));
  const placed = new Set(out.flatMap((g) => g.tables.map((t) => t.sql_name)));
  const rest = tables.filter((t) => !placed.has(t.sql_name));
  if (rest.length) out.push({ sheet: null, tables: rest });
  return out;
}

/** PURE. The row kind a table result carries in its `_kind` column: "total" | "section" | null. */
export function rowKind(columns: string[], values: unknown[]): "total" | "section" | null {
  const i = columns.indexOf("_kind");
  const v = i >= 0 ? values[i] : null;
  return v === "total" || v === "section" ? v : null;
}

/** PURE. How a cell citation names its place: "COST SAVINGS!E6", else "row 4, arr". */
export function citationPlace(c: Pick<CellCitation, "cell" | "sheet" | "src_row" | "src_col" | "row" | "column">): string {
  if (c.cell) return c.cell;
  if (c.sheet && c.src_col && c.src_row) return `${c.sheet}!${c.src_col}${c.src_row}`;
  return `row ${c.row}, ${c.column}`;
}

/** PURE. Sort rows by a column: numbers numerically, everything else by locale; nulls last. */
export function sortRows<T extends { values: unknown[] }>(rows: T[], col: number, dir: 1 | -1): T[] {
  const idx = rows.map((r, i) => [r, i] as const);
  idx.sort(([a, ia], [b, ib]) => {
    const x = a.values[col];
    const y = b.values[col];
    if (x == null && y == null) return ia - ib;
    if (x == null) return 1;
    if (y == null) return -1;
    const nx = typeof x === "number" ? x : Number(x);
    const ny = typeof y === "number" ? y : Number(y);
    const c = !isNaN(nx) && !isNaN(ny) && String(x).trim() !== "" && String(y).trim() !== "" ? nx - ny : String(x).localeCompare(String(y), undefined, { numeric: true });
    return c ? c * dir : ia - ib;
  });
  return idx.map(([r]) => r);
}

/** PURE. A cell for display: integers get separators, long floats are trimmed, null is a dash. */
export function cellText(v: unknown): string {
  if (v == null || v === "") return "—";
  if (typeof v === "number") return Number.isInteger(v) ? v.toLocaleString("en-US") : v.toLocaleString("en-US", { maximumFractionDigits: 4 });
  return String(v);
}

export const tablesStore = new TablesStore();
// cg115: the table list is read on Ask, Library and the dossier; elsewhere it waits (the next visit reloads it)
bus.on(EVENTS.DOCUMENTS_CHANGED, (d) =>
  refreshOn("tables", () => tablesStore.load(), windowFor(["library", "ask"].includes(ui.route.screen)), d),
);
bus.on(EVENTS.MEMORY_SWITCHED, () => {
  tablesStore.close();
  tablesStore.listSeq++;
  tablesStore.list = [];
  tablesStore.sheetsByDoc = {};
  tablesStore.status = "idle";
  return tablesStore.load();
});

/** s8: rows the table viewer draws at first (a 1,000-row sheet is not drawn all at once). */
export const TABLE_PAGE = 200;

/** PURE. How many leading rows to draw: the page limit, stretched to include every row that must be
 * visible (an emphasised row from an answer, the selected cell's row), never more than `total`. */
export function rowsToDraw(total: number, limit: number, mustShow: number[]): number {
  const need = mustShow.length ? Math.max(...mustShow) + 1 : 0;
  return Math.min(total, Math.max(limit, need));
}

/** PURE (s8). The positions (in the DRAWN order, sorted or not) of the rows that must always be drawn: a row named
 * by an answer (its sheet row number is in `focusRows`, read from the `_row` column at `rowCol`, else its source
 * index + 1) and the selected cell's row (`cell[0]` is the row's source index). */
export function mustShowIndexes(
  rows: { ri: number; values: unknown[] }[],
  rowCol: number,
  focusRows: ReadonlySet<number>,
  cell: readonly [number, number] | null,
): number[] {
  const must: number[] = [];
  rows.forEach((row, idx) => {
    if (focusRows.size && focusRows.has(Number(row.values[rowCol] ?? row.ri + 1))) must.push(idx);
    if (cell && cell[0] === row.ri) must.push(idx);
  });
  return must;
}
