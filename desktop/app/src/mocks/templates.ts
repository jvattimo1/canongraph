// cg70 — the mock engine's template library and outputs (fictional). Stateful, so adding, removing
// and installing samples behave in the browser preview the way they do in the app.
import type { OutputsResponse, TemplateKind, TemplateRow, TemplatesResponse, TemplateStructure } from "../lib/templates";
import * as PIC from "./picture";
import { splitTemplatePaths, suggestName, extOf } from "../lib/templates";

function fail(status: number, body: Record<string, unknown>): never {
  throw new Error(`${status}: ${JSON.stringify(body)}`);
}

const ago = (h: number) => new Date(Date.now() - h * 3600_000).toISOString();

const SAMPLES: TemplateRow[] = [
  { name: "project-update-deck", kind: "pptx", ext: ".pptx", description: "Five-slide project update (fictional): title, status, milestones, risks, budget.", tags: ["deck", "update", "sample"], bytes: 38_400, added_at: ago(1), sample: true },
  { name: "memo-two-page", kind: "docx", ext: ".docx", description: "Two-page memo (fictional): header block, summary, findings, key figures, next steps.", tags: ["memo", "writing", "sample"], bytes: 21_900, added_at: ago(1), sample: true },
  { name: "savings-summary-model", kind: "xlsx", ext: ".xlsx", description: "Small summary model (fictional): inputs, a lines table, formulas.", tags: ["model", "finance", "sample"], bytes: 9_700, added_at: ago(1), sample: true },
];

export const fx = {
  templates: [] as TemplateRow[],
  outputs: [] as OutputsResponse["outputs"],
  seeded: false,
};

export function seed(empty: boolean) {
  if (fx.seeded) return;
  fx.seeded = true;
  if (empty) return;
  fx.templates = ([
    { name: "board-update", kind: "pptx" as TemplateKind, ext: ".pptx", description: "Quarterly board update in the house layout: status, milestones, risks, budget.", tags: ["deck", "board"], bytes: 412_000, added_at: ago(96), sample: false },
    SAMPLES[1],
  ] as TemplateRow[]).map((t) => ({ ...t }));
  if (PIC.on) return;
  fx.outputs = [
    {
      output_id: "o1a2b3c4", file: "board-update-20261021-093012.pptx", template: "board-update", kind: "pptx", built_at: ago(30), citations: 14, stale: true, valid: true, look: false, kept_pictures: 3, kept_charts: 1, exists: true,
      earlier: [{ file: "board-update-20261021-092655.pptx", built_at: ago(30.1), exists: true }, { file: "board-update-20261021-092410.pptx", built_at: ago(30.2), exists: true }, { file: "board-update-20261021-092101.pptx", built_at: ago(30.3), exists: true }],
      sources: [{ doc_id: "IT cost plan v2.pdf", name: "IT cost plan v2.pdf", changed: true, removed: false }, { doc_id: "Advisor review.docx", name: "Advisor review.docx", changed: false, removed: false }, { doc_id: "Q2 board deck.pdf", name: "Q2 board deck.pdf", changed: false, removed: false }],
    },
    {
      output_id: "o5d6e7f8", file: "northwind-memo-20261018-161500.docx", template: "memo-two-page", kind: "docx", built_at: ago(170), citations: 9, stale: false, valid: false, exists: true,
      sources: [{ doc_id: "Advisor review.docx", name: "Advisor review.docx", changed: false, removed: false }],
    },
  ];
}

export function list(): TemplatesResponse {
  const names = SAMPLES.map((s) => s.name);
  return { templates: fx.templates.map((t) => ({ ...t })), count: fx.templates.length, accepts: [".md", ".pptx", ".potx", ".docx", ".dotx", ".xlsx", ".xltx", ".txt", ".text"], samples: { names, installed: fx.templates.filter((t) => names.includes(t.name)).map((t) => t.name) } };
}

