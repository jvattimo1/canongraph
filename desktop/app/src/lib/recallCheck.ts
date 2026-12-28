// cg316 — the search check: "can the app find what is in its own documents?" One number per project
// (canongraph/recallcheck.py). It checks facts in tables and headings, with questions made from
// their own labels. It does not measure answers to free questions.

import { call } from "./api";

export interface RecallDoc {
  doc_id: string;
  name: string;
  probes: number;
  found: number;
}

export interface RecallResult {
  at: string;
  fingerprint: string;
  probes: number;
  found: number;
  pct: number | null;
  partial?: boolean;
  by_kind: Record<string, { probes: number; found: number }>;
  by_document: RecallDoc[];
  missed: { doc_id: string; name: string; kind: string; locator: string }[];
}

export interface RecallStatus {
  result: RecallResult | null;
  line: string | null;
  warning: boolean;
  stale: boolean;
  running: boolean;
  note: string;
  advice: string;
}

export const recallApi = {
  get: () => call<RecallStatus>("/api/v1/recall_check"),
  run: () => call<{ started: boolean; running?: boolean }>("/api/v1/recall_check", {}),
};

export const RECALL_NOTE =
  "This checks facts in tables and headings, with questions made from their own labels. It does not measure answers to free questions.";
export const RECALL_ADVICE = "Some documents may be hard to find. Re-importing them, or importing the original files, usually helps.";
export const RECALL_WARN_BELOW = 80;

/** PURE. "Search check: found 56 of 60 facts it looked for (93%)" (+ " on 3 Mar" when a date is known). */
export function recallLine(r: RecallResult | null | undefined): string {
  if (!r) return "";
  if (!r.probes) return "Search check: no facts in tables or headings to look for yet";
  const pct = Math.round((100 * r.found) / r.probes);
  return `Search check: found ${r.found} of ${r.probes} facts it looked for (${pct}%)${r.partial ? ", partial: it ran out of time" : ""}`;
}

/** PURE. Under 80% the line is a warning. */
export function recallWarning(r: RecallResult | null | undefined): boolean {
  return !!r && r.probes > 0 && (100 * r.found) / r.probes < RECALL_WARN_BELOW;
}

/** PURE. The date the check ran, as "3 Mar 2027". */
export function recallDate(at: string | null | undefined): string {
  const d = at ? new Date(at) : null;
  if (!d || Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

/** PURE. The documents with misses, the most first: name, how many of how many. */
export function recallMisses(r: RecallResult | null | undefined): { name: string; found: number; probes: number; missed: number }[] {
  return (r?.by_document ?? [])
    .filter((d) => d.probes > d.found)
    .map((d) => ({ name: d.name, found: d.found, probes: d.probes, missed: d.probes - d.found }))
    .sort((a, b) => b.missed - a.missed || a.name.localeCompare(b.name));
}
