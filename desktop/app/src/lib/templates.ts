// cg70 — Templates and Outputs. The templates library (engine: canongraph/templates/, REST in
// templates/rest.py) is per USER, outside every memory: decks, memos, models and house style an
// agent fills from the memory's cited facts. Outputs are the files built from them, per memory.
// Everything here is typed wire shapes plus PURE helpers; the store (stores/templates.svelte.ts)
// owns the state and the screen owns the markup. Engine text is only ever shown as text.

import { call } from "./api";
import { baseName, plural, relativeTime } from "./format";

export type TemplateKind = "pptx" | "docx" | "xlsx" | "text";

export interface TemplateRow {
  name: string;
  kind: TemplateKind;
  ext?: string | null;
  description: string;
  tags: string[];
  bytes?: number | null;
  added_at?: string | null;
  sample: boolean;
}

export interface TemplatesResponse {
  templates: TemplateRow[];
  count: number;
  /** extensions the library takes, with their dot: .pptx .potx .docx .dotx .xlsx .xltx .md .txt .text */
  accepts: string[];
  samples: { names: string[]; installed: string[] };
}

export interface StructureGroup {
  title: string;
  count: number;
  items: { label: string; detail: string }[];
}

export interface TemplateStructure {
  name: string;
  kind: TemplateKind;
  description: string;
  tags: string[];
  facts: { label: string; value: string }[];
  groups: StructureGroup[];
  /** the {{tokens}} an agent fills */
  fields: string[];
}

export interface OutputSource {
  doc_id: string;
  name: string;
  changed: boolean;
  removed: boolean;
}

export interface OutputRow {
  output_id?: string | null;
  file: string;
  template: string;
  kind?: string | null;
  built_at?: string | null;
  citations: number;
  sources: OutputSource[];
  stale: boolean;
  valid: boolean;
  /** not valid, or something of the sample's old subject is in it that the engine cannot change */
  look?: boolean;
  /** pictures and charts of the sample that are in it: worth a check, not a warning */
  kept_pictures?: number;
  kept_charts?: number;
  exists: boolean;
  /** earlier tries at the same job, newest first; nothing is deleted */
  earlier?: { file: string; built_at?: string | null; exists: boolean }[];
}

/** PURE. Should a person look the file over before using it? */
export function needsLook(o: Pick<OutputRow, "valid" | "look">): boolean {
  return !o.valid || !!o.look;
}

/** PURE. "Check 3 pictures and 1 chart kept from the sample", or nothing. */
export function keptLine(o: Pick<OutputRow, "kept_pictures" | "kept_charts">): string {
  const what = [o.kept_pictures ? plural(o.kept_pictures, "picture") : "", o.kept_charts ? plural(o.kept_charts, "chart") : ""].filter(Boolean);
  return what.length ? `Check ${what.join(" and ")} kept from the sample` : "";
}

/** PURE. Source numbers on the pages: a document reads with them, a slide does not. */
export function sourceMarksFor(kind: string | null | undefined): boolean {
  return kind !== "pptx";
}

export interface OutputsResponse {
  outputs: OutputRow[];
  count: number;
  stale: number;
  folder_exists: boolean;
}

/** One part of a sample (a field, slide, section or workbook row) and what the look-up said:
 * found = there are passages with its words; none = nothing found yet; skipped = its name says
 * nothing to look for (a cover, "Agenda"); later = not looked at yet. */
export interface SamplePart {
  id: string;
  label: string;
  place: string;
  status: "found" | "none" | "skipped" | "later";
  doc?: { doc_id: string; name: string; place: string };
}

export interface LookUp {
  template: string;
  kind: TemplateKind;
  version: string;
  project: string;
  parts: SamplePart[];
  /** parts beyond the engine's cap: in the file, not listed */
  more: number;
  next: number | null;
  /** a finished document with no fields in it */
  sample: boolean;
  /** the project has no documents */
  empty: boolean;
}

const enc = encodeURIComponent;

