// PURE helpers for CanonGraph 2.1 "Autopilot" — trust words, activity
// entries, time scopes and value histories. No state, no
// I/O: every screen that shows trust says it the same way, and every rule here is unit-tested.

import { updatedWording } from "./format";
import type {
  ActivityEntry,
  AutoSchemaEntry,
  PropertyHistoryValue,
  TimeScope,
  Trust,
} from "./types";

// ---- time -----------------------------------------------------------------------------------------

/** The engine writes `2026-09-26 14:33:59` (UTC, space-separated). WebKit's Date parser refuses the
 * space, and a bare timestamp would be read as LOCAL time — normalise to ISO-8601 UTC. */
export function engineTime(s: string | null | undefined): string | null {
  if (!s) return null;
  let t = String(s).trim();
  if (/^\d{4}-\d{2}-\d{2} \d/.test(t)) t = t.replace(" ", "T");
  if (/T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(t)) t += "Z";
  return t;
}

// ---- trust ----------------------------------------------------------------------------------------

export const TRUST_ORDER: Trust[] = ["confirmed", "agent", "auto", "tentative"];

export function trustWord(t: Trust | null | undefined): string {
  switch (t) {
    case "confirmed":
      return "Confirmed";
    case "agent":
      return "From an agent";
    case "auto":
      return "Added automatically";
    case "tentative":
      return "Tentative";
    default:
      return "";
  }
}

/** One sentence a person can act on: what this trust state means for how much to rely on it. */
export function trustExplain(t: Trust | null | undefined, sources?: number): string {
  const src = typeof sources === "number" && sources > 0 ? ` · ${sources} independent source${sources === 1 ? "" : "s"}` : "";
  switch (t) {
    case "confirmed":
      return "A person confirmed this" + src;
    case "agent":
      return "Written by an agent you connected" + src;
    case "auto":
      return "Added on its own — corroborated or an earned type" + src;
    case "tentative":
      return "Usable, not yet corroborated — shown dashed until a second source or a check agrees" + src;
    default:
      return "";
  }
}

// ---- the per-type trust meter --------------------------------------------------------------------

const PLURALS: Record<string, string> = {
  person: "People",
  organization: "Organizations",
  company: "Companies",
  technology: "Technologies",
  metric: "Metrics",
  risk: "Risks",
  product: "Products",
  place: "Places",
  location: "Locations",
  deal: "Projects",
  document: "Documents",
  event: "Events",
  project: "Projects",
  task: "Tasks",
  topic: "Topics",
  decision: "Decisions",
  dataset: "Datasets",
  fund: "Funds",
  feature: "Features",
  release: "Releases",
  parking_facility: "Parking facilities",
};

/** "person" → "People"; "works_at" (a relationship) → "“works at” links". */
export function typePlural(type: string, kind: "entity" | "relationship" = "entity"): string {
  if (kind === "relationship") return `“${type.replace(/_/g, " ")}” links`;
  if (PLURALS[type]) return PLURALS[type];
  const t = type.replace(/_/g, " ");
  const cap = t.charAt(0).toUpperCase() + t.slice(1);
  if (/(s|x|ch|sh)$/.test(cap)) return cap + "es";
  if (/[^aeiou]y$/.test(cap)) return cap.slice(0, -1) + "ies";
  return cap + "s";
}

// ---- the activity feed -----------------------------------------------------------------------------

function groupSource(groupId: string): string | null {
  if (!groupId.startsWith("x:")) return null;
  const rest = groupId.slice(2);
  const i = rest.lastIndexOf(":");
  return i > 0 ? rest.slice(0, i) : rest;
}

/** cg39 — the engine's own passes file findings under `x:<pass id>:<n>` (not a document). A person
 * is told what the pass did, never its id ("subject_links:organization:ecb5125aea4e0919"). */
const PASS_LABELS: Record<string, string> = { subject_links: "linking to the subject company" };

/** PURE. The readable name of a pass group's source, or null when the group is a document's. */
export function passLabel(groupId: string): string | null {
  const src = groupSource(groupId);
  if (!src) return null;
  return PASS_LABELS[src.split(":", 1)[0]] ?? null;
}

/** `x:<doc_id>:<head>` → the doc_id (doc ids may themselves contain ':'); null for a pass group. */
export function groupDoc(groupId: string): string | null {
  if (passLabel(groupId)) return null;
  return groupSource(groupId);
}