export function add(body: Record<string, unknown>): { added: { name: string; kind: string }; fields: string[]; next: string } {
  const path = String(body.path ?? "");
  const { take } = splitTemplatePaths([path]);
  if (!take.length) fail(400, { error: `unsupported template type ${extOf(path) || "(none)"}; use .docx, .dotx, .md, .pptx, .potx, .txt, .xlsx, .xltx` });
  const name = String(body.name || suggestName(path) || "template");
  if (fx.templates.some((t) => t.name === name) && !body.replace) fail(400, { error: `template "${name}" already exists (pass replace=true to overwrite)` });
  const ext = extOf(path);
  const kind: TemplateKind = ext === ".pptx" || ext === ".potx" ? "pptx" : ext === ".docx" || ext === ".dotx" ? "docx" : ext === ".xlsx" || ext === ".xltx" ? "xlsx" : "text";
  fx.templates = [...fx.templates.filter((t) => t.name !== name), { name, kind, ext, description: String(body.description ?? ""), tags: [], bytes: 128_000, added_at: new Date().toISOString(), sample: false }].sort((a, b) => a.name.localeCompare(b.name));
  return { added: { name, kind }, fields: ["title", "summary"], next: `read(doc="@template:${name}") shows its structure` };
}

export function samples(): { installed: string[] } {
  for (const s of SAMPLES) if (!fx.templates.some((t) => t.name === s.name)) fx.templates.push({ ...s, added_at: new Date().toISOString() });
  fx.templates.sort((a, b) => a.name.localeCompare(b.name));
  return { installed: SAMPLES.map((s) => s.name) };
}

export function remove(name: string): { removed: string } {
  if (!fx.templates.some((t) => t.name === name)) fail(404, { error: `no template "${name}"` });
  fx.templates = fx.templates.filter((t) => t.name !== name);
  return { removed: name };
}

export function show(name: string): TemplateStructure {
  const t = fx.templates.find((x) => x.name === name);
  if (!t) fail(404, { error: `no template "${name}"` });
  const base = { name: t.name, kind: t.kind, description: t.description, tags: t.tags };
  if (t.kind === "xlsx") {
    return { ...base, facts: [{ label: "Sheets", value: "2" }], fields: ["period"], groups: [
      { title: "Sheets", count: 2, items: [{ label: "Inputs", detail: "A1:D12: 8 input cells, 0 formulas" }, { label: "Summary", detail: "A1:F20: 0 input cells, 14 formulas" }] },
      { title: "Named ranges", count: 2, items: [{ label: "TotalSavings", detail: "Summary!F18" }, { label: "RunRate", detail: "Inputs!C4" }] },
    ] };
  }
  if (t.kind === "docx") {
    return { ...base, facts: [{ label: "Page size", value: "8.5 x 11.0 in" }], fields: ["recipient", "date", "summary", "findings", "next_steps"], groups: [
      { title: "Headings", count: 4, items: [{ label: "Summary", detail: "Heading 1" }, { label: "Findings", detail: "Heading 1" }, { label: "Key figures", detail: "Heading 1" }, { label: "Next steps", detail: "Heading 1" }] },
      { title: "Styles in use", count: 3, items: [{ label: "Normal", detail: "used 18 times" }, { label: "Heading 1", detail: "used 4 times" }, { label: "List Bullet", detail: "used 6 times" }] },
      { title: "Tables", count: 1, items: [{ label: "Table 0", detail: "4 x 3, header Item, Planned, Actual" }] },
    ] };
  }
  return { ...base, facts: [{ label: "Slide size", value: "13.333 x 7.5 in" }, { label: "Fonts", value: "Aptos Display / Aptos" }, { label: "Slides in the file", value: "5" }], fields: ["project_name", "period", "owner", "status_summary", "milestones", "risks", "item", "planned", "actual"], groups: [
    { title: "Layouts and placeholders", count: 4, items: [{ label: "Title Slide", detail: "Title 1 (CENTER_TITLE), Subtitle 2 (SUBTITLE)" }, { label: "Title and Content", detail: "Title 1 (TITLE), Content Placeholder 2 (OBJECT)" }, { label: "Section Header", detail: "Title 1 (TITLE), Text Placeholder 2 (BODY)" }, { label: "Title Only", detail: "Title 1 (TITLE)" }] },
    { title: "Slides", count: 5, items: [{ label: "1. Title Slide", detail: "Title 1, Subtitle 2" }, { label: "2. Title and Content", detail: "Title 1, Content Placeholder 2" }, { label: "3. Title and Content", detail: "Title 1, Content Placeholder 2" }, { label: "4. Title and Content", detail: "Title 1, Content Placeholder 2" }, { label: "5. Title Only", detail: "Title 1, budget_table" }] },
  ] };
}