export const templatesApi = {
  list: () => call<TemplatesResponse>("/api/v1/doc-templates"),
  show: (name: string) => call<TemplateStructure>(`/api/v1/doc-templates/${enc(name)}`),
  add: (path: string, o: { name?: string; description?: string; replace?: boolean } = {}) =>
    call<{ added: { name: string; kind: TemplateKind }; fields: string[] }>("/api/v1/doc-templates", { path, ...o }),
  samples: () => call<{ installed: string[] }>("/api/v1/doc-templates/samples", {}),
  remove: (name: string) => call<{ removed: string }>("/api/v1/doc-templates/remove", { name }),
  lookUp: (name: string, project: string, start = 0) => call<LookUp>("/api/v1/doc-templates/look-up", { name, project, start }),
  request: (b: { name: string; project: string; version: string; leave_out: string[]; not_found: string[]; not_looked: string[]; note: string; source_marks: boolean }) =>
    call<{ request: string }>("/api/v1/doc-templates/request", b),
  outputs: () => call<OutputsResponse>("/api/v1/outputs"),
  open: (file: string, reveal = false) => call<{ opened: string; revealed: boolean }>("/api/v1/outputs/open", { file, reveal }),
};

/** The file types the library takes (the engine's `accepts` list wins when it sent one). */
export const TEMPLATE_EXTS = [".pptx", ".potx", ".docx", ".dotx", ".xlsx", ".xltx", ".xlsm", ".xltm", ".md", ".txt"];

/** PURE. Why a chosen file is not taken, naming its type and what to do about it. */
export function refusedTypeText(path: string): string {
  const ext = extOf(path);
  if (ext === ".xls" || ext === ".xlsb") return `This is an older Excel file (${ext}). Open it in Excel, save it as .xlsx or .xlsm, and add that.`;
  if (ext === ".ppt" || ext === ".doc") return `This is an older Office file (${ext}). Save it as ${ext}x and add that.`;
  if (ext === ".pdf") return "A PDF cannot be a template. Add the deck, Word or Excel file it was made from.";
  const what = ext ? `a ${ext} file` : "a file with no type";
  return `CanonGraph cannot use ${what} as a template. It takes decks (.pptx), Word (.docx), Excel (.xlsx, .xlsm), Markdown and text files.`;
}

/** PURE. Lower-case extension with its dot ("" when none). */
export function extOf(path: string): string {
  const name = baseName(path);
  const i = name.lastIndexOf(".");
  return i > 0 ? name.slice(i).toLowerCase() : "";
}

export interface DropSplit {
  take: string[];
  skipped: string[];
}

/** PURE. Which of the dropped / picked paths the library can take, and which it cannot. */
export function splitTemplatePaths(paths: string[], accepts: string[] | null | undefined = null): DropSplit {
  const ok = new Set((accepts?.length ? accepts : TEMPLATE_EXTS).map((e) => e.toLowerCase()));
  const take: string[] = [];
  const skipped: string[] = [];
  for (const p of [...new Set(paths)]) (ok.has(extOf(p)) ? take : skipped).push(p);
  return { take, skipped };
}

/** PURE. "pptx" -> "Slides": the word a person uses, never the engine's key. */
export function kindLabel(kind: string | null | undefined): string {
  switch (kind) {
    case "pptx": return "Slides";
    case "docx": return "Word document";
    case "xlsx": return "Spreadsheet";
    case "text": return "Text";
    default: return "File";
  }
}

/** PURE. The icon a kind uses (names from Icon.svelte). */
export function kindIcon(kind: string | null | undefined): string {
  return kind === "xlsx" ? "table" : kind === "pptx" ? "layers" : "file";
}

/** PURE. The template a file name suggests: letters, digits, dots, dashes (what the engine allows). */
export function suggestName(path: string): string {
  const stem = baseName(path).replace(/\.[^.]+$/, "");
  return stem.trim().toLowerCase().replace(/[^a-z0-9._-]+/g, "-").replace(/^[-._]+|[-._]+$/g, "").slice(0, 64);
}

/** PURE. The sentence an engine refusal reads as. */
/** How long the page waits for one template to be added before it says so and moves on. A reply
 * that never comes (2 Dec 2026: the row said "Adding…" for half an hour while the engine was
 * idle) must end as a plain failure the person can retry, never as a spinner with no end. */
export const ADD_WAIT_MS = 150_000;
export const ADD_NO_ANSWER = "CanonGraph did not answer, so this file was not added. Try again.";

/** `p`, or a rejection with `message` after `ms`. The timer is cleared when `p` settles. */
export function withDeadline<T>(p: Promise<T>, ms: number, message: string): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const t = setTimeout(() => reject(new Error(message)), ms);
    p.then(
      (v) => { clearTimeout(t); resolve(v); },
      (e) => { clearTimeout(t); reject(e); },
    );
  });
}

