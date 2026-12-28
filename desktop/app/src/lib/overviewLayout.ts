// cg171 — the Overview as a page the person builds on: a page is tabs, a tab is blocks, and the
// app's default tabs are ordinary blocks. PURE (tests/cg171-layout.test.ts).
//
// Two shapes: `Tab[]` is what the screen draws (the app's defaults merged with the person's saved
// layout); `SavedLayout` is what is stored with the project. Every edit takes a `Tab[]` and returns
// a new one; `toSaved` stores the result. The rules the merge keeps:
//   - a tab or block the person hid stays hidden when the app later adds facts (it is saved by id);
//   - a default tab or block the person never saw (new facts) appears at its default place;
//   - a default tab or block with nothing to show is not drawn, and the person's choice for it is
//     remembered for when it has;
//   - "Restore the default layout" is `null` saved: nothing of the person's is kept.

import { isAdded, type BlockKind, type BuiltinKey, type SavedBlock, type SavedLayout, type SavedTab, type Width, type AnswerShape } from "./overview";

export interface Block {
  id: string;
  kind: BlockKind;
  key?: BuiltinKey;
  width: Width;
  hidden: boolean;
  question?: string;
  shape?: AnswerShape;
  panel?: string;
  text?: string;
  analysis?: string;
  /** cg324: a written section's or a diagram's content, who made it and when it was last written */
  content?: unknown;
  by?: string;
  at?: string;
}

export interface Tab {
  id: string;
  title: string;
  /** the app's own title, for "rename" and for showing what was renamed */
  defaultTitle: string | null;
  /** one of the app's tabs (it can be hidden but not removed) */
  builtin: boolean;
  hidden: boolean;
  blocks: Block[];
}

const blockOf = (b: SavedBlock, fallback?: Block): Block => ({
  id: b.id,
  kind: b.kind,
  key: b.key ?? fallback?.key,
  width: b.width ?? fallback?.width ?? "full",
  hidden: b.hidden ?? fallback?.hidden ?? false,
  ...(b.question !== undefined ? { question: b.question } : {}),
  ...(b.shape !== undefined ? { shape: b.shape } : {}),
  ...(b.panel !== undefined ? { panel: b.panel } : {}),
  ...(b.text !== undefined ? { text: b.text } : {}),
  ...(b.analysis !== undefined ? { analysis: b.analysis } : {}),
  ...(b.content !== undefined ? { content: b.content } : {}),
  ...(b.by !== undefined ? { by: b.by } : {}),
  ...(b.at !== undefined ? { at: b.at } : {}),
});

/** PURE. Merge a list of default items with the person's saved order: saved order first (items
 * the defaults no longer have are dropped), new defaults inserted after the default that precedes
 * them. */
function mergeOrder<T extends { id: string }>(defaults: T[], saved: T[], isDefault: (x: T) => boolean): T[] {
  const byId = new Map(defaults.map((d) => [d.id, d]));
  const out: T[] = [];
  for (const s of saved) if (!isDefault(s) || byId.has(s.id)) out.push(s);
  const have = new Set(out.map((x) => x.id));
  defaults.forEach((d, i) => {
    if (have.has(d.id)) return;
    // after the nearest earlier default that is already placed, else at the front
    let at = 0;
    for (let k = i - 1; k >= 0; k--) {
      const j = out.findIndex((x) => x.id === defaults[k].id);
      if (j >= 0) {
        at = j + 1;
        break;
      }
    }
    out.splice(at, 0, d);
    have.add(d.id);
  });
  return out;
}

