// u1: the content-free usage log (engine: canongraph/usage_log.py). One fire-and-forget event for a
// thing only the page knows: a screen opened, or a person action. The event is a KIND from a fixed
// list and nothing else (no title, name, query, path or id). A failure is ignored and shows nothing.
// Never call this for a background refresh or polling.
import { transport } from "./transport";
import { call } from "./api";

export const SCREEN_EVENTS = [
  "overview", "findings", "briefing", "ask", "activity", "library", "calls", "templates", "panels",
  "projects", "graph", "conflicts", "schema", "settings",
] as const;

export type UsageKind =
  | `screen_${(typeof SCREEN_EVENTS)[number]}`
  | "recording_started"
  | "recording_finished"
  | "import_started"
  | "output_built"
  | "panel_opened"
  | "conflict_opened"
  | "source_opened"
  | "mark_useful"
  | "mark_wrong";

/** Sent straight through the transport, not `call`: it must not bump the read-cache epoch, retry,
 * or raise the "busy" surface. */
export function usageEvent(kind: UsageKind): void {
  try {
    void transport()
      .invoke("cg_call", { path: "/api/v1/usage_event", body: { kind } })
      .catch(() => {});
  } catch {
    /* a usage count never shows an error */
  }
}

/** The plain line about the log, shown under About. Kept true by tests/u1-usage-log-page.test.ts. */
export const USAGE_LOG_NOTICE =
  "A usage log on this Mac counts which screens and tools were used, how long they took, whether they failed, the rough size of the reply, and a number that stands for the project. " +
  "It never holds what you asked or which files, and it stays on this Mac. You can turn it off here.";

export interface UsageSwitch { enabled: boolean; environment_off: boolean }

/** The About switch: reads and sets whether the usage log is on (engine: usage_log.off in the support
 * folder). Changes no project. */
export const usageSwitch = {
  get: () => call<UsageSwitch>("/api/v1/usage_log"),
  set: (enabled: boolean) => call<UsageSwitch>("/api/v1/usage_log", { enabled }),
};
