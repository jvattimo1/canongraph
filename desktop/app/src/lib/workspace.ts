// cg324 — the Overview is the workspace: a WRITTEN SECTION (kind "text") and a DIAGRAM (kind "diagram"). PURE.
//
// The shapes the engine accepts (canongraph/overview/workspace.py) and the small edits the page makes to them.
// Editing is simple on purpose: headings, paragraphs, lists, one table, citations. Heavy writing stays in the AI
// app or in Word. Nothing here touches the network or the DOM; the components only draw and call these.

export interface Cite {
  doc_id: string;
  locator?: string;
  /** typed once, when the citation is made: the engine checks it is in the document and never stores it */
  quote?: string;
  start?: number;
  end?: number;
  hash?: string;
  /** added by the page's read: the document's name, and whether it changed since the citation was made */
  name?: string;
  changed?: boolean;
}
export interface Run {
  text: string;
  b?: boolean;
  i?: boolean;
  cite?: Cite;
  /** the cited document was forgotten: the words stay, the citation is gone */
  gap?: boolean;
}
export type TextEl =
  | { t: "h"; text: string }
  | { t: "p"; runs: Run[] }
  | { t: "ul" | "ol"; items: Run[][] }
  | { t: "table"; head: string[]; rows: Run[][][] };
export interface TextDoc {
  blocks: TextEl[];
}

export interface DNode {
  id: string;
  label: string;
  lane?: string;
  source?: Cite;
  gap?: boolean;
}
export interface DEdge {
  from: string;
  to: string;
  label?: string;
}
export interface DItem {
  label: string;
  x: number;
  y: number;
  source?: Cite;
  gap?: boolean;
}
export interface Axis {
  label: string;
  low: string;
  high: string;
}
export type DiagramType = "flow" | "swimlane" | "matrix";
export interface Diagram {
  type: DiagramType;
  title?: string;
  nodes?: DNode[];
  edges?: DEdge[];
  lanes?: { id: string; label: string }[];
  x?: Axis;
  y?: Axis;
  items?: DItem[];
}

/** the engine's caps (workspace.py), so the page says no before the engine does */
export const CAPS = {
  chars: 20000,
  elements: 200,
  listItems: 60,
  tableRows: 30,
  tableCols: 8,
  nodes: 40,
  edges: 60,
  lanes: 8,
  items: 30,
  label: 80,
};

export const emptyText = (): TextDoc => ({ blocks: [] });
export const plain = (text: string): Run[] => (text ? [{ text }] : []);
export const runsText = (rs: Run[]): string => rs.map((r) => r.text).join("");

// ── runs: edits that keep what a person set (bold, italic, a citation) ────────────────────────────────────

const same = (a: Run, b: Run) => !!a.b === !!b.b && !!a.i === !!b.i && !a.cite && !b.cite && !!a.gap === !!b.gap;

/** PURE. Adjacent runs with the same look and no citation become one; empty runs go. */
export function tidy(rs: Run[]): Run[] {
  const out: Run[] = [];
  for (const r of rs) {
    if (!r.text) continue;
    const last = out[out.length - 1];
    if (last && same(last, r)) out[out.length - 1] = { ...last, text: last.text + r.text };
    else out.push({ ...r });
  }
  return out;
}

/** PURE. The runs cut at a character offset: [before, after]. */
export function cutAt(rs: Run[], at: number): [Run[], Run[]] {
  const left: Run[] = [];
  const right: Run[] = [];
  let pos = 0;
  for (const r of rs) {
    const end = pos + r.text.length;
    if (end <= at) left.push(r);
    else if (pos >= at) right.push(r);
    else {
      left.push({ ...r, text: r.text.slice(0, at - pos) });
      right.push({ ...r, text: r.text.slice(at - pos), ...(r.cite ? { cite: { ...r.cite } } : {}) });
    }
    pos = end;
  }
  return [left, right];
}

/** PURE. The person typed: the new text replaces the old, and what they did not touch keeps its look and its
 *  citation. The common start and end of old and new are kept as they were; the changed middle takes the look of
 *  the run it replaces (a citation is never copied onto new words). */
