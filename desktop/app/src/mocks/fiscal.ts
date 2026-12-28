// Mock of the memory's fiscal-year start (canongraph/docdates/fiscal.py). The inferred start comes
// from a fixture document; a person's setting overrides it and `null` clears it. Fictional throughout.
import type { FiscalYearSetting } from "../lib/types";

type Fail = (status: number, body: Record<string, unknown>) => never;

const INFERRED = { start_month: 4, doc_id: "Northwind CIM 2026.pdf", document: "Northwind CIM 2026.pdf", evidence: "fiscal year ending 31 March" };
const M: { user: number | null; at: string | null } = { user: null, at: null };

export function view(): FiscalYearSetting {
  if (M.user != null) return { start_month: M.user, basis: "user", inferred: { ...INFERRED }, set_by: "joe", set_at: M.at };
  return { start_month: INFERRED.start_month, basis: "inferred", inferred: { ...INFERRED } };
}

export function route(fail: Fail, body: Record<string, unknown> | undefined): FiscalYearSetting {
  if (!body) return view();
  if (!("start_month" in body)) fail(400, { error: "'start_month' (1..12, or null for automatic) is required" });
  const v = body.start_month;
  if (v !== null && (typeof v !== "number" || !Number.isInteger(v) || v < 1 || v > 12)) fail(400, { error: "start_month must be 1..12 or null (automatic)" });
  M.user = v as number | null;
  M.at = v === null ? null : new Date().toISOString();
  return view();
}
