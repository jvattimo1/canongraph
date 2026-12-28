// cg27 — the memory's fiscal-year start: the pure helpers behind Settings → Project → Fiscal year.
// The engine owns the rule (canongraph/docdates/parse.py FISCAL RULE): a single-year label names
// the fiscal year by the calendar year it ENDS in — with an April start FY2026 is Apr 2025 – Mar
// 2026, and Q1 is its first three months.
import type { FiscalYearSetting } from "./types";

export const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
  "September", "October", "November", "December"];
const ABBR = MONTHS.map((m) => m.slice(0, 3));

/** The select's options: January reads as the calendar year. */
export function monthOptions(): { value: number; label: string }[] {
  return MONTHS.map((m, i) => ({ value: i + 1, label: i === 0 ? "Calendar year (January)" : m }));
}

export function monthName(n: number | null | undefined): string {
  return n && n >= 1 && n <= 12 ? MONTHS[n - 1] : MONTHS[0];
}

/** "FY2026 = Apr 2025 – Mar 2026" — what a label means under `start` (1 = the calendar year). */
export function fyExample(start: number, year = 2026): string {
  if (!start || start === 1) return `FY${year} = Jan – Dec ${year}`;
  const endMonth = start - 1;
  return `FY${year} = ${ABBR[start - 1]} ${year - 1} – ${ABBR[endMonth - 1]} ${year}`;
}

/** Where the setting in force came from, in one line. */
export function sourceLine(s: FiscalYearSetting | null | undefined): string {
  if (!s) return "";
  const inf = s.inferred;
  const quote = inf?.evidence ? `'${inf.evidence}'` : "";
  if (s.basis === "user") {
    const by = s.set_by ? ` by ${s.set_by}` : " by you";
    if (inf && inf.start_month !== s.start_month) {
      return `Set${by}. Your documents suggest ${monthName(inf.start_month)}${quote ? ` (${quote})` : ""}.`;
    }
    return `Set${by}.`;
  }
  if (s.basis === "inferred" && inf) {
    return `Inferred from a document: ${quote || "its stated fiscal year"} — ${inf.document}`;
  }
  return "Nothing in this project states a fiscal year, so FY labels are read as calendar years.";
}

/** Other starts the documents state, when they disagree ("July in 1 document"). */
export function disagreement(s: FiscalYearSetting | null | undefined): string {
  const others = (s?.candidates ?? []).filter((c) => c.start_month !== s!.start_month);
  if (!others.length) return "";
  return "Other documents say " + others.map((c) => `${monthName(c.start_month)} (${c.documents} document${c.documents === 1 ? "" : "s"})`).join(", ") + ".";
}

/** A person's setting can be cleared back to automatic. */
export function canReset(s: FiscalYearSetting | null | undefined): boolean {
  return s?.basis === "user";
}