export function reflow(rs: Run[], next: string): Run[] {
  const old = runsText(rs);
  if (old === next) return rs;
  let p = 0;
  while (p < old.length && p < next.length && old[p] === next[p]) p++;
  let s = 0;
  while (s < old.length - p && s < next.length - p && old[old.length - 1 - s] === next[next.length - 1 - s]) s++;
  const [head, rest] = cutAt(rs, p);
  const [, tail] = cutAt(rest, old.length - s - p);
  const middle = next.slice(p, next.length - s);
  const at = rest[0] ?? head[head.length - 1];
  const look = at ? { ...(at.b ? { b: true } : {}), ...(at.i ? { i: true } : {}) } : {};
  return tidy([...head, ...(middle ? [{ text: middle, ...look }] : []), ...tail]);
}

/** PURE. Bold or italic on the selected characters: off when every character already has it, else on. */
export function toggleMark(rs: Run[], start: number, end: number, mark: "b" | "i"): Run[] {
  if (end <= start) return rs;
  const [a, rest] = cutAt(rs, start);
  const [mid, c] = cutAt(rest, end - start);
  const all = mid.length > 0 && mid.every((r) => r[mark]);
  const changed = mid.map((r) => {
    const n = { ...r };
    if (all) delete n[mark];
    else n[mark] = true;
    return n;
  });
  return tidy([...a, ...changed, ...c]);
}

/** PURE. A citation on the selected characters (or on all of them when nothing is selected). */
export function citeRange(rs: Run[], start: number, end: number, cite: Cite): Run[] {
  const total = runsText(rs).length;
  if (end <= start) (start = 0), (end = total);
  if (end <= start) return rs;
  const [a, rest] = cutAt(rs, start);
  const [mid, c] = cutAt(rest, end - start);
  const text = runsText(mid);
  const look = mid[0] ?? { text };
  return [...a, { text, ...(look.b ? { b: true } : {}), ...(look.i ? { i: true } : {}), cite }, ...c].filter((r) => r.text);
}

/** PURE. Take a citation off (the words stay). */
export function uncite(rs: Run[], index: number): Run[] {
  return tidy(rs.map((r, k) => (k === index ? { ...r, cite: undefined, gap: undefined } : r)));
}

/** PURE. Drop markup-looking tags until none is left: taking one out can join the pieces of another. */
function stripTags(s: string): string {
  let out = s, before: string;
  do {
    before = out;
    out = out.replace(/<\/?[a-zA-Z!?][^>]*>/g, "");
  } while (out !== before);
  return out;
}

/** PURE. What a paste becomes: plain text only. Control characters and markup-looking tags are dropped, one blank
 *  line starts a new paragraph, a single line break is a space. */
export function pastePlain(raw: string): string[] {
  const clean = String(raw ?? "")
    .replace(/\r\n?/g, "\n")
    .replace(/[\u0000-\u0008\u000b-\u001f\u007f­​-‏‪-‮⁠-⁤﻿]/g, "")
    .replace(/\t/g, " ");
  return stripTags(clean)
    .split(/\n\s*\n/)
    .map((p) => p.replace(/\s*\n\s*/g, " ").replace(/ {2,}/g, " ").trim())
    .filter(Boolean);
}

// ── the document: the elements a person can add, move and remove ──────────────────────────────────────────

export type ElKind = "h" | "p" | "ul" | "ol" | "table";
export const EL_LABEL: Record<ElKind, string> = { h: "Heading", p: "Paragraph", ul: "Bullet list", ol: "Numbered list", table: "Table" };

export const hasTable = (d: TextDoc) => d.blocks.some((e) => e.t === "table");

export function blankEl(kind: ElKind): TextEl {
  if (kind === "h") return { t: "h", text: "" };
  if (kind === "p") return { t: "p", runs: [] };
  if (kind === "table") return { t: "table", head: ["", ""], rows: [[[], []]] };
  return { t: kind, items: [[]] };
}