/** PURE. The tabs to draw: the app's defaults (empty ones already left out) merged with the saved layout. */
export function resolveLayout(defaults: Tab[], saved: SavedLayout | null | undefined): Tab[] {
  if (!saved) return defaults.map((t) => ({ ...t, blocks: t.blocks.map((b) => ({ ...b })) }));
  const dById = new Map(defaults.map((t) => [t.id, t]));
  const savedTabs: Tab[] = saved.tabs.map((st) => {
    const d = dById.get(st.id);
    if (!d && !st.custom) return { id: st.id, title: st.title ?? st.id, defaultTitle: null, builtin: true, hidden: !!st.hidden, blocks: [] }; // default tab with nothing to show now (dropped below)
    const dBlocks = d?.blocks ?? [];
    const dbById = new Map(dBlocks.map((b) => [b.id, b]));
    const sBlocks: Block[] = st.blocks.map((b) => blockOf(b, dbById.get(b.id)));
    // cg324: a panel the app put on its own Panels tab (id b:panel:...) is the app's, like a builtin block
    const blocks = mergeOrder(dBlocks, sBlocks, (b) => b.kind === "builtin" || b.id.startsWith("b:"));
    return {
      id: st.id,
      title: st.title?.trim() || d?.title || st.id,
      defaultTitle: d?.title ?? null,
      builtin: !st.custom,
      hidden: !!st.hidden,
      blocks,
    };
  });
  // a saved default tab the app has nothing for now is not drawn
  const present = savedTabs.filter((t) => !(t.builtin && !dById.has(t.id)));
  const merged = mergeOrder(defaults.map((d) => ({ ...d, blocks: d.blocks.map((b) => ({ ...b })) })), present, (t) => t.builtin);
  return merged;
}

/** PURE. What to store: the whole page as the person has it, plus what they chose for default tabs
 * and blocks that have nothing to show right now (so a hidden tab stays hidden when facts arrive). */
export function toSaved(tabs: Tab[], prev: SavedLayout | null | undefined): SavedLayout {
  const out: SavedTab[] = tabs.map((t) => {
    const prevTab = prev?.tabs.find((p) => p.id === t.id);
    const blocks: SavedBlock[] = t.blocks.map((b) => savedBlock(b));
    // default blocks that are empty right now keep the person's earlier choice
    for (const pb of prevTab?.blocks ?? []) if ((pb.kind === "builtin" || pb.id.startsWith("b:")) && !blocks.some((b) => b.id === pb.id)) blocks.push(pb);
    return {
      id: t.id,
      ...(t.defaultTitle !== null && t.title !== t.defaultTitle ? { title: t.title } : t.defaultTitle === null ? { title: t.title } : {}),
      ...(t.hidden ? { hidden: true } : {}),
      ...(t.builtin ? {} : { custom: true }),
      blocks,
    };
  });
  for (const p of prev?.tabs ?? []) if (!p.custom && !out.some((t) => t.id === p.id)) out.push(p);
  return { v: 1, tabs: out };
}

function savedBlock(b: Block): SavedBlock {
  const s: SavedBlock = { id: b.id, kind: b.kind, width: b.width };
  if (b.key) s.key = b.key;
  if (b.hidden) s.hidden = true;
  if (b.question !== undefined) s.question = b.question;
  if (b.shape !== undefined) s.shape = b.shape;
  if (b.panel !== undefined) s.panel = b.panel;
  if (b.text !== undefined) s.text = b.text;
  if (b.analysis !== undefined) s.analysis = b.analysis;
  if (b.content !== undefined) s.content = b.content;
  if (b.by !== undefined) s.by = b.by;
  if (b.at !== undefined) s.at = b.at;
  return s;
}

/** PURE. The app's default tabs from the definitions, keeping only blocks that have content and
 * tabs that keep at least one block. `has(key)` says whether a built-in block has anything to show. */
export function defaultTabs(defs: { id: string; title: string; blocks: { key: BuiltinKey; width: Width }[] }[], has: (k: BuiltinKey) => boolean): Tab[] {
  return defs
    .map((d): Tab => ({
      id: d.id,
      title: d.title,
      defaultTitle: d.title,
      builtin: true,
      hidden: false,
      blocks: d.blocks.filter((b) => has(b.key)).map((b): Block => ({ id: `b:${b.key}`, kind: "builtin", key: b.key, width: b.width, hidden: false })),
    }))
    .filter((t) => t.blocks.length > 0);
}

