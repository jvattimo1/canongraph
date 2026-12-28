// Mock of the memory's source-authority order (canongraph/conflicts/authority.py) — Graph 2.0 K1.
// The default for a data room; a person's order (and material gap) wins; `reset` goes back.
import type { SourceAuthoritySetting } from "../lib/types";

type Fail = (status: number, body: Record<string, unknown>) => never;

const CLASSES = [
  ["audited_accounts", "Audited accounts / annual report"], ["management_accounts", "Management accounts"],
  ["board_pack", "Board pack"], ["dd_report", "Due-diligence report"], ["financial_model", "Financial model / forecast"],
  ["hr_records", "HR records / census / org chart"], ["contract", "Contract / legal agreement"], ["ic_memo", "IC memo / decision"],
  ["email", "Email"], ["meeting_notes", "Meeting notes / transcript"], ["crm_export", "CRM / pipeline export"],
  ["teaser", "Teaser / CIM"], ["deck", "Deck / marketing"],
].map(([key, label]) => ({ key, label }));
const DEFAULTS = {
  data_room: ["audited_accounts", "management_accounts", "board_pack", "dd_report", "financial_model", "hr_records", "crm_export", "deck", "email", "meeting_notes"],
  deal_flow: ["ic_memo", "email", "meeting_notes", "crm_export", "teaser"],
};
const M: { order: string[] | null; gap: number; at: string | null } = { order: null, gap: 0.05, at: null };

export function view(): SourceAuthoritySetting {
  const order = M.order ?? DEFAULTS.data_room;
  const label = (k: string) => CLASSES.find((c) => c.key === k)?.label ?? k;
  return {
    order: [...order], ranked: order.map((k) => ({ key: k, label: label(k) })), classes: CLASSES.map((c) => ({ ...c })),
    material_gap: M.order ? M.gap : 0.05, basis: M.order ? "user" : "default", kind: "data_room", defaults: DEFAULTS,
    ...(M.order ? { set_by: "joe", set_at: M.at } : {}),
  };
}

export function route(fail: Fail, body: Record<string, unknown> | undefined): SourceAuthoritySetting {
  if (!body) return view();
  if (body.reset) {
    M.order = null;
    M.gap = 0.05;
    return view();
  }
  const order = body.order;
  if (!Array.isArray(order) || new Set(order).size !== order.length || order.some((k) => !CLASSES.some((c) => c.key === k)))
    fail(400, { error: "source_authority_set payload.order must list distinct source classes" });
  const g = body.material_gap;
  if (g != null && (typeof g !== "number" || g < 0 || g > 1)) fail(400, { error: "material_gap must be a fraction 0..1 or null" });
  M.order = order as string[];
  M.gap = (g as number | null) ?? 0.05;
  M.at = new Date().toISOString();
  return view();
}