/** PURE. A new element at the end (or after `after`); null when the document is full or already has its table. */
export function addEl(d: TextDoc, kind: ElKind, after?: number): TextDoc | null {
  if (d.blocks.length >= CAPS.elements) return null;
  if (kind === "table" && hasTable(d)) return null;
  const at = after === undefined ? d.blocks.length : Math.min(d.blocks.length, after + 1);
  return { blocks: [...d.blocks.slice(0, at), blankEl(kind), ...d.blocks.slice(at)] };
}
export const removeEl = (d: TextDoc, i: number): TextDoc => ({ blocks: d.blocks.filter((_, k) => k !== i) });
export function moveEl(d: TextDoc, i: number, delta: -1 | 1): TextDoc {
  const j = i + delta;
  if (j < 0 || j >= d.blocks.length) return d;
  const b = [...d.blocks];
  [b[i], b[j]] = [b[j], b[i]];
  return { blocks: b };
}
export const setEl = (d: TextDoc, i: number, el: TextEl): TextDoc => ({ blocks: d.blocks.map((e, k) => (k === i ? el : e)) });

/** PURE. A list item added (null when the list is full) or removed (the last one stays, empty). */
export function addItem(el: Extract<TextEl, { t: "ul" | "ol" }>, after: number): typeof el | null {
  if (el.items.length >= CAPS.listItems) return null;
  return { ...el, items: [...el.items.slice(0, after + 1), [], ...el.items.slice(after + 1)] };
}
export function removeItem(el: Extract<TextEl, { t: "ul" | "ol" }>, i: number): typeof el {
  const items = el.items.filter((_, k) => k !== i);
  return { ...el, items: items.length ? items : [[]] };
}

/** PURE. The table's size changes (null at the caps). */
export function tableAddRow(t: Extract<TextEl, { t: "table" }>): typeof t | null {
  return t.rows.length >= CAPS.tableRows ? null : { ...t, rows: [...t.rows, t.head.map((): Run[] => [])] };
}
export function tableAddCol(t: Extract<TextEl, { t: "table" }>): typeof t | null {
  return t.head.length >= CAPS.tableCols ? null : { ...t, head: [...t.head, ""], rows: t.rows.map((r) => [...r, []]) };
}
export const tableRemoveRow = (t: Extract<TextEl, { t: "table" }>, i: number): typeof t => ({ ...t, rows: t.rows.filter((_, k) => k !== i) });
export function tableRemoveCol(t: Extract<TextEl, { t: "table" }>, j: number): typeof t {
  if (t.head.length <= 1) return t;
  return { ...t, head: t.head.filter((_, k) => k !== j), rows: t.rows.map((r) => r.filter((_, k) => k !== j)) };
}

/** PURE. Every character of words in the document (what the engine counts toward 20,000). */
export function docChars(d: TextDoc): number {
  let n = 0;
  for (const e of d.blocks) {
    if (e.t === "h") n += e.text.length;
    else if (e.t === "p") n += runsText(e.runs).length;
    else if (e.t === "table") n += e.head.join("").length + e.rows.flat().reduce((m, c) => m + runsText(c).length, 0);
    else n += e.items.reduce((m, it) => m + runsText(it).length, 0);
  }
  return n;
}
export const tooLong = (d: TextDoc): string | null =>
  docChars(d) > CAPS.chars ? `A written section can hold at most ${CAPS.chars.toLocaleString("en-US")} characters; this one has ${docChars(d).toLocaleString("en-US")}. Shorten it or split it into two sections.` : null;

/** PURE. The document without empty elements and with trailing spaces trimmed: what Save sends. */
export function cleanDoc(d: TextDoc): TextDoc {
  const out: TextEl[] = [];
  for (const e of d.blocks) {
    if (e.t === "h") {
      const text = e.text.replace(/\s+/g, " ").trim();
      if (text) out.push({ t: "h", text });
    } else if (e.t === "p") {
      const runs = tidy(e.runs);
      if (runsText(runs).trim()) out.push({ t: "p", runs: trimRuns(runs) });
    } else if (e.t === "table") {
      out.push({ ...e, head: e.head.map((h) => h.replace(/\s+/g, " ").trim()), rows: e.rows.map((r) => r.map((c) => trimRuns(tidy(c)))) });
    } else {
      const items = e.items.map((it) => trimRuns(tidy(it))).filter((it) => runsText(it).trim());
      if (items.length) out.push({ t: e.t, items });
    }
  }
  return { blocks: out };
}
function trimRuns(rs: Run[]): Run[] {
  if (!rs.length) return rs;
  const o = rs.map((r) => ({ ...r }));
  o[0].text = o[0].text.replace(/^\s+/, "");
  o[o.length - 1].text = o[o.length - 1].text.replace(/\s+$/, "");
  return o.filter((r) => r.text);
}