// ── edits (each returns a new array; an unknown id changes nothing) ──────────────────────────

const mapTab = (tabs: Tab[], id: string, f: (t: Tab) => Tab): Tab[] => tabs.map((t) => (t.id === id ? f(t) : t));

/** PURE. An id not in `taken`: "t:3", "q:2". */
export function nextId(prefix: string, taken: Iterable<string>): string {
  const set = new Set(taken);
  let n = 1;
  while (set.has(`${prefix}:${n}`)) n++;
  return `${prefix}:${n}`;
}
export const allTabIds = (tabs: Tab[]): string[] => tabs.map((t) => t.id);
export const allBlockIds = (tabs: Tab[]): string[] => tabs.flatMap((t) => t.blocks.map((b) => b.id));

export function addTab(tabs: Tab[], title: string): { tabs: Tab[]; id: string } {
  const id = nextId("t", allTabIds(tabs));
  return { tabs: [...tabs, { id, title: title.trim() || "New tab", defaultTitle: null, builtin: false, hidden: false, blocks: [] }], id };
}

export function renameTab(tabs: Tab[], id: string, title: string): Tab[] {
  const t = title.trim();
  if (!t) return tabs;
  return mapTab(tabs, id, (x) => ({ ...x, title: t }));
}

export function hideTab(tabs: Tab[], id: string): Tab[] {
  return mapTab(tabs, id, (t) => ({ ...t, hidden: true }));
}
export function showTab(tabs: Tab[], id: string): Tab[] {
  return mapTab(tabs, id, (t) => ({ ...t, hidden: false }));
}

/** the person's own tab goes; one of the app's can only be hidden */
export function removeTab(tabs: Tab[], id: string): Tab[] {
  const t = tabs.find((x) => x.id === id);
  if (!t) return tabs;
  return t.builtin ? hideTab(tabs, id) : tabs.filter((x) => x.id !== id);
}

/** Move one step towards the start (-1) or the end (+1), past the next tab that is shown. */
export function moveTab(tabs: Tab[], id: string, delta: -1 | 1): Tab[] {
  return moveIn(tabs, (t) => t.id === id, delta, (t) => !t.hidden);
}

/** Put a tab where another is (drag and drop): before it. */
export function placeTab(tabs: Tab[], id: string, beforeId: string): Tab[] {
  return placeBefore(tabs, (t) => t.id === id, (t) => t.id === beforeId);
}

function moveIn<T>(xs: T[], is: (x: T) => boolean, delta: -1 | 1, shown: (x: T) => boolean): T[] {
  const i = xs.findIndex(is);
  if (i < 0) return xs;
  let j = i + delta;
  while (j >= 0 && j < xs.length && !shown(xs[j])) j += delta;
  if (j < 0 || j >= xs.length) return xs;
  const out = [...xs];
  const [x] = out.splice(i, 1);
  out.splice(j, 0, x);
  return out;
}

function placeBefore<T>(xs: T[], is: (x: T) => boolean, before: (x: T) => boolean): T[] {
  const i = xs.findIndex(is);
  if (i < 0 || xs.findIndex(before) < 0 || i === xs.findIndex(before)) return xs;
  const out = [...xs];
  const [x] = out.splice(i, 1);
  out.splice(out.findIndex(before), 0, x);
  return out;
}

export function addBlock(tabs: Tab[], tabId: string, block: Omit<Block, "id" | "hidden" | "width"> & { width?: Width }): { tabs: Tab[]; id: string } {
  const id = nextId(block.kind === "question" ? "q" : block.kind === "panel" ? "p" : block.kind === "note" ? "n" : block.kind === "analysis" ? "a" : block.kind === "text" ? "w" : block.kind === "diagram" ? "d" : "x", allBlockIds(tabs));
  const b: Block = { ...block, id, width: block.width ?? "full", hidden: false };
  if (!tabs.some((t) => t.id === tabId)) return { tabs, id };
  return { tabs: mapTab(tabs, tabId, (t) => ({ ...t, blocks: [...t.blocks, b] })), id };
}

