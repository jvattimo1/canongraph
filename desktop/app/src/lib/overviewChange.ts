// cg309 — "Change this page": the person says in a sentence what the Overview should show and the
// project's Reading provider drafts a proposal (the same approval card an AI app's proposal gets, marked
// "Drafted from your request"). Nothing changes until the person approves it. The page checks what it can
// before it sends anything; the engine checks the rest and answers in one sentence.
//
// What the engine sends to the provider (canongraph/overview/request.py): this sentence, the page's outline
// (tab and block titles, kinds, ids, hidden or yours) and fixed wording. No fact, figure, row, note,
// question or document is read into it.

export const CHANGE_LABEL = "Change this page";
export const CHANGE_QUESTION = "What should this page show?";
export const CHANGE_SEND = "Draft the change";
export const CHANGE_WAITING = "Drafting a change from your request…";
export const CHANGE_EXAMPLES = [
  "Add a tab for carriers with a table of carriers and their products",
  "Put the timeline first",
  "Hide Locations",
];
export const CHANGE_MAX = 500;
export const CHANGE_DONE = "Drafted. Review the card above the page: nothing changes until you approve it.";
export const CHANGE_NEEDS_READING = "Turn on Reading for this project to change the page by asking. Nothing was sent.";
export const CHANGE_EMPTY = "Write what the page should show, in a sentence.";

/** PURE. cg311: who receives what, said beside the box BEFORE anything is sent, from the provider's label. */
export function changeDisclosure(to: { id: string; label: string } | undefined | null): string {
  if (!to) return CHANGE_NEEDS_READING;
  const what = "Your sentence and what this page holds (titles, facts, document and people's names, call next steps and your timeline, hidden parts too)";  // cg314
  if (to.id === "local") return `${what} are read by the model on this Mac. Nothing leaves this Mac.`;
  if (to.id === "command") return `${what} are sent to your own command. Nothing changes until you approve.`;
  return `${what} are sent to ${to.label}. Nothing changes until you approve.`;
}

/** PURE. The one sentence that says why nothing can be sent, or null when it may be. The engine checks the
 * rest (the provider is ready, Reading is agreed, today's limit) and answers in one sentence of its own. */
export function changeBlocked(text: string, reading: "on" | "off" | "sample" | undefined): string | null {
  const t = text.replace(/\s+/g, " ").trim();
  if (!t) return CHANGE_EMPTY;
  if (t.length > CHANGE_MAX) return `Keep it to ${CHANGE_MAX} characters; this one has ${t.length.toLocaleString("en-US")}. Shorten it.`;
  if (reading !== "on") return CHANGE_NEEDS_READING;
  return null;
}

export interface ChangeBox {
  open: boolean;
  text: string;
  /** cg313: the box's disclosure is on screen, waiting for Continue or Cancel; nothing has been sent */
  agreeing: boolean;
  state: "idle" | "working";
  error: string | null;
}

export const emptyChange = (): ChangeBox => ({ open: false, text: "", agreeing: false, state: "idle", error: null });

/** cg313: the engine's answer to "Change this page" (step one and step two have the same shape) */
export interface ChangeAnswer {
  token?: string;
  state: "waiting" | "done" | "refused" | "cancelled";
  proposal?: { id: string; summary: string; ops: number };
  error?: string;
}
export const CHANGE_POLL_MS = 2000;
export const CHANGE_POLL_MAX = 300;                  // 10 minutes of asking, then the box says so
export const CHANGE_TOO_LONG = "This is taking longer than expected. Cancel it and try again in a moment. Nothing was changed.";
export const CHANGE_FAILED = "The request could not be completed just now. Nothing was changed. Try again in a moment.";
export const changeSleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

export const CHANGE_CONTINUE = "Continue";
export const CHANGE_AGREE_CANCEL = "Cancel";