/** PURE. The words as plain lines (a card, a title, the strip's tooltip). */
export function docWords(d: TextDoc | null | undefined): string {
  const out: string[] = [];
  for (const e of d?.blocks ?? []) {
    if (e.t === "h") out.push(e.text);
    else if (e.t === "p") out.push(runsText(e.runs));
    else if (e.t === "table") out.push(e.head.join(" | "), ...e.rows.map((r) => r.map(runsText).join(" | ")));
    else out.push(...e.items.map((it, i) => (e.t === "ol" ? `${i + 1}. ` : "- ") + runsText(it)));
  }
  return out.filter(Boolean).join("\n");
}

/** PURE. The citations of a document, in order (so the editor can list them and the page can number them). */
export function citesOf(d: TextDoc): Cite[] {
  const out: Cite[] = [];
  const runs = (rs: Run[]) => rs.forEach((r) => r.cite && out.push(r.cite));
  for (const e of d.blocks) {
    if (e.t === "p") runs(e.runs);
    else if (e.t === "table") e.rows.forEach((r) => r.forEach(runs));
    else if (e.t === "ul" || e.t === "ol") e.items.forEach(runs);
  }
  return out;
}

// ── a diagram, edited as a form ───────────────────────────────────────────────────────────────────────────

export const blankDiagram = (type: DiagramType): Diagram =>
  type === "matrix"
    ? { type, x: { label: "Effort", low: "Low", high: "High" }, y: { label: "Value", low: "Low", high: "High" }, items: [] }
    : type === "swimlane"
      ? { type, lanes: [{ id: "l1", label: "Lane 1" }, { id: "l2", label: "Lane 2" }], nodes: [], edges: [] }
      : { type, nodes: [], edges: [] };

const nextId = (taken: string[], stem: string) => {
  let n = taken.length + 1;
  while (taken.includes(`${stem}${n}`)) n++;
  return `${stem}${n}`;
};

/** PURE. Add a box (null at the cap). A swimlane box goes into `lane` (the first lane when none is given). */
export function addNode(d: Diagram, label: string, lane?: string): Diagram | null {
  const nodes = d.nodes ?? [];
  if (nodes.length >= CAPS.nodes || !label.trim()) return null;
  const n: DNode = { id: nextId(nodes.map((x) => x.id), "n"), label: label.trim().slice(0, CAPS.label) };
  if (d.type === "swimlane") n.lane = lane ?? d.lanes?.[0]?.id;
  return { ...d, nodes: [...nodes, n] };
}
export const renameNode = (d: Diagram, id: string, label: string): Diagram => ({ ...d, nodes: (d.nodes ?? []).map((n) => (n.id === id ? { ...n, label: label.slice(0, CAPS.label) } : n)) });
/** PURE. Remove a box and every arrow that touched it. */
export const removeNode = (d: Diagram, id: string): Diagram => ({ ...d, nodes: (d.nodes ?? []).filter((n) => n.id !== id), edges: (d.edges ?? []).filter((e) => e.from !== id && e.to !== id) });
/** PURE. Connect two boxes (null when it is already there, at the cap, or an id is unknown). */
export function connect(d: Diagram, from: string, to: string, label?: string): Diagram | null {
  const ids = (d.nodes ?? []).map((n) => n.id);
  const edges = d.edges ?? [];
  if (!ids.includes(from) || !ids.includes(to) || edges.length >= CAPS.edges) return null;
  if (edges.some((e) => e.from === from && e.to === to && (e.label ?? "") === (label ?? ""))) return null;
  return { ...d, edges: [...edges, { from, to, ...(label?.trim() ? { label: label.trim().slice(0, CAPS.label) } : {}) }] };
}
export const disconnect = (d: Diagram, i: number): Diagram => ({ ...d, edges: (d.edges ?? []).filter((_, k) => k !== i) });
export const moveToLane = (d: Diagram, id: string, lane: string): Diagram => ({ ...d, nodes: (d.nodes ?? []).map((n) => (n.id === id ? { ...n, lane } : n)) });
export function addLane(d: Diagram, label: string): Diagram | null {
  const lanes = d.lanes ?? [];
  if (lanes.length >= CAPS.lanes || !label.trim()) return null;
  return { ...d, lanes: [...lanes, { id: nextId(lanes.map((l) => l.id), "l"), label: label.trim().slice(0, CAPS.label) }] };
}
/** PURE. Remove a lane; its boxes move to the first lane left (null when it is the last lane). */
export function removeLane(d: Diagram, id: string): Diagram | null {
  const lanes = (d.lanes ?? []).filter((l) => l.id !== id);
  if (!lanes.length) return null;
  return { ...d, lanes, nodes: (d.nodes ?? []).map((n) => (n.lane === id ? { ...n, lane: lanes[0].id } : n)) };
}
export const clamp01 = (v: number): number => (Number.isFinite(v) ? Math.min(1, Math.max(0, Math.round(v * 1000) / 1000)) : 0);
export function addItemTo(d: Diagram, label: string, x: number, y: number): Diagram | null {
  const items = d.items ?? [];
  if (items.length >= CAPS.items || !label.trim()) return null;
  return { ...d, items: [...items, { label: label.trim().slice(0, CAPS.label), x: clamp01(x), y: clamp01(y) }] };
}
export const placeItem = (d: Diagram, i: number, x: number, y: number): Diagram => ({ ...d, items: (d.items ?? []).map((it, k) => (k === i ? { ...it, x: clamp01(x), y: clamp01(y) } : it)) });
export const removeItemFrom = (d: Diagram, i: number): Diagram => ({ ...d, items: (d.items ?? []).filter((_, k) => k !== i) });