export interface FeedItem {
  id: string;
  source: "engine" | "schema";
  kind: string;
  icon: string;
  tone: "accent" | "ok" | "warn" | "neutral" | "danger";
  title: string;
  /** the part of the engine title after the first " · ", split for chips */
  parts: string[];
  needYou: number;
  reopened: number;
  at: string | null;
  docId: string | null;
  undo: { available: boolean; what: string } | null;
  entry?: ActivityEntry;
  schema?: AutoSchemaEntry;
}

function num(v: unknown): number {
  return typeof v === "number" && isFinite(v) ? v : 0;
}

/** PURE. What reverting this entry would do, in one sentence (the confirm step shows it). */
export function undoWhat(e: ActivityEntry): string {
  const c = e.counts ?? {};
  const facts = num(c.auto_accepted) || num(c.facts) || num(c.accepted) || e.undo?.event_ids?.length || 0;
  const doc = groupDoc(e.group_id) ?? passLabel(e.group_id);
  const factWord = `${facts} fact${facts === 1 ? "" : "s"}`;
  switch (e.kind) {
    case "extract":
      return `Removes the ${factWord} this pass added from ${doc ?? "the document"} and their citations. The document itself stays.`;
    case "sweep":
      return `Takes back the ${factWord} the policy accepted.`;
    case "review":
      return `Reverses these earlier decisions.`;
    case "agent":
      return `Removes the ${factWord} the agent wrote directly.`;
    // cg32 — set-aside findings and the agent reviewer
    case "set_aside": {
      const n = num(c.set_aside);
      return `Brings the ${n} set-aside finding${n === 1 ? "" : "s"} back — and they stay (the policy never sets them aside again).`;
    }
    case "known":
      return `Takes back the ${num(c.accepted)} corroboration${num(c.accepted) === 1 ? "" : "s"}.`;
    case "agent_review":
      return `Reverses every decision this agent run applied — accepted facts are removed, rejected findings and resolved conflicts are reopened.`;
    default:
      return "";
  }
}

const KIND_ICON: Record<string, string> = {
  extract: "file",
  sweep: "check",
  review: "review",
  agent: "terminal",
  spotcheck: "target",
  policy: "shield",
  undo: "undo",
  pack_enable: "schema",
  pack_disable: "schema",
  type_added: "plus",
  property_promoted: "arrow-up",
  consistency: "split",
  set_aside: "inbox",
  restore: "undo",
  known: "check",
  agent_review: "brain",
  agent_audit: "target",
};

/** PURE. One engine activity entry → a row the feed can render. */
/** PURE. Split an engine title on " · " — but never inside parentheses ("(11 auto · 27 tentative)"). */
export function splitTitle(t: string): string[] {
  const out: string[] = [];
  let depth = 0;
  let cur = "";
  for (let i = 0; i < t.length; i++) {
    const c = t[i];
    if (c === "(") depth++;
    if (c === ")") depth = Math.max(0, depth - 1);
    if (depth === 0 && t.startsWith(" · ", i)) {
      out.push(cur);
      cur = "";
      i += 2;
      continue;
    }
    cur += c;
  }
  out.push(cur);
  return out.map((x) => x.trim()).filter(Boolean);
}

/** PURE. The policy's own sentence, said the way a person would ("People now add on their own"). */
export function policyTitle(e: ActivityEntry): { title: string; parts: string[] } | null {
  const m = /^(\S+) (entity|entitie|relationship)s (now accept automatically|went back to needing a second source)[^\d]*?([\d.]+)(?: over (\d+))?/.exec(e.title ?? "");
  if (!m) return null;
  const who = typePlural(m[1], m[2] === "relationship" ? "relationship" : "entity");
  const lb = Math.round(Number(m[4]) * 100);
  if (m[3].startsWith("now")) return { title: `${who} now add on their own`, parts: [`At least ${lb}% right, measured over ${m[5] ?? "your"} checks`] };
  return { title: `${who} need a second source again`, parts: [`Measured precision fell to ${lb}%`] };
}