export function outputs(): OutputsResponse {
  return { outputs: fx.outputs.map((o) => ({ ...o })), count: fx.outputs.length, stale: fx.outputs.filter((o) => o.stale).length, folder_exists: fx.outputs.length > 0 };
}

export function open(file: string): { opened: string; revealed: boolean } {
  if (!fx.outputs.some((o) => o.file === file || o.earlier?.some((e) => e.file === file))) fail(400, { error: "that is not a file this project built" });
  return { opened: file, revealed: false };
}

/** cg144: a panel exported to a file is an output like any other (so "Open" finds it). */
export function addOutput<T extends { file: string; format?: string; rows?: number }>(x: T): T {
  fx.outputs.unshift({ output_id: `o${fx.outputs.length + 1}`, file: x.file, template: "panel", kind: x.format ?? null, built_at: new Date().toISOString(), citations: x.rows ?? 0, sources: [], stale: false, valid: true, exists: true });
  return x;
}

// ---- the path: the look-up and the request (invented) --------------------------------------------
const P = (id: string, label: string, place: string, status: string, doc?: [string, string]) => ({ id, label, place, status, ...(doc ? { doc: { doc_id: doc[0], name: doc[0], place: doc[1] } } : {}) });

export function lookUp(body: Record<string, unknown>, mode: string | null): unknown {
  const t = fx.templates.find((x) => x.name === body.name);
  if (!t) fail(404, { error: `no template "${String(body.name)}"`, reason: "unknown_template" });
  if (mode === "error") fail(400, { error: "cannot read this template: the file is damaged", reason: "unreadable" });
  const deck = [
    P("s:1", "Quarterly board update", "Slide 1", "skipped"),
    P("s:2", "Programme status", "Slide 2", "found", ["Q2 board deck.pdf", "p.4"]),
    P("s:3", "Milestones and dates", "Slide 3", "found", ["Advisor review.docx", "Plan, para 12"]),
    P("s:4", "Risks and mitigations", "Slide 4", "found", ["Advisor review.docx", "Risks, para 31"]),
    P("s:5", "IT cost against plan", "Slide 5", "found", ["IT cost plan v2.pdf", "p.2 · Run costs"]),
    P("s:6", "Staff retention", "Slide 6", "none"),
    P("s:7", "Site consolidation", "Slide 7", "none"),
    P("s:8", "Agenda", "Slide 8", "skipped"),
  ];
  const many = Array.from({ length: 150 }, (_, i) => P(`f:x${i}`, `Service line ${String.fromCharCode(65 + (i % 26))} cost and its rather long descriptive name ${i + 1}`, `Slide ${1 + Math.floor(i / 6)}`, i % 3 ? "found" : "none", i % 3 ? ["IT cost plan v2 with a very long file name that has to be cut somewhere.pdf", `p.${i}`] : undefined));
  const parts = PIC.on && t.kind === "pptx" ? PIC.PARTS.map((x) => P(...x)) : mode === "many" ? many : t.kind === "pptx" ? deck : [P("f:summary", "Summary", "Summary", "skipped"), P("f:findings", "Hosting findings", "Findings", "found", ["Advisor review.docx", "Findings, para 8"]), P("f:next", "Warranty terms", "Next steps", "none")];
  return { template: t.name, kind: t.kind, version: "mock", project: body.project, parts, more: mode === "many" ? 37 : 0, next: null, sample: t.kind === "pptx", empty: false };
}

export function request(body: Record<string, unknown>): { request: string } {
  return { request: `Make a new deck from my sample ${JSON.stringify(body.name)} with what my CanonGraph project ${JSON.stringify(body.project)} knows.\n\n${body.note ? `MY NOTE: ${JSON.stringify(body.note)}\n\n` : ""}(The app shows the full request here.)` };
}
