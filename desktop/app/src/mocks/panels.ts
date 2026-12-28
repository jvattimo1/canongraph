// cg137 — the mock engine's panels and proposals (fictional). Stateful, so approving, declining and
// removing behave in the browser preview the way they do in the app.
import type { PanelDisplay, PanelProposal, PanelRow, PanelRun, PanelState, PanelSummary } from "../lib/panels";

function fail(status: number, body: Record<string, unknown>): never {
  throw new Error(`${status}: ${JSON.stringify(body)}`);
}
const ago = (h: number) => new Date(Date.now() - h * 3600_000).toISOString();

interface Def extends Omit<PanelSummary, "display"> {
  display: PanelDisplay;
  rows: PanelRow[];
  problems?: string[];
  truncated?: boolean;
}

const cite = (doc: string, loc: string) => ({ doc_id: doc, locator: loc });
const row = (cells: PanelRow["cells"], c: ReturnType<typeof cite> | null): PanelRow => ({ cells, cite: c });

const RENEWALS: PanelRow[] = [
  row({ vendor: "Harbor Freight Co", renews: "2027-03-01", value: 120000 }, cite("Harbor contract.pdf", "p. 4")),
  row({ vendor: "Beacon Logistics", renews: "2026-12-15", value: 48500 }, cite("Beacon master agreement.docx", "section 9")),
  row({ vendor: "Crestline Supply", renews: "2027-01-31", value: 9800.5 }, null),
];

function base(name: string, title: string, display: PanelDisplay, rows: PanelRow[], state: PanelState = "fresh", extra: Partial<Def> = {}): Def {
  return { name, title, description: "", version: 1, state, recipe: `${name}-script`, display, saved_at: ago(30), last_run_at: ago(2), rows, ...extra };
}

export const fx = { seeded: false, panels: [] as Def[], proposals: [] as PanelProposal[], nextId: 100 };

export function seed(empty: boolean) {
  if (fx.seeded) return;
  fx.seeded = true;
  if (empty) return;
  fx.panels = [
    base("renewals", "Contract renewals", { type: "table", options: { columns: [{ key: "vendor", label: "Vendor" }, { key: "renews", label: "Renews", format: "date" }, { key: "value", label: "Annual value", format: "currency" }] } }, RENEWALS, "stale"),
    base("spend", "Spend by vendor", { type: "chart", options: { kind: "bar", x: "vendor", y: ["value"], format: "currency" } }, RENEWALS),
    base("headcount", "Open roles", { type: "number", options: { value: "n", label: "Open roles" } }, [row({ n: 14 }, cite("Hiring plan.xlsx", "Sheet1!B2"))], "unrun"),
    base("risks", "Open diligence questions", { type: "checklist", options: { label: "q", done: "done" } }, [row({ q: "Confirm customer concentration", done: true }, cite("Advisor review.docx", "p. 2")), row({ q: "Reconcile FY24 revenue", done: false }, null)]),
    base("milestones", "Milestones", { type: "timeline", options: { date: "day", label: "what" } }, [row({ day: "2027-02-10", what: "Board review" }, null), row({ day: "2026-12-01", what: "Kickoff" }, cite("Plan.pdf", "p. 1"))]),
    base("people", "Key people", { type: "list", options: { title: "name", detail: "role" } }, [row({ name: "Avery Stone", role: "Finance lead" }, cite("Org chart.pdf", "p. 1"))], "recipe_removed", { problems: ['the recipe "people-script" is no longer saved, so this panel has nothing to show. Save the recipe again, or remove the panel.'] }),
  ];
  fx.proposals = [
    {
      id: 41, name: "margin-trend", title: "Margin by quarter", description: "Gross margin per quarter.", proposed_by: "assistant", proposed_at: ago(1), replaces_existing: false, withheld: false,
      display: { type: "chart", options: { kind: "line", x: "q", y: ["margin"], format: "percent" } }, shows: "a line chart of margin by q", runs: 'the saved script "margin-by-quarter"', recipe: "margin-by-quarter",
    },
  ];
}

const summary = (d: Def): PanelSummary => {
  const { rows: _r, problems: _p, truncated: _t, ...s } = d;
  return s;
};

export function list() {
  return { count: fx.panels.length, panels: fx.panels.map(summary) };
}

export function show(name: string) {
  const d = fx.panels.find((p) => p.name === name);
  if (!d) fail(404, { error: `no panel "${name}"` });
  return { ...summary(d), versions: [{ version: d.version, at: d.saved_at, actor: "assistant" }] };
}

function runOf(d: { name: string; title: string; display: PanelDisplay; state: PanelState; rows: PanelRow[]; problems?: string[]; truncated?: boolean }): PanelRun {
  const bad = d.problems && d.problems.length;
  return { name: d.name, title: d.title, display: d.display, rows: bad ? [] : d.rows, citations: [], state: d.state, ran_at: new Date().toISOString(), truncated: !!d.truncated, uncited_rows: bad ? 0 : d.rows.filter((r) => !r.cite).length, problems: d.problems ?? [] };
}

export function run(name: string): PanelRun {
  const d = fx.panels.find((p) => p.name === name);
  if (!d) fail(404, { error: `no panel "${name}"` });
  if (d.state === "stale" || d.state === "unrun") d.state = "fresh";
  return runOf(d);
}

export function remove(name: string) {
  if (!fx.panels.some((p) => p.name === name)) fail(404, { error: `no panel "${name}"` });
  fx.panels = fx.panels.filter((p) => p.name !== name);
  return { removed: name };
}

export function proposals() {
  return { count: fx.proposals.length, proposals: fx.proposals.map((p) => ({ ...p })) };
}

function proposal(id: number) {
  const p = fx.proposals.find((x) => x.id === id);
  if (!p) fail(404, { error: "no such proposal" });
  return p;
}

export function preview(id: number): PanelRun {
  const p = proposal(id);
  const rows = [row({ q: "Q1 2026", margin: 41.2 }, cite("Quarterly pack.pdf", "p. 3")), row({ q: "Q2 2026", margin: 43.8 }, cite("Quarterly pack.pdf", "p. 5")), row({ q: "Q3 2026", margin: 39.5 }, cite("Quarterly pack.pdf", "p. 7"))];
  return runOf({ name: p.name, title: p.title, display: p.display as PanelDisplay, state: "fresh", rows });
}

export function approve(id: number) {
  const p = proposal(id);
  const rows = preview(id).rows;
  fx.proposals = fx.proposals.filter((x) => x.id !== id);
  const d = base(p.name, p.title, p.display as PanelDisplay, rows, "fresh", { description: p.description });
  fx.panels = [...fx.panels.filter((x) => x.name !== p.name), d];
  return { approved: p.name, version: 1 };
}

export function decline(id: number) {
  const p = proposal(id);
  fx.proposals = fx.proposals.filter((x) => x.id !== id);
  return { declined: p.name };
}

/** cg144: the mock "Send to" (fictional): the same refusals the engine makes, a file name otherwise. */
export function exportTo(name: string, format: string) {
  const d = fx.panels.find((p) => p.name === name);
  if (!d) fail(404, { error: `no panel "${name}"` });
  if (format !== "xlsx" && format !== "csv") fail(400, { error: "the format must be one of xlsx, csv" });
  const r = runOf(d);
  if (r.problems.length) fail(400, { error: `Nothing was exported: ${r.problems.join(" ")}` });
  const file = `${name}-20261117-101500.${format}`;
  return { file, output: `/outputs/${file}`, format, rows: r.rows.length, truncated: r.truncated, state: r.state };
}
