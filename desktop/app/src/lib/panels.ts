// cg137 — custom panels in the app (the engine side is canongraph/panels.py).
//
// A panel is DATA: a saved script (the engine's "recipe") plus one of six displays. The engine runs
// it and sends rows; this file holds the typed API and the PURE helpers the renderers use (words for
// a state, cell formats, chart geometry, timeline order, how a source reads). Nothing here touches
// the DOM, and every string that came from a document or an AI app is shown as text by the caller.

import { call } from "./api";
import { baseName } from "./format";

const enc = encodeURIComponent;

export type PanelState = "fresh" | "stale" | "maybe" | "unrun" | "edited" | "recipe_removed" | "withheld" | "unknown";
export type PanelFormat = "text" | "number" | "currency" | "percent" | "date";

export type PanelDisplay =
  | { type: "table"; options: { columns: { key: string; label: string; format?: PanelFormat; currency?: string }[] } }
  | { type: "list"; options: { title: string; detail?: string } }
  | { type: "number"; options: { value: string; label: string; format?: PanelFormat; currency?: string } }
  | { type: "chart"; options: { kind: "bar" | "line"; x: string; y: string[]; format?: PanelFormat; currency?: string } }
  | { type: "timeline"; options: { date: string; label: string } }
  | { type: "checklist"; options: { label: string; done: string } };

/** a withheld panel keeps only its display TYPE */
export interface WithheldDisplay {
  type: PanelDisplay["type"];
  options?: undefined;
}

export interface PanelSummary {
  name: string;
  title: string;
  description: string;
  version: number;
  state: PanelState;
  recipe: string | null;
  recipe_version?: number | null;
  params?: Record<string, unknown>;
  display: PanelDisplay | WithheldDisplay;
  saved_at: string | null;
  last_run_at?: string | null;
  withheld?: boolean;
}

export interface PanelDetail extends PanelSummary {
  versions?: { version: number; at: string | null; actor: string | null }[];
}

export type Cell = string | number | boolean | null;

export interface Cite {
  doc_id: string;
  locator?: string;
  page?: number | string;
}

export interface PanelRow {
  cells: Record<string, Cell>;
  cite: Cite | null;
}

export interface PanelRun {
  name: string;
  title: string;
  display: PanelDisplay | WithheldDisplay;
  rows: PanelRow[];
  citations: unknown[];
  state: PanelState;
  ran_at: string | null;
  truncated: boolean;
  uncited_rows: number;
  problems: string[];
  notes?: string[];
}

export interface PanelProposal {
  id: number;
  name: string;
  title: string;
  description: string;
  proposed_by: string | null;
  proposed_at: string | null;
  replaces_existing: boolean;
  withheld: boolean;
  display: PanelDisplay | WithheldDisplay;
  /** "a table with the columns …" (the engine's own plain words) */
  shows: string;
  /** `the saved script "name" (version n) with k = v` */
  runs: string;
  recipe: string | null;
}

export const panelsApi = {
  list: () => call<{ count: number; panels: PanelSummary[] }>("/api/v1/panels"),
  show: (name: string) => call<PanelDetail>(`/api/v1/panels/${enc(name)}`),
  run: (name: string) => call<PanelRun>(`/api/v1/panels/${enc(name)}/run`, {}),
  // the Rust shell asks the person in a native dialog before this goes anywhere (confirm.rs)
  remove: (name: string) => call<{ removed: string }>(`/api/v1/panels/${enc(name)}/remove`, {}),
  proposals: () => call<{ count: number; proposals: PanelProposal[] }>("/api/v1/panels/proposals"),
  preview: (id: number) => call<PanelRun>(`/api/v1/panels/proposals/${id}/preview`, {}),
  // `title` is only what the native dialog names; the engine ignores it
  approve: (id: number, title: string) => call<{ approved: string; version: number }>(`/api/v1/panels/proposals/${id}/approve`, { title }),
  decline: (id: number) => call<{ declined: string }>(`/api/v1/panels/proposals/${id}/decline`, {}),
  // cg144 "Send to": the engine runs the panel fresh and writes the file into the project's outputs
  // folder; `file` is then opened or shown in Finder through the existing outputs/open route
  exportTo: (name: string, format: ExportFormat) => call<PanelExport>(`/api/v1/panels/${enc(name)}/export`, { format }),
};