export function feedItem(e: ActivityEntry): FeedItem {
  const pol = e.kind === "policy" ? policyTitle(e) : null;
  // 2.7: a document's consistency report reads a newer-source change as "updated", as Conflicts does
  const [rawHead, ...rest] = pol ? [pol.title, ...pol.parts] : splitTitle(e.kind === "consistency" ? updatedWording(String(e.title ?? "")) : String(e.title ?? ""));
  // the app's own decisions arrive under its token's actor name — they are the person's
  let head = e.kind === "review" || e.kind === "spotcheck" ? rawHead.replace(/^(assistant|desktop|app) reviewed/, "You reviewed") : rawHead;
  // a pass that added nothing on its own (e.g. waiting on the local model's check) is a read, not an add
  const zero = /^Added 0 facts from (.+)$/.exec(head);
  if (zero) head = `Read ${zero[1]} — nothing added on its own yet`;
  const c = e.counts ?? {};
  const needYou = num(c.need_review);
  const reopened = num(c.reopened);
  const cause = String(c.cause ?? "");
  const tone: FeedItem["tone"] =
    e.kind === "policy" ? (cause === "demotion" ? "warn" : "ok") : e.kind === "undo" ? "neutral" : e.kind === "consistency" || reopened ? "warn" : e.kind === "spotcheck" ? "accent" : "accent";
  return {
    id: e.group_id,
    source: "engine",
    kind: e.kind,
    icon: KIND_ICON[e.kind] ?? "dot",
    tone,
    title: head,
    parts: rest.filter((p) => !/^0 need/.test(p)),
    needYou,
    reopened,
    at: engineTime(e.at),
    docId: e.kind === "consistency" ? (typeof c.doc_id === "string" ? c.doc_id : null) : groupDoc(e.group_id),
    undo: e.undo?.available ? { available: true, what: undoWhat(e) } : null,
    entry: e,
  };
}

const PACK_LABEL: Record<string, string> = {
  deals: "Projects & finance",
  legal: "Legal & contracts",
  personal: "Personal",
  product: "Product",
  research: "Research",
  software: "Software",
};

/** PURE. `deal ×6, risk ×16` → "found 6 projects and 16 risks". */
export function evidencePhrase(s: string): string {
  const bits = [...s.matchAll(/([a-z_]+) ×(\d+)/g)].map((m) => {
    const n = Number(m[2]);
    const w = m[1] === "deal" ? "project" : m[1].replace(/_/g, " ");
    return `${n} ${n === 1 ? w : typePlural(m[1]).toLowerCase()}`;
  });
  if (!bits.length) return "";
  return "found " + (bits.length > 1 ? bits.slice(0, -1).join(", ") + " and " + bits[bits.length - 1] : bits[0]);
}

/** PURE. An auto-schema change (packs, long-tail types, promoted properties) → a feed row. */
export function schemaFeedItem(a: AutoSchemaEntry): FeedItem {
  const reason = a.reason ?? "";
  let title = a.summary;
  let parts: string[] = [];
  if (a.kind === "pack_enable" || a.kind === "pack_disable") {
    const name = /pack:(?:enable|disable):([a-z_]+)/.exec(reason)?.[1] ?? "";
    const label = PACK_LABEL[name] ?? name;
    title = a.kind === "pack_enable" ? `Turned on the ${label} pack` : `Turned off the ${label} pack`;
    const why = /\(([^)]*)\)\s*$/.exec(reason)?.[1] ?? "";
    const ev = evidencePhrase(why);
    parts = [ev ? ev.charAt(0).toUpperCase() + ev.slice(1) : why === "enabled explicitly" ? "You turned it on" : why].filter(Boolean);
    if (a.kind === "pack_disable") parts = ["Its types are hidden from extraction; the data is kept"];
  } else if (a.kind === "core_moved") {
    // cg80 review I7: told once, with a one-click restore
    const q = (a.quieted ?? []).map((t) => typePlural(t).toLowerCase());
    title = "Simplified what is tagged from documents";
    parts = [q.length ? `${q.join(", ")} are no longer tagged from new documents — nothing was deleted` : "Generic kinds are no longer tagged — nothing was deleted"];
  } else if (a.kind === "type_added") {
    const t = /'([^']+)'/.exec(a.summary)?.[1] ?? a.summary;
    title = `Added a new type: ${t.replace(/_/g, " ")}`;
    const why = reason.replace(/^long-tail type:\s*/, "");
    parts = why ? [why.charAt(0).toUpperCase() + why.slice(1)] : [];
  } else if (a.kind === "property_promoted") {
    const props = (/property:([^ ]+)/.exec(reason)?.[1] ?? "").split(",").filter(Boolean);
    title = "Started tracking " + props.map((x) => { const [t, p] = x.split("."); return `${(p ?? "").replace(/_/g, " ")} on ${typePlural(t).toLowerCase()}`; }).join(", ");
    // One part per property, NAMED: several properties promoted together usually carry the same
    // counts (every column of one table), and identical parts were identical keyed-each keys —
    // Svelte threw each_key_duplicate and the whole Activity list failed to render.
    parts = [...reason.matchAll(/([a-z_]+)\.([a-z_]+) on (\d+) entities \/ (\d+) documents/g)].map((m) => `${m[2].replace(/_/g, " ")}: seen on ${m[3]} ${typePlural(m[1]).toLowerCase()} across ${m[4]} document${m[4] === "1" ? "" : "s"}`);
  }
  return {
    id: `schema:${a.change_id}`,
    source: "schema",
    kind: a.kind,
    icon: KIND_ICON[a.kind] ?? "schema",
    tone: a.kind === "core_moved" && a.undoable ? "warn" : "neutral",
    title,
    parts,
    needYou: 0,
    reopened: 0,
    at: engineTime(a.at),
    docId: null,
    undo: a.undoable ? { available: true, what: schemaUndoWhat(a) } : null,
    schema: a,
  };
}