export function addFailureText(message: string): string {
  if (/already exists/.test(message)) return `${message.replace(/\s*\(pass replace=true.*$/, "")} — replace it, or use another name.`;
  if (/outside_ingest_roots|only ingests files inside/.test(message)) return "CanonGraph can only take a file from inside your home folder.";
  if (/hidden/.test(message)) return "That file is inside a hidden folder. Move it somewhere visible first.";
  return message;
}

/** PURE. "Mar 4, 2026" — the build date. Empty when the engine sent none. */
export function builtText(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return "";
  const t = Date.parse(iso);
  if (!isFinite(t)) return "";
  if (now - t < 7 * 86_400_000) return relativeTime(iso, now);
  return new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

/** PURE. Why an output is stale, in words ("fees.xlsx changed"; "fees.xlsx and 1 more changed"). */
export function staleReason(o: Pick<OutputRow, "stale" | "sources">): string {
  if (!o.stale) return "";
  const changed = o.sources.filter((s) => s.changed).map((s) => s.name);
  const removed = o.sources.filter((s) => s.removed).map((s) => s.name);
  const part = (names: string[], verb: string) =>
    names.length ? `${names.length > 1 ? `${names[0]} and ${plural(names.length - 1, "other")}` : names[0]} ${verb}` : "";
  return [part(changed, "changed"), part(removed, "was removed")].filter(Boolean).join("; ") + " since this was built";
}

/** PURE. The line under the Outputs heading. */
export function outputsSummary(r: Pick<OutputsResponse, "count" | "stale">): string {
  if (!r.count) return "";
  const stale = r.stale ? `${r.stale} out of date` : "all up to date";
  return `${plural(r.count, "file")} built · ${stale}`;
}

/** PURE. Newest first, stale ones do not jump the queue (a person looks for the file by date). */
export function sortOutputs(rows: OutputRow[]): OutputRow[] {
  return [...rows].sort((a, b) => Date.parse(b.built_at ?? "") - Date.parse(a.built_at ?? "") || a.file.localeCompare(b.file));
}

// ---- the path: sample, project, what will be filled, create -------------------------------------

/** PURE. A later look-up laid over an earlier one: what was already looked at stays. */
export function mergeLook(a: LookUp | null, b: LookUp): LookUp {
  if (!a || a.version !== b.version) return b;
  const had = new Map(a.parts.map((p) => [p.id, p]));
  return { ...b, parts: b.parts.map((p) => (p.status === "later" ? (had.get(p.id) ?? p) : p)) };
}

export function groupParts(parts: SamplePart[]): Record<SamplePart["status"], SamplePart[]> {
  const g: Record<SamplePart["status"], SamplePart[]> = { found: [], none: [], skipped: [], later: [] };
  for (const p of parts) g[p.status].push(p);
  return g;
}

/** PURE. What the look-up found, counting only the parts it looked at. Empty when it looked at none. */
export function lookSummary(l: LookUp): string {
  const g = groupParts(l.parts);
  const n = g.found.length + g.none.length;
  return n ? `Found passages to use for ${g.found.length} of ${plural(n, "part")}${g.later.length ? " so far" : ""}.` : "";
}

/** PURE. The file made from a sample since a request was sent (the engine's dates are whole seconds). */
export function madeFrom(rows: OutputRow[], sent: { template: string; at: number } | null): OutputRow | null {
  if (!sent) return null;
  const from = Math.floor(sent.at / 1000) * 1000;
  return rows.find((o) => o.template === sent.template && Date.parse(o.built_at ?? "") >= from) ?? null;
}

/** PURE. Why the job could not be handed over, in the page's own words, by the launcher's reason. */
export function handOverFailure(r: { reason: string | null; message: string }, app: string): string {
  const then = `Copy the request instead and paste it into ${app}.`;
  switch (r.reason) {
    case "program_not_found":
    case "program_not_a_file":
    case "program_not_executable":
    case "program_is_not_the_agent":
      return `CanonGraph could not start ${app} from where it was found. Installing it again usually fixes that. ${then}`;
    case "terminal_unavailable":
      return `${app} runs in Terminal, and Terminal could not be opened. ${then}`;
    case "unsupported_platform":
      return `CanonGraph can only open ${app} for you on a Mac. ${then}`;
    case "prompt_too_large":
      return `The request is too long to hand over. ${then}`;
    default:
      return `CanonGraph could not open ${app}. ${then}`;
  }
}
