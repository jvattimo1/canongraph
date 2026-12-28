// How one AI app's connection reads on the connect card: Connected / Needs repair / Not connected.
// The engine reports a `state` and a short `reason` code per client (canongraph/client_repair.py);
// this turns them into plain words. No jargon: "project", never "profile" or "argument".
import type { ConnectRow } from "./types";

export type ClientKind = "connected" | "repair" | "connect" | "unknown";

export interface ClientView {
  kind: ClientKind;
  /** the status line */
  status: string;
  /** why it needs repair, in plain words */
  why: string | null;
  /** the button, or null when there is nothing to press */
  button: "Connect" | "Repair" | null;
}

export const REASON_TEXT: Record<string, string> = {
  pinned_project: "connected to one fixed project, not the one you have open",
  old_command: "connected through an old copy of CanonGraph instead of this app",
  missing_command: "connected to a copy of CanonGraph that is no longer there",
  hand_edited: "set up by hand in a form this app cannot change; remove that entry first",
  unrecognised: "its CanonGraph entry is in a form this app does not recognise",
};

export function clientView(row: ConnectRow | undefined, viaPluginOk = true): ClientView {
  if (!row) return { kind: "unknown", status: "status unknown", why: null, button: null };
  if (row.via_plugin) {
    return { kind: viaPluginOk ? "connected" : "repair", status: viaPluginOk ? "Connected" : "Needs repair", why: null, button: null };
  }
  // Older engines send no `state`: fall back to wired / not wired.
  const state = row.state ?? (row.wired ? "connected" : "not_connected");
  if (state === "connected") return { kind: "connected", status: "Connected", why: null, button: null };
  if (state === "stale") {
    const why = REASON_TEXT[row.reason ?? ""] ?? REASON_TEXT.unrecognised;
    return { kind: "repair", status: "Needs repair", why: why.charAt(0).toUpperCase() + why.slice(1), button: row.reason === "hand_edited" ? null : "Repair" };
  }
  if (state === "unknown") return { kind: "unknown", status: "Could not read its settings", why: "The settings file exists but could not be read, so nothing was changed.", button: null };
  return { kind: "connect", status: "Not connected", why: null, button: "Connect" };
}

/** The status line of an app whose settings hold CanonGraph. The settings alone never prove that a chat
 *  has the tools, so "Connected" is said only once the app has made a call. */
export function useLine(row: ConnectRow | undefined, name: string, now = Date.now()): { used: boolean; text: string } {
  const at = row?.last_used;
  if (!at) return { used: false, text: row?.use_known ? `Added to ${name}, not used in this project yet` : `Added to ${name}` };
  const d = new Date(at * 1000);
  const time = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const day = d.toDateString() === new Date(now).toDateString() ? `today at ${time}` : d.toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" });
  return { used: true, text: `Connected, last used here ${day}` };
}

/** What to ask first. Naming CanonGraph matters: asked only "are you connected?", an app may look at its
 *  online connectors and miss the tools that run on this Mac. */
export const TRY_ASKING = "Use the canongraph tools to tell me what this project is about.";

/** The line shown after a successful connect or repair. */
export function afterWriteNote(clientName: string, written: boolean): string {
  return written
    ? `Done. Quit and reopen ${clientName} to pick it up.`
    : `${clientName} was already set up correctly.`;
}