export function schemaUndoWhat(a: AutoSchemaEntry): string {
  switch (a.kind) {
    case "pack_enable":
      return "Turns the pack off: its types stop being extracted. Facts already found are kept, hidden.";
    case "pack_disable":
      return "Turns the pack back on.";
    case "type_added":
      return "Retires the type. Facts already found are kept, hidden, and can come back.";
    case "property_promoted":
      return "Stops tracking it as a column. The values stay on each entity as extra details.";
    case "core_moved":
      return "Tags these kinds from documents again, as before. Nothing else changes.";
    default:
      return "Reverts this schema change.";
  }
}

/** PURE. Merge the engine feed with auto-schema history, newest first. */
export function mergeFeed(entries: ActivityEntry[], schemaEntries: AutoSchemaEntry[]): FeedItem[] {
  const items = [...entries.map(feedItem), ...schemaEntries.map(schemaFeedItem)];
  const t = (x: FeedItem) => (x.at ? new Date(x.at).getTime() : 0);
  return items.sort((a, b) => t(b) - t(a));
}

/** PURE. Group feed items by day: "Today", "Yesterday", or a date. */
export function dayLabel(iso: string | null, now: number = Date.now()): string {
  if (!iso) return "Earlier";
  const d = new Date(iso);
  if (!isFinite(d.getTime())) return "Earlier";
  const day = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((day(new Date(now)) - day(d)) / 86400000);
  if (diff <= 0) return "Today";
  if (diff === 1) return "Yesterday";
  if (diff < 7) return d.toLocaleDateString(undefined, { weekday: "long" });
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

/** PURE. Totals for "212 facts added on their own this week". */
export function autoAddedSince(entries: ActivityEntry[], sinceMs: number): number {
  let n = 0;
  for (const e of entries) {
    const t = e.at ? new Date(engineTime(e.at)!).getTime() : 0;
    if (t < sinceMs) continue;
    if (e.kind === "extract" || e.kind === "sweep") n += num(e.counts?.auto_accepted);
  }
  return n;
}

// ---- time scopes + histories ----------------------------------------------------------------------

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "2026-07" → "Jul 2026"; "2026-Q2" → "Q2 2026"; "2022" → "2022". */
export function periodLabel(p: string | null | undefined): string {
  if (!p) return "";
  const s = String(p);
  let m = /^(\d{4})-(\d{2})(?:-(\d{2}))?$/.exec(s);
  if (m) return `${m[3] ? Number(m[3]) + " " : ""}${MONTHS[Number(m[2]) - 1] ?? m[2]} ${m[1]}`;
  m = /^(\d{4})-?(Q[1-4]|H[12])$/i.exec(s);
  if (m) return `${m[2].toUpperCase()} ${m[1]}`;
  return s;
}

/** "since Jul 2026" | "as of Q2 2026" | "" */
export function scopeLabel(sc: TimeScope | null | undefined): string {
  if (!sc) return "";
  if (sc.valid_from) return `since ${periodLabel(sc.valid_from)}`;
  if (sc.as_of) return sc.text === "document date" ? `per a ${periodLabel(sc.as_of)} document` : `as of ${periodLabel(sc.as_of)}`;
  return sc.text ?? "";
}

/** Short enough for a one-line timeline: a known title gets its initials. */
export function shortValue(v: unknown): string {
  const s = String(v ?? "");
  const m = /^Chief ([A-Z][a-z]+) (?:([A-Z][a-z]+) )?Officer$/.exec(s);
  if (m) return `C${m[1][0]}${m[2] ? m[2][0] : ""}O`.replace(/^C(.)(.)O$/, "C$1$2O");
  return s;
}

/** PURE. "CFO → COO since Jul 2026" — the history as one line, oldest to newest. */
export function historyLine(values: PropertyHistoryValue[]): string {
  if (!values.length) return "";
  const cur = values.find((v) => v.current) ?? values[values.length - 1];
  const chain = values.map((v) => shortValue(v.value)).join(" → ");
  const sc = scopeLabel(cur.time_scope);
  return sc ? `${chain} ${sc}` : chain;
}