export type ExportFormat = "xlsx" | "csv";

export interface PanelExport {
  file: string;
  format: ExportFormat;
  rows: number;
  truncated: boolean;
  state: PanelState;
}

export const EXPORT_FORMATS: { id: ExportFormat; label: string; hint: string }[] = [
  { id: "xlsx", label: "Excel", hint: "A workbook with a Source column and an About sheet" },
  { id: "csv", label: "CSV", hint: "A plain table that opens in any spreadsheet" },
];

/** Whether the open panel can be sent to a file, and when not, why in plain words. `refresh` means
 * the reason is that it is out of date, so the menu offers Refresh. PURE. */
export function sendToState(
  run: Pick<PanelRun, "problems" | "rows" | "state"> | null | undefined,
  loading: boolean,
  busy = false,
): { enabled: boolean; reason: string; refresh: boolean } {
  if (!run) return { enabled: false, reason: loading ? "The panel is still loading." : "Open a panel first.", refresh: false };
  if (run.state === "withheld") return { enabled: false, reason: "This panel was withheld, so there is nothing to send.", refresh: false };
  const problem = problemText(run);
  if (problem) return { enabled: false, reason: "This panel cannot be drawn, so there is nothing to send.", refresh: false };
  if (run.state === "stale" || run.state === "maybe" || run.state === "edited")
    return { enabled: false, reason: "This panel is out of date. Refresh it first, so the file holds current figures.", refresh: true };
  if (run.rows.length === 0) return { enabled: false, reason: "The panel has no rows yet.", refresh: false };
  if (loading) return { enabled: false, reason: "The panel is refreshing.", refresh: false };
  if (busy) return { enabled: false, reason: "A file is being written.", refresh: false };
  return { enabled: true, reason: "", refresh: false };
}

/** "Saved harbor-renewals-20261117-101500.xlsx" plus the row count and a note when rows were cut. */
export function savedLine(x: Pick<PanelExport, "file" | "rows" | "truncated">): string {
  return `Saved ${x.file} — ${x.rows} ${x.rows === 1 ? "row" : "rows"}${x.truncated ? ", the first rows the panel can show" : ""}.`;
}

// ── words ────────────────────────────────────────────────────────────────────────────────────

/** A state in the person's words. `maybe` is a panel whose script may have read a document that
 * changed; `edited` is a script that was saved again after the panel was last run. */
export function stateText(state: PanelState | string, withheld = false): string {
  if (withheld) return "Withheld";
  switch (state) {
    case "fresh":
      return "Up to date";
    case "stale":
      return "Out of date — a document changed";
    case "maybe":
      return "Might be out of date — a document changed";
    case "unrun":
      return "Not run yet";
    case "edited":
      return "Out of date — its saved script changed";
    case "recipe_removed":
      return "Its saved script was removed";
    case "withheld":
      return "Withheld";
    default:
      return "Not checked";
  }
}

/** ok = fine, warn = worth a look, off = nothing to show */
export function stateTone(state: PanelState | string): "ok" | "warn" | "off" {
  if (state === "fresh") return "ok";
  if (state === "stale" || state === "maybe" || state === "edited") return "warn";
  return "off";
}

/** "a table", "a bar chart" … the kind of display, for a list row. */
export function displayWord(d: { type: string; options?: unknown } | null | undefined): string {
  const kind = (d?.options as { kind?: string } | undefined)?.kind;
  switch (d?.type) {
    case "table":
      return "Table";
    case "list":
      return "List";
    case "number":
      return "Number";
    case "chart":
      return kind === "line" ? "Line chart" : "Bar chart";
    case "timeline":
      return "Timeline";
    case "checklist":
      return "Checklist";
    default:
      return "Panel";
  }
}

export const EMPTY_LINE = "Ask your AI app for a panel.";
export const EMPTY_EXAMPLE = "“Add a panel listing every contract renewal date, with the document it came from.”";

