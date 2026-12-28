// The session log (engine: canongraph/session_log.py): what AI apps did in this project, from the
// project's own file on this Mac. Query text is the person's or the AI app's words and is shown as
// text only. Nothing here is sent anywhere.
import { call } from "./api";
import { formatBytes, plural } from "./format";

export interface SessionRow {
  id: string;
  app: string | null;
  start: number;
  end: number;
  calls: number;
  documents_read: number;
  written: number;
  title: string;
}
export interface LogStatus { on: boolean; env_off: boolean; bytes: number; calls: number; sessions: number }
export interface SessionList { sessions: SessionRow[]; matches: { id: number; session: string; at: number; tool: string; action: string | null; query: string | null }[]; log: LogStatus }
export interface EntryRow {
  id: number;
  at: number;
  tool: string;
  action: string | null;
  query: string | null;
  returned: [string, string][];
  n_returned: number;
  removed: number;
  written: [string, string][];
  reply_chars: number;
  ms: number;
  ok: string;
}
export interface SessionDetail extends SessionRow { entries: EntryRow[]; names: Record<string, string> }
export interface SavedAnswer { id: number; question: string; asked_at: number; text: string }

export const sessionsApi = {
  list: (q = "", limit = 50) => call<SessionList>(`/api/v1/sessions?limit=${limit}${q.trim() ? `&q=${encodeURIComponent(q.trim())}` : ""}`),
  one: (id: string) => call<SessionDetail>(`/api/v1/sessions/${encodeURIComponent(id)}`),
  answer: (id: number | string) => call<SavedAnswer>(`/api/v1/session-log/answer/${id}`),
  status: () => call<LogStatus>("/api/v1/session-log"),
  switch: (on: boolean) => call<LogStatus>("/api/v1/session-log/switch", { on }),
  clear: () => call<LogStatus & { cleared: number }>("/api/v1/session-log/clear", {}),
};

/** PURE. The app as the person reads it. */
export function appName(app: string | null | undefined): string {
  return app && app.trim() ? app.trim() : "An AI app";
}

/** PURE. "12 calls · 4 documents read · 1 thing written" */
export function countsLine(s: Pick<SessionRow, "calls" | "documents_read" | "written">): string {
  const parts = [plural(s.calls, "call"), `${plural(s.documents_read, "document")} read`];
  if (s.written) parts.push(`${s.written} written`);
  return parts.join(" · ");
}

/** PURE. What the entry did, in words. */
export function entryWords(e: Pick<EntryRow, "tool" | "action">): string {
  const w: Record<string, string> = {
    search: "Searched", read: "Opened", map: "Looked at how things connect", what_changed: "Checked what changed",
    run_script: "Worked out a figure", remember: "Wrote a note", manage: "Used",
  };
  const base = w[e.tool] ?? e.tool;
  return e.tool === "manage" && e.action ? (e.action === "save_answer" ? "Saved an answer" : `Used ${e.action}`) : base;
}

/** PURE. The places an entry named, "lease.md · p.2", with the count of those taken out by forgetting. */
export function placeLine(e: Pick<EntryRow, "returned" | "removed" | "n_returned">, names: Record<string, string>): string {
  const parts = e.returned.map(([d, loc]) => (names[d] ?? d) + (loc ? ` · ${loc}` : ""));
  let line = parts.slice(0, 6).join("; ");
  if (e.n_returned > parts.length) line += ` (+${e.n_returned - parts.length} more)`;
  else if (parts.length > 6) line += ` (+${parts.length - 6} more)`;
  if (e.removed) line += (line ? " " : "") + `(${plural(e.removed, "place")} removed)`;
  return line;
}

/** PURE. A saved answer's id in an entry's written list, else null. */
export function savedAnswerId(w: [string, string]): number | null {
  return w[0] === "saved_answer" && /^\d+$/.test(w[1]) ? Number(w[1]) : null;
}

export const SESSIONS_EMPTY =
  "Nothing recorded yet. When Claude, Codex or another AI app uses this project, what it asked and which documents it read appear here, kept on this Mac.";
export const SESSIONS_OFF = "The record is off for this project. Nothing new is kept until you turn it on in Settings, under Connect your AI.";

/** PURE. The log's size line for Settings. */
export function sizeLine(s: Pick<LogStatus, "bytes" | "calls" | "sessions">): string {
  if (!s.calls) return `Nothing recorded (${formatBytes(s.bytes)} on disk).`;
  return `${plural(s.sessions, "session")}, ${plural(s.calls, "call")}: ${formatBytes(s.bytes)} on this Mac.`;
}
