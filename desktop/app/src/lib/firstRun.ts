// cg115 (review F3/F4) — what the first run shows and when. PURE.
//
// First window: one thing to do (drop files or try the sample); the other choices sit under "Other
// choices" and are never preselected. After the FIRST cited answer, one quiet card offers to use the
// project from the person's AI tools; it only points at Settings → AI (where the engine
// shows exactly what would be written before it writes anything).

export const CONNECT_CARD_KEY = "cg.connectCardDismissed";

/** Show the "use this with your AI tools" card: an answer with passages is on screen, no AI tool is
 * connected to this Mac yet, the clients were actually read (an unknown state shows nothing), and
 * the person has not said "not now". */
export function showConnectCard(s: { answered: boolean; clientsKnown: boolean; anyWired: boolean; dismissed: boolean }): boolean {
  return s.answered && s.clientsKnown && !s.anyWired && !s.dismissed;
}

export function readDismissed(storage: Pick<Storage, "getItem"> | undefined = safeStorage()): boolean {
  try {
    return storage?.getItem(CONNECT_CARD_KEY) === "1";
  } catch {
    return false;
  }
}

export function writeDismissed(storage: Pick<Storage, "setItem"> | undefined = safeStorage()): void {
  try {
    storage?.setItem(CONNECT_CARD_KEY, "1");
  } catch {
    /* a preference only */
  }
}

function safeStorage(): Storage | undefined {
  try {
    return typeof localStorage === "undefined" ? undefined : localStorage;
  } catch {
    return undefined;
  }
}

export const CONNECT_CARD = {
  title: "Use this project from Claude, Cursor or Codex?",
  body: "They can then answer from these documents and quote them the same way. You see exactly what changes before anything is written.",
  connect: "Connect…",
  later: "Not now",
} as const;
