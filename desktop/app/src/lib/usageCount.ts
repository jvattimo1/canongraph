// The anonymous "app opened" count: only its Settings switch lives in the page. The shell decides
// and sends (desktop/src-tauri/src/usage.rs); the page never sends an event of its own.
import { transport } from "./transport";

export const SWITCH_LABEL = "Send an anonymous count that the app was opened (no documents, no names)";
export const SENT_SENTENCE =
  "Once a day at most, it sends only the app version, your operating system name and major version, and your CPU type, with a random number made on first run. Like any web request, it reaches the counting service with your IP address, which is not used for location.";
export const NO_KEY_SENTENCE = "This build sends no count at all.";
/** The shell could not be asked: nothing is known, so nothing is claimed. */
export const UNKNOWN_SENTENCE = "The app could not check this setting just now. Close and open Settings to try again.";
export const LEAD = "No account is needed. Documents leave this Mac only through features you switch on.";

export interface UsageStatus {
  enabled: boolean;
  /** false in a build with no analytics key: nothing is sent whatever the switch says */
  configured: boolean;
  /** the person has closed the first-launch notice (kept by the shell, next to the switch) */
  notice_seen: boolean;
}

export const NOTICE_TITLE = "An anonymous count that CanonGraph was opened";
export const NOTICE_NO_DATA = "No documents, names or file paths are ever sent.";
export const NOTICE_OFF = "You can switch it off here or any time in Settings.";
export const NOTICE_DONE = "Got it";

export const usage = {
  status: () => transport().invoke<UsageStatus>("cg_usage_status"),
  set: (enabled: boolean) => transport().invoke<UsageStatus>("cg_usage_set", { enabled }),
  /** "Got it": the shell remembers it, then sends the count that waited for it */
  noticeDone: () => transport().invoke<UsageStatus>("cg_usage_notice_done"),
};