/** PURE. A diagram in words: its boxes and arrows (the card, the screen reader). Mirrors the engine's outline. */
export function outline(d: Diagram | null | undefined): string {
  if (!d) return "";
  const head = { flow: "Flow", swimlane: "Swimlane", matrix: "Two-by-two" }[d.type] ?? "Diagram";
  const title = d.title ? ` “${d.title}”` : "";
  if (d.type === "matrix" && d.x && d.y) {
    const pos = (v: number, a: Axis) => (v >= 0.67 ? a.high : v <= 0.33 ? a.low : "middle");
    const its = (d.items ?? []).map((i) => `${i.label} (${pos(i.x, d.x!)}, ${pos(i.y, d.y!)})`).join("; ");
    return `${head}${title}: across ${d.x.label} (${d.x.low} to ${d.x.high}), up ${d.y.label} (${d.y.low} to ${d.y.high}). ${its}`.trim();
  }
  const lab = new Map((d.nodes ?? []).map((n) => [n.id, n.label]));
  let out = `${head}${title}: `;
  if (d.type === "swimlane") for (const l of d.lanes ?? []) out += `${l.label}: ${(d.nodes ?? []).filter((n) => n.lane === l.id).map((n) => n.label).join(", ") || "nothing"}. `;
  else out += `boxes ${(d.nodes ?? []).map((n) => n.label).join(", ")}. `;
  const arrows = (d.edges ?? []).map((e) => `${lab.get(e.from) ?? e.from} to ${lab.get(e.to) ?? e.to}${e.label ? ` (${e.label})` : ""}`).join("; ");
  return (out + (arrows ? `Arrows: ${arrows}.` : "No arrows.")).trim();
}

/** The block as the page serves it (engine `page.tabs[].blocks[]`): the content with names, "as of", what changed. */
export interface ContentData<C> {
  content: C;
  as_of?: string | null;
  changed?: string[];
  forgotten?: number;
  by?: string | null;
  line?: string | null;
}

/** PURE. "as of 9 Dec 2026" from the engine's ISO time (nothing when it has none). */
export function asOfLine(at: string | null | undefined): string | null {
  if (!at) return null;
  const d = new Date(at);
  if (Number.isNaN(d.getTime())) return null;
  return `as of ${d.getUTCDate()} ${["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][d.getUTCMonth()]} ${d.getUTCFullYear()}`;
}

/** PURE. Who made it, as a person reads it: nothing for the person's own, "Proposed by X, approved by you" otherwise. */
export function byLine(by: string | null | undefined): string | null {
  if (!by || by === "you") return null;
  return by === "your request" ? "Drafted from your request, approved by you" : `Written by ${by}, approved by you`;
}