/** "Showing 200 of 340 rows" / "Showing all 12 rows". `truncated` is the engine's word that rows were cut. */
export function rowsLine(shown: number, truncated: boolean): string {
  if (truncated) return `Showing the first ${shown} ${shown === 1 ? "row" : "rows"}; there are more than this panel can draw.`;
  return `${shown} ${shown === 1 ? "row" : "rows"}`;
}

/** The note for rows the script returned without a source. */
export function uncitedLine(n: number): string {
  return n > 0 ? `${n} ${n === 1 ? "row has" : "rows have"} no source document.` : "";
}

/** One line for a proposal, in plain words; `shows` / `runs` are the engine's own sentences. */
export function proposalLine(p: Pick<PanelProposal, "title" | "shows" | "runs" | "withheld">): string {
  if (p.withheld) return `Your AI proposed a panel, but it was withheld because it referred to a document that was removed.`;
  // cg331: plain words for a person; the engine's "run the saved script ..." sentence (`runs`) is not shown
  const what = String(p.shows || "").trim();
  return `Your AI app proposed a panel, \u201c${p.title}\u201d. It shows ${what ? what + " " : ""}from your documents.`;
}

/** Why a panel shows no rows, as one message, or "" when it has something to draw. */
export function problemText(run: Pick<PanelRun, "problems"> | null | undefined): string {
  const ps = (run?.problems ?? []).filter((x) => typeof x === "string" && x.trim());
  if (!ps.length) return "";
  return ps.length === 1 ? ps[0] : ps.join(" ");
}

// ── cells ────────────────────────────────────────────────────────────────────────────────────

export function isNumeric(v: unknown): v is number {
  return typeof v === "number" && Number.isFinite(v);
}

/** The cell as text. Numbers get grouping; currency is shown with the code the panel names (EUR 1,200.00), or as
 * a plain number when it names none: no symbol is invented. A percent is in percent points when
 * `points` (its column's unit, see percentPoints), else a fraction. */
export function formatCell(v: Cell | undefined, format?: PanelFormat | string, currency?: string, points?: boolean): string {
  if (v === null || v === undefined || v === "") return "—";
  if (typeof v === "boolean") return v ? "Yes" : "No";
  if (format === "date") return formatDate(String(v));
  if (format === "number" || format === "currency" || format === "percent") {
    if (!isNumeric(v)) return String(v);
    if (format === "percent") return `${trim((points ?? Math.abs(v) > 1) ? v : v * 100)}%`;
    if (format === "currency") return (currency ? currency + " " : "") + group(v, 2);
    return group(v, 2);
  }
  return typeof v === "number" ? group(v, 2) : String(v);
}

/** A percent column has one unit: any value above 1 in size means percent points, else fractions.
 * The exported file follows the same rule (canongraph/panel_export.py). */
export function percentPoints(rows: PanelRow[], key: string): boolean {
  return rows.some((r) => isNumeric(r.cells[key]) && Math.abs(r.cells[key] as number) > 1);
}

function trim(n: number): string {
  return String(Math.round(n * 10) / 10);
}