/** a block the person (or an AI app) added is removed; one of the app's can only be hidden */
export function removeBlock(tabs: Tab[], tabId: string, blockId: string): Tab[] {
  return mapTab(tabs, tabId, (t) => {
    const b = t.blocks.find((x) => x.id === blockId);
    if (!b) return t;
    return b.kind === "builtin" ? { ...t, blocks: t.blocks.map((x) => (x.id === blockId ? { ...x, hidden: true } : x)) } : { ...t, blocks: t.blocks.filter((x) => x.id !== blockId) };
  });
}
export function hideBlock(tabs: Tab[], tabId: string, blockId: string): Tab[] {
  return mapTab(tabs, tabId, (t) => ({ ...t, blocks: t.blocks.map((b) => (b.id === blockId ? { ...b, hidden: true } : b)) }));
}
export function showBlock(tabs: Tab[], tabId: string, blockId: string): Tab[] {
  return mapTab(tabs, tabId, (t) => ({ ...t, blocks: t.blocks.map((b) => (b.id === blockId ? { ...b, hidden: false } : b)) }));
}
export function setWidth(tabs: Tab[], tabId: string, blockId: string, width: Width): Tab[] {
  return mapTab(tabs, tabId, (t) => ({ ...t, blocks: t.blocks.map((b) => (b.id === blockId ? { ...b, width } : b)) }));
}
export function editBlock(tabs: Tab[], tabId: string, blockId: string, patch: Partial<Pick<Block, "question" | "shape" | "text" | "panel">>): Tab[] {
  return mapTab(tabs, tabId, (t) => ({ ...t, blocks: t.blocks.map((b) => (b.id === blockId ? { ...b, ...patch } : b)) }));
}
export function moveBlock(tabs: Tab[], tabId: string, blockId: string, delta: -1 | 1): Tab[] {
  return mapTab(tabs, tabId, (t) => ({ ...t, blocks: moveIn(t.blocks, (b) => b.id === blockId, delta, (b) => !b.hidden) }));
}
/** drag and drop: put a block before another in the same tab */
export function placeBlock(tabs: Tab[], tabId: string, blockId: string, beforeId: string): Tab[] {
  return mapTab(tabs, tabId, (t) => ({ ...t, blocks: placeBefore(t.blocks, (b) => b.id === blockId, (b) => b.id === beforeId) }));
}

/** PURE. The shown blocks of a tab (hidden ones are drawn only while editing). */
export const shownBlocks = (t: Tab): Block[] => t.blocks.filter((b) => !b.hidden);
/** PURE. The tabs the strip shows (hidden ones only while editing). */
export const shownTabs = (tabs: Tab[], editing: boolean): Tab[] => tabs.filter((t) => editing || !t.hidden);

/** PURE. The tab that holds a block with the fact; null when no shown block does. */
export function tabOfFact(tabs: Tab[], factIdsOfBlock: (b: Block) => string[], factId: string): { tab: Tab; block: Block } | null {
  for (const t of tabs) {
    if (t.hidden) continue;
    for (const b of t.blocks) if (!b.hidden && factIdsOfBlock(b).includes(factId)) return { tab: t, block: b };
  }
  return null;
}

/** PURE. Is the page still the app's default (so "Restore the default layout" has nothing to do)? */
export function isDefaultLayout(tabs: Tab[], defaults: Tab[]): boolean {
  return JSON.stringify(tabs) === JSON.stringify(defaults);
}

export { isAdded };

// ── what to tell the engine (cg174) ──────────────────────────────────────────────────────────
// The engine stores what the person DID (ops), not a snapshot of the page: a snapshot would pin the
// default blocks where they stand today and a block the app adds later would never appear at its place.
// `diffOps(prev, next)` turns an edit (two `Tab[]`) into the engine's ops (canongraph/overview/layout.py).

