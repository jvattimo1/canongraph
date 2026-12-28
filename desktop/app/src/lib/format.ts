export function plural(n: number, word: string, pluralWord?: string): string {
  return `${n} ${n === 1 ? word : (pluralWord ?? word + "s")}`;
}

export function formatBytes(n: number | null | undefined): string {
  if (typeof n !== "number" || !isFinite(n)) return "—";
  if (n < 1024) return `${n} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let v = n / 1024;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v.toFixed(v < 10 ? 1 : 0)} ${units[i]}`;
}

export function baseName(path: string): string {
  const parts = String(path).split(/[\\/]/);
  return parts[parts.length - 1] || String(path);
}

/** Lowercase extension without the dot, or "" — used to type a document by its source name. */
export function extensionOf(name: string | null | undefined): string {
  const b = baseName(String(name ?? ""));
  const i = b.lastIndexOf(".");
  if (i <= 0 || i === b.length - 1) return "";
  return b.slice(i + 1).toLowerCase();
}

const KIND_BY_EXT: Record<string, string> = {
  pdf: "PDF",
  doc: "Word",
  docx: "Word",
  md: "Markdown",
  markdown: "Markdown",
  txt: "Text",
  pptx: "Slides",
  ppt: "Slides",
  key: "Slides",
  xlsx: "Sheet",
  xls: "Sheet",
  csv: "CSV",
  html: "HTML",
  htm: "HTML",
  eml: "Email",
  json: "JSON",
  vtt: "Transcript",
  srt: "Transcript",
};

const KIND_NAMES: Record<string, string> = { pdf: "PDF", markdown: "Markdown", text: "Text", docx: "Word", doc: "Word", pptx: "Slides", xlsx: "Sheet", csv: "CSV", html: "HTML", email: "Email", transcript: "Transcript", json: "JSON" };

/** The engine's `kind` when it sent one, else a guess from the file name. */
export function documentKindOf(doc: { kind?: string | null; source?: string | null; doc_id?: string } | null | undefined): string {
  const k = doc?.kind ? String(doc.kind).toLowerCase() : "";
  if (k && KIND_NAMES[k]) return KIND_NAMES[k];
  return documentKind(doc?.source ?? doc?.doc_id);
}

export function documentKind(name: string | null | undefined): string {
  const ext = extensionOf(name);
  return KIND_BY_EXT[ext] ?? (ext ? ext.toUpperCase() : "Text");
}

/** "just now", "5m ago", "3h ago", "Sep 21" — relative to `now` (injectable for tests). */
export function relativeTime(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return "—";
  const t = new Date(iso).getTime();
  if (!isFinite(t)) return String(iso);
  const s = Math.round((now - t) / 1000);
  if (s < 45) return "just now";
  const m = Math.round(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.round(m / 60);
  if (h < 24) return `${h}h ago`;
  const d = Math.round(h / 24);
  if (d < 7) return `${d}d ago`;
  return new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

/** Same day: the clock. Any other day: the date too. Unparseable: verbatim (it is still evidence). */
export function formatRequestedAt(iso: string | null | undefined, now: number = Date.now()): string | null {
  if (typeof iso !== "string" || !iso) return null;
  const d = new Date(iso);
  if (!isFinite(d.getTime())) return iso;
  const ref = new Date(now);
  const pad = (n: number) => (n < 10 ? "0" + n : String(n));
  const clock = pad(d.getHours()) + ":" + pad(d.getMinutes());
  const same =
    d.getFullYear() === ref.getFullYear() && d.getMonth() === ref.getMonth() && d.getDate() === ref.getDate();
  return same ? clock : `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${clock}`;
}

export function compactNumber(n: number | null | undefined): string {
  if (typeof n !== "number" || !isFinite(n)) return "—";
  if (n < 1000) return String(n);
  if (n < 10000) return (n / 1000).toFixed(1).replace(/\.0$/, "") + "k";
  return Math.round(n / 1000) + "k";
}

/** A document's display name: the source file's basename when there is one, else the doc_id. */
export function docDisplayName(doc: { doc_id?: string | null; source?: string | null } | null | undefined): string {
  if (!doc) return "";
  const src = doc.source ? baseName(doc.source) : "";
  return src || doc.doc_id || "(untitled)";
}

/** PURE. 2.7: the engine's consistency wording, read as the app says it — a newer source changing a
 * value is an UPDATE: "3 changes over time" → "3 updated". */
export function updatedWording(text: string | null | undefined): string {
  const s = String(text ?? "");
  // a 2.7 engine already says "N updated" (and keeps "M changes over time" for dated histories)
  if (/\b\d+ updated\b/.test(s)) return s;
  return s.replace(/\b(\d+) changes? over time\b/g, "$1 updated");
}

const IRREGULAR: Record<string, string> = { person: "people", child: "children", man: "men", woman: "women", datum: "data", criterion: "criteria", analysis: "analyses" };

/** cg31 — the plural of an entity-type word ("opportunity" -> "opportunities", "person" ->
 * "people", "process" -> "processes"). A type key may carry underscores ("legal_entity"). */
export function nounPlural(word: string): string {
  const w = String(word ?? "").replace(/_/g, " ").trim();
  if (!w) return w;
  const parts = w.split(" ");
  const last = parts[parts.length - 1];
  const low = last.toLowerCase();
  let out: string;
  if (IRREGULAR[low]) out = IRREGULAR[low];
  else if (/[^aeiou]y$/i.test(last)) out = last.slice(0, -1) + "ies";
  else if (/(s|x|z|ch|sh)$/i.test(last)) out = last + "es";
  else out = last + "s";
  parts[parts.length - 1] = out;
  return parts.join(" ");
}

/** cg31 — the "Since you were last here" line for the strongest gap, in plain words:
 *   57 things look incomplete — opportunity “Deal 12” has no “for account” link (940 of 980
 *   similar opportunities have one)
 * A relationship norm reads as a link, a property as the value it lacks. */
export function gapSentence(
  total: number,
  g: { name?: string | null; key?: string | null; entity_type?: string | null; missing?: { kind?: string; attribute?: string; peers_with?: number; peers_total?: number }[] },
): string {
  const n = Math.max(0, Math.floor(Number(total) || 0));
  const head = `${n.toLocaleString("en-US")} thing${n === 1 ? " looks" : "s look"} incomplete`;
  const m = g?.missing?.[0];
  const type = String(g?.entity_type ?? "").replace(/_/g, " ").trim();
  const name = String(g?.name ?? g?.key ?? "").trim();
  if (!m || !name) return head;
  const attr = String(m.attribute ?? "").replace(/_/g, " ").trim();
  const who = `${type ? type + " " : ""}“${name}”`;
  const lacks = m.kind === "relationship" ? `no “${attr}” link` : `no ${attr}`;
  const peers = typeof m.peers_with === "number" && typeof m.peers_total === "number"
    ? ` (${m.peers_with.toLocaleString("en-US")} of ${m.peers_total.toLocaleString("en-US")} similar ${type ? nounPlural(type) : "entities"} ${m.peers_with === 1 ? "has" : "have"} one)`
    : "";
  return `${head} — ${who} has ${lacks}${peers}`;
}