function group(n: number, maxDecimals: number): string {
  const rounded = Math.round(Math.abs(n) * 10 ** maxDecimals) / 10 ** maxDecimals;
  const [int, dec] = String(rounded).split(".");
  return (n < 0 && rounded !== 0 ? "-" : "") + int.replace(/\B(?=(\d{3})+(?!\d))/g, ",") + (dec ? "." + dec : "");
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** `2026-03-01` → `1 Mar 2026`, `2026-03` → `Mar 2026`; anything else (FY25, Q3 2026) is kept as is. */
export function formatDate(s: string): string {
  const m = /^(\d{4})-(\d{2})(?:-(\d{2}))?(?:[T ].*)?$/.exec(s.trim());
  if (!m) return s;
  const mon = MONTHS[Number(m[2]) - 1];
  if (!mon) return s;
  return m[3] ? `${Number(m[3])} ${mon} ${m[1]}` : `${mon} ${m[1]}`;
}

/** Right-align a column only when its format is numeric. */
export function alignsRight(format?: PanelFormat | string): boolean {
  return format === "number" || format === "currency" || format === "percent";
}

// ── timeline and checklist ───────────────────────────────────────────────────────────────────

/** Rows by date, earliest first; a row with no readable date goes last, in its own order. */
export function sortTimeline(rows: PanelRow[], dateKey: string): PanelRow[] {
  const key = (r: PanelRow) => {
    const v = r.cells[dateKey];
    return typeof v === "string" && /^\d{4}-\d{2}/.test(v) ? v : null;
  };
  return rows
    .map((r, i) => ({ r, i, k: key(r) }))
    .sort((a, b) => (a.k === null && b.k === null ? a.i - b.i : a.k === null ? 1 : b.k === null ? -1 : a.k < b.k ? -1 : a.k > b.k ? 1 : a.i - b.i))
    .map((x) => x.r);
}

export function checklistSummary(rows: PanelRow[], doneKey: string): string {
  const done = rows.filter((r) => r.cells[doneKey] === true).length;
  return `${done} of ${rows.length} done`;
}

// ── sources ──────────────────────────────────────────────────────────────────────────────────

/** "Harbor review.pdf, p. 4" — the document and where in it, as answers show them. */
export function sourceLabel(c: Cite | null | undefined): string {
  if (!c || !c.doc_id) return "";
  const where = c.locator ? String(c.locator) : c.page !== undefined && c.page !== null && c.page !== "" ? `p. ${c.page}` : "";
  return baseName(c.doc_id) + (where ? `, ${where}` : "");
}

// ── charts ───────────────────────────────────────────────────────────────────────────────────

export const CHART = { w: 640, h: 260, left: 56, right: 16, top: 14, bottom: 44 } as const;
const SERIES_COLORS = ["var(--accent)", "var(--type-3)", "var(--type-6)", "var(--type-0)"];
export const seriesColor = (i: number) => SERIES_COLORS[i % SERIES_COLORS.length];

export interface ChartTick {
  value: number;
  y: number;
  label: string;
}

export interface ChartPoint {
  /** index into the rows, so a point can name its row */
  row: number;
  x: number;
  y: number;
  value: number;
  label: string;
}

export interface ChartSeries {
  key: string;
  color: string;
  points: ChartPoint[];
  /** a line chart's path; "" when fewer than two points */
  path: string;
}

export interface ChartBar {
  row: number;
  series: number;
  x: number;
  y: number;
  w: number;
  h: number;
  value: number;
  label: string;
  color: string;
}

export interface ChartGeometry {
  empty: boolean;
  ticks: ChartTick[];
  zeroY: number;
  xLabels: { x: number; label: string; row: number }[];
  bars: ChartBar[];
  series: ChartSeries[];
  /** a short sentence for a screen reader: what is plotted and its range */
  summary: string;
}

/** A "nice" step for an axis: 1, 2, 2.5 or 5 times a power of ten. */
export function niceStep(range: number, target = 5): number {
  if (!(range > 0) || !Number.isFinite(range)) return 1;
  const raw = range / target;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const f = raw / mag;
  const m = f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10;
  return m * mag;
}

/** The y axis: it always contains zero (a bar's base), spans every value (negatives too), and its
 * ends are multiples of the step. */
export function niceAxis(min: number, max: number): { lo: number; hi: number; step: number } {
  const lo0 = Math.min(0, min);
  const hi0 = Math.max(0, max);
  if (lo0 === hi0) return { lo: 0, hi: 1, step: 0.25 };
  const step = niceStep(hi0 - lo0);
  return { lo: Math.floor(lo0 / step) * step, hi: Math.ceil(hi0 / step) * step, step };
}

function axisLabel(v: number, format?: string): string {
  if (format === "percent") return formatCell(v, "percent", undefined, true);
  const a = Math.abs(v);
  if (a >= 1e9) return (v < 0 ? "-" : "") + trim(a / 1e9) + "B";
  if (a >= 1e6) return (v < 0 ? "-" : "") + trim(a / 1e6) + "M";
  if (a >= 1e4) return (v < 0 ? "-" : "") + trim(a / 1e3) + "K";
  return group(v, 2);
}

/** Everything the chart component draws, from the rows and the display's options. Pure: it handles
 * no rows, one row, up to 200 points, negative values and non-numeric cells (those are skipped). */
export function chartGeometry(
  rows: PanelRow[],
  o: { kind: "bar" | "line"; x: string; y: string[]; format?: PanelFormat | string },
  box: { w: number; h: number; left: number; right: number; top: number; bottom: number } = CHART,
): ChartGeometry {
  const ys = o.y.length ? o.y : [];
  if (o.format === "percent") {
    // plot and label every series in percent points, whatever unit its column came in
    const fractions = ys.filter((k) => !percentPoints(rows, k));
    rows = rows.map((r) => ({ ...r, cells: { ...r.cells, ...Object.fromEntries(fractions.filter((k) => isNumeric(r.cells[k])).map((k) => [k, (r.cells[k] as number) * 100])) } }));
  }
  const vals: number[] = [];
  for (const r of rows) for (const k of ys) if (isNumeric(r.cells[k])) vals.push(r.cells[k] as number);
  if (!rows.length || !vals.length) return { empty: true, ticks: [], zeroY: box.h - box.bottom, xLabels: [], bars: [], series: [], summary: "No data to chart." };
  const { lo, hi, step } = niceAxis(Math.min(...vals), Math.max(...vals));
  const px0 = box.left;
  const px1 = box.w - box.right;
  const py0 = box.h - box.bottom;
  const py1 = box.top;
  const yOf = (v: number) => py0 - ((v - lo) / (hi - lo)) * (py0 - py1);
  const ticks: ChartTick[] = [];
  for (let v = lo; v <= hi + step / 1e6; v += step) {
    const val = Math.round(v / step) * step;
    ticks.push({ value: val, y: yOf(val), label: axisLabel(val, o.format) });
  }
  const n = rows.length;
  const band = (px1 - px0) / n;
  const xCenter = (i: number) => (o.kind === "bar" ? px0 + band * (i + 0.5) : n === 1 ? (px0 + px1) / 2 : px0 + ((px1 - px0) * i) / (n - 1));
  const label = (i: number) => {
    const v = rows[i].cells[o.x];
    return v === null || v === undefined ? "" : o.format === undefined && typeof v === "string" && /^\d{4}-\d{2}/.test(v) ? formatDate(v) : String(v);
  };
  // thin the x labels so they never overlap: about one per 56px
  const every = Math.max(1, Math.ceil(n / Math.max(1, Math.floor((px1 - px0) / 56))));
  const xLabels = rows.map((_, i) => i).filter((i) => i % every === 0).map((i) => ({ x: xCenter(i), label: label(i), row: i }));
  const zeroY = yOf(0);
  const bars: ChartBar[] = [];
  const series: ChartSeries[] = ys.map((key, si) => {
    const points: ChartPoint[] = [];
    rows.forEach((r, i) => {
      const v = r.cells[key];
      if (isNumeric(v)) points.push({ row: i, x: xCenter(i), y: yOf(v), value: v, label: label(i) });
    });
    return { key, color: seriesColor(si), points, path: points.length > 1 ? points.map((p, j) => `${j ? "L" : "M"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ") : "" };
  });
  if (o.kind === "bar") {
    const gap = Math.min(6, band * 0.2);
    const bw = Math.max(1, (band - gap) / Math.max(1, ys.length));
    series.forEach((s, si) => {
      for (const p of s.points) {
        const top = Math.min(p.y, zeroY);
        bars.push({ row: p.row, series: si, x: px0 + band * p.row + gap / 2 + bw * si, y: top, w: bw, h: Math.max(1, Math.abs(zeroY - p.y)), value: p.value, label: p.label, color: s.color });
      }
    });
  }
  const first = label(0);
  const last = label(n - 1);
  const summary = `${o.kind === "bar" ? "Bar" : "Line"} chart of ${ys.join(", ")}: ${n} ${n === 1 ? "point" : "points"}${n > 1 ? ` from ${first} to ${last}` : ""}; lowest ${axisLabel(Math.min(...vals), o.format)}, highest ${axisLabel(Math.max(...vals), o.format)}.`;
  return { empty: false, ticks, zeroY, xLabels, bars, series, summary };
}
