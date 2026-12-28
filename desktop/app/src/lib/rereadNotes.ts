// cg332: what re-reading noted about a document, in the words the details of a document and the Settings line use.
import type { RereadNote } from "./api";

export const FIELD_WORDS: Record<string, string> = {
  kind: "Kind", about: "About", period: "Period", status: "Status", purpose: "Purpose",
};

/** "3 documents are affected" / "1 document is affected" / "No document is affected yet". */
export function affectedLine(n: number): string {
  if (n <= 0) return "No document is affected yet.";
  return `${n} ${n === 1 ? "document is" : "documents are"} affected`;
}

export const SWITCH_LABEL = "Let what re-reading learns about a document change how it is used once it has proved right";
export const SWITCH_HINT =
  "A note counts only after the app's own checks: the same value from two readings, nothing you decided, " +
  "and a good record for that kind of note. A template or a draft is not chosen as a key document while another " +
  "document covers the same ground (it stays searchable); a document about another company is set aside from the " +
  "facts on the Overview; a kind or period fills in what the rules did not find. Off: every note is only shown.";

/** The line under an earned note: "because re-reading found it is a template (seen in 3 passes)", then what it changes. */
export function becauseLine(n: RereadNote): string {
  return n.applied && n.because && n.effect ? `${n.because}: ${n.effect}` : "";
}

/** Why a note has not earned yet, in one short sentence (the first unmet check). */
export function notYetLine(n: RereadNote): string {
  return n.earned ? "" : (n.missing[0] ?? "");
}