export type LayoutOp =
  | { op: "tab_add"; tab: { id: string; title: string } }
  | { op: "tab_rename"; tab: string; title: string }
  | { op: "tab_hide"; tab: string; hidden: boolean }
  | { op: "tab_move"; tab: string; before: string | null }
  | { op: "tab_remove"; tab: string }
  | { op: "block_add"; tab: string; block: SavedBlock }
  | { op: "block_move"; block: string; tab: string; before: string | null }
  | { op: "block_width"; block: string; width: Width }
  | { op: "block_hide"; block: string; hidden: boolean }
  | { op: "block_remove"; block: string }
  | { op: "block_edit"; block: string; text?: string; question?: string; shape?: AnswerShape; panel?: string; content?: unknown };

/** PURE. Ops that carry `prev` to `next`. Adds first, then removals, edits, then order (each moved
 * item is placed before its successor, last to first, so the final order is exactly `next`'s). */
export function diffOps(prev: Tab[], next: Tab[]): LayoutOp[] {
  const ops: LayoutOp[] = [];
  const pTab = new Map(prev.map((t) => [t.id, t]));
  const nTab = new Map(next.map((t) => [t.id, t]));
  const pBlock = new Map<string, { b: Block; tab: string }>();
  for (const t of prev) for (const b of t.blocks) pBlock.set(b.id, { b, tab: t.id });
  const nBlock = new Map<string, { b: Block; tab: string }>();
  for (const t of next) for (const b of t.blocks) nBlock.set(b.id, { b, tab: t.id });

  for (const t of next) if (!pTab.has(t.id)) ops.push({ op: "tab_add", tab: { id: t.id, title: t.title } });
  for (const t of next) {
    for (const b of t.blocks) if (!pBlock.has(b.id)) ops.push({ op: "block_add", tab: t.id, block: savedBlock(b) });
  }
  for (const [id, { b }] of pBlock) if (!nBlock.has(id)) ops.push({ op: "block_remove", block: b.id });
  for (const t of prev) if (!nTab.has(t.id) && !t.builtin) ops.push({ op: "tab_remove", tab: t.id });

  for (const t of next) {
    const p = pTab.get(t.id);
    if (!p) {
      if (t.hidden) ops.push({ op: "tab_hide", tab: t.id, hidden: true });
      continue;
    }
    if (p.title !== t.title) ops.push({ op: "tab_rename", tab: t.id, title: t.title });
    if (p.hidden !== t.hidden) ops.push({ op: "tab_hide", tab: t.id, hidden: t.hidden });
  }
  for (const [id, { b, tab }] of nBlock) {
    const p = pBlock.get(id);
    if (!p) {
      if (b.hidden) ops.push({ op: "block_hide", block: id, hidden: true });
      continue;
    }
    if (p.b.width !== b.width) ops.push({ op: "block_width", block: id, width: b.width });
    if (p.b.hidden !== b.hidden) ops.push({ op: "block_hide", block: id, hidden: b.hidden });
    const edit: Extract<LayoutOp, { op: "block_edit" }> = { op: "block_edit", block: id };
    if (p.b.text !== b.text && b.text !== undefined) edit.text = b.text;
    if (p.b.question !== b.question && b.question !== undefined) edit.question = b.question;
    if (p.b.shape !== b.shape && b.shape !== undefined) edit.shape = b.shape;
    if (p.b.panel !== b.panel && b.panel !== undefined) edit.panel = b.panel;
    if (b.content !== undefined && JSON.stringify(p.b.content) !== JSON.stringify(b.content)) edit.content = b.content;
    if (Object.keys(edit).length > 2) ops.push(edit);
    void tab;
  }

  // order: tabs, then each tab's blocks (a block that changed tab is placed in its new one)
  const common = (xs: string[], has: Set<string>) => xs.filter((x) => has.has(x));
  const pOrder = common(prev.map((t) => t.id), new Set(nTab.keys()));
  const nOrder = common(next.map((t) => t.id), new Set(pTab.keys()));
  if (pOrder.join("\u0000") !== nOrder.join("\u0000")) {
    const all = next.map((t) => t.id);
    for (let i = all.length - 1; i >= 0; i--) ops.push({ op: "tab_move", tab: all[i], before: all[i + 1] ?? null });
  }
  for (const t of next) {
    const p = pTab.get(t.id);
    const before = (p?.blocks ?? []).map((b) => b.id).filter((id) => t.blocks.some((x) => x.id === id));
    const now = t.blocks.map((b) => b.id);
    const moved = now.some((id) => pBlock.get(id) && pBlock.get(id)!.tab !== t.id);
    const same = before.join("\u0000") === now.filter((id) => before.includes(id)).join("\u0000");
    if (same && !moved) continue;
    for (let i = now.length - 1; i >= 0; i--) ops.push({ op: "block_move", block: now[i], tab: t.id, before: now[i + 1] ?? null });
  }
  return ops;
}

