// What the memory has done for you (engine: canongraph/usage.py). Counted on this Mac only.
import { call } from "./api";

export interface UsageDay { day: string; questions: number; tokens: number }
export interface Usage {
  days: number;
  questions: number;
  tools: Record<string, number>;
  response_ms: { typical: number; slowest: number } | null;
  tokens_sent: number;
  tokens_saved: number;
  repeats_answered: number;
  answers_kept: number;
  coverage: { documents: number; notes: number };
  trend: UsageDay[];
}

export const usageApi = { get: (days = 30) => call<Usage>(`/api/v1/usage?days=${days}`) };

/** PURE. 1,240 / 12k / 1.2M */
export function compact(n: number): string {
  if (n >= 1e6) return `${(n / 1e6).toFixed(1)}M`;
  if (n >= 1e4) return `${Math.round(n / 1e3)}k`;
  return n.toLocaleString("en-US");
}

/** PURE. A response time as a person reads it. */
export function msText(ms: number | null | undefined): string {
  if (ms == null) return "—";
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
}

/** PURE. One bar per day, 0 to 100, tallest day at 100; an idle stretch stays flat. */
export function trendBars(days: UsageDay[]): number[] {
  const top = Math.max(0, ...days.map((d) => d.questions));
  return days.map((d) => (top ? Math.round((d.questions / top) * 100) : 0));
}

/** PURE. Saved tokens are shown only once something was answered from the cache. */
export function savedText(u: Pick<Usage, "tokens_saved" | "repeats_answered">): string {
  if (!u.repeats_answered) return "Nothing yet";
  return `about ${compact(u.tokens_saved)}`;
}

/** PURE. What the card says before any agent has asked this memory anything. */
export function usageEmptyText(u: Pick<Usage, "coverage">): string {
  const n = u.coverage.documents;
  const docs = n === 1 ? "1 document" : `${compact(n)} documents`;
  return `No questions in the last 30 days. Tokens saved and response times appear here once Claude or another agent asks this project something. ${docs} covered.`;
}

/** What each tool is called to a person. Only the tools the engine counts today; anything else is
 * shown under its own name rather than guessed. */
const TOOL_WORDS: Record<string, [one: string, many: string]> = {
  search: ["searched once", "searched {n} times"],
  answer: ["asked for a written answer once", "asked for a written answer {n} times"],
  read: ["opened a page or document once", "opened a page or document {n} times"],
  map: ["looked at how things connect once", "looked at how things connect {n} times"],
  what_changed: ["checked what changed once", "checked what changed {n} times"],
  run_script: ["worked out a figure once", "worked out a figure {n} times"],
};

/** PURE. "Searched 12 times · opened a page or document 5 times", most used first; "" when nothing was used. */
export function toolLine(tools: Record<string, number> | null | undefined): string {
  const rows = Object.entries(tools ?? {}).filter(([, n]) => n > 0).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  if (!rows.length) return "";
  const parts = rows.map(([name, n]) => {
    const w = TOOL_WORDS[name];
    return (w ? (n === 1 ? w[0] : w[1].replace("{n}", compact(n))) : `${name} ${compact(n)} ${n === 1 ? "time" : "times"}`);
  });
  const line = parts.join(" · ");
  return line.charAt(0).toUpperCase() + line.slice(1);
}

/** PURE. What the memory handed back to the AI tools asking it (the engine counts searches and
 * written answers only, so that is all this claims). */
export function sentText(u: Pick<Usage, "tokens_sent" | "questions">): string {
  if (!u.questions) return "";
  const n = u.questions === 1 ? "1 search or answer" : `${compact(u.questions)} searches and answers`;
  return `Sent to your AI tools: about ${compact(u.tokens_sent)} tokens of replies, across ${n}.`;
}