/** PURE. The engine's rules for each op, in the page's shapes (the mocks serve layout writes with it,
 * and a test checks `applyOps(prev, diffOps(prev, next))` gives `next`). An op naming something that
 * is not there changes nothing. */
export function applyOps(start: Tab[], ops: LayoutOp[]): Tab[] {
  let tabs = start.map((t) => ({ ...t, blocks: t.blocks.map((b) => ({ ...b })) }));
  const find = (id: string) => {
    for (const t of tabs) {
      const i = t.blocks.findIndex((b) => b.id === id);
      if (i >= 0) return { t, i, b: t.blocks[i] };
    }
    return null;
  };
  const slot = <T extends { id: string }>(xs: T[], before: string | null) => {
    if (before === null) return xs.length;
    const i = xs.findIndex((x) => x.id === before);
    return i < 0 ? xs.length : i;
  };
  for (const o of ops) {
    if (o.op === "tab_add") {
      if (!tabs.some((t) => t.id === o.tab.id)) tabs.push({ id: o.tab.id, title: o.tab.title, defaultTitle: null, builtin: false, hidden: false, blocks: [] });
    } else if (o.op === "tab_rename") {
      tabs = tabs.map((t) => (t.id === o.tab && o.title.trim() ? { ...t, title: o.title.trim() } : t));
    } else if (o.op === "tab_hide") {
      tabs = tabs.map((t) => (t.id === o.tab ? { ...t, hidden: o.hidden } : t));
    } else if (o.op === "tab_remove") {
      tabs = tabs.filter((t) => !(t.id === o.tab && !t.builtin));
    } else if (o.op === "tab_move") {
      const t = tabs.find((x) => x.id === o.tab);
      if (t) {
        tabs = tabs.filter((x) => x !== t);
        tabs.splice(slot(tabs, o.before), 0, t);
      }
    } else if (o.op === "block_add") {
      const t = tabs.find((x) => x.id === o.tab);
      if (t && !find(o.block.id)) t.blocks.push({ ...blockOf(o.block), hidden: !!o.block.hidden });
    } else if (o.op === "block_move") {
      const got = find(o.block);
      const dst = tabs.find((x) => x.id === o.tab);
      if (got && dst) {
        got.t.blocks.splice(got.i, 1);
        dst.blocks.splice(slot(dst.blocks, o.before), 0, got.b);
      }
    } else if (o.op === "block_width") {
      const got = find(o.block);
      if (got) got.b.width = o.width;
    } else if (o.op === "block_hide") {
      const got = find(o.block);
      if (got) got.b.hidden = o.hidden;
    } else if (o.op === "block_remove") {
      const got = find(o.block);
      if (got) {
        if (got.b.kind === "builtin") got.b.hidden = true;
        else got.t.blocks.splice(got.i, 1);
      }
    } else if (o.op === "block_edit") {
      const got = find(o.block);
      if (got) {
        if (o.text !== undefined) got.b.text = o.text;
        if (o.question !== undefined) got.b.question = o.question;
        if (o.shape !== undefined) got.b.shape = o.shape;
        if (o.panel !== undefined) got.b.panel = o.panel;
        if (o.content !== undefined) got.b.content = o.content;
      }
    }
  }
  return tabs;
}
