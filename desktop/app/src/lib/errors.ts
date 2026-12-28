// `cg_call` rejects with "<status>: <body>" — an ENVELOPE, not prose. Parse the status and the
// JSON body and branch on the engine's structural `reason`, never on the human message.

export interface CallError {
  status: number | null;
  body: Record<string, unknown> | null;
  raw: string;
}

export function errorText(e: unknown): string {
  if (e && typeof e === "object" && "message" in e && typeof (e as Error).message === "string") {
    return (e as Error).message;
  }
  return String(e);
}

/** The word Rust's `cg_call` answers with when the person pressed Cancel in the NATIVE confirmation
 * for a destructive route (desktop/src-tauri/src/confirm.rs). Not an error: nothing was sent, so
 * callers put the screen back and say nothing. */
export const CANCELLED = "cancelled";

export function isCancelled(e: unknown): boolean {
  return errorText(e).trim() === CANCELLED;
}

export function parseCallError(e: unknown): CallError {
  const raw = errorText(e);
  const m = /^(\d{3}): ([\s\S]*)$/.exec(raw);
  if (!m) return { status: null, body: null, raw };
  let body: Record<string, unknown> | null = null;
  try {
    const parsed = JSON.parse(m[2]);
    body = parsed && typeof parsed === "object" ? parsed : null;
  } catch {
    body = null;
  }
  return { status: Number(m[1]), body, raw };
}

/** What a person reads when the engine is merely slow. No address, no number of seconds. */
export const BUSY_PLAIN = "CanonGraph is busy with your files right now. It will answer on its own, and nothing is lost.";

/** The shell could not reach the engine at all (it is starting, restarting or still loading). A calm
 * state with an automatic retry, like busy: the person is told nothing about ports or processes. */
export const UNREACHABLE_PLAIN = "CanonGraph is not answering just now. It will try again on its own.";

export function isUnreachable(e: unknown): boolean {
  return /\bsidecar unreachable\b/i.test(errorText(e)) || /error sending request/i.test(errorText(e));
}

/** cg151: text meant for a person never carries an internal address (the engine's route path) or the shell's
 * "within 60s" timing. The busy timeout becomes one calm sentence; any other address becomes
 * "this request". The raw text stays available through `errorText` for diagnostics. */
export function plainText(s: string): string {
  if (/did not answer .* within \d+s/.test(s) || /CanonGraph is busy right now/.test(s)) return BUSY_PLAIN;
  if (/\bsidecar unreachable\b/i.test(s) || /error sending request/i.test(s)) return UNREACHABLE_PLAIN;
  return s
    // cg365: the page framework's own errors are only an address ending in the error's name; keep the
    // name ("each key duplicate"), or the person and the next reader of a screenshot see nothing at all
    .replace(/\bhttps:\/\/svelte\.dev\/e\/([a-z0-9_]+)/gi, (_m, code: string) => `(${code.replace(/_/g, " ")})`)
    // cg158: whole URLs go first, so a route can never be cut out of the middle of one
    // ("http://127.0.0.1:54316/api/v1/x" once became "http://127.0.0.1:54316this request").
    .replace(/\b[a-z][a-z0-9+.-]*:\/\/[^\s"'`)\]]*/gi, "this request")
    .replace(/\/api\/v\d+\/[^\s"'`)\]]*/g, "this request")
    .replace(/\b(?:127\.0\.0\.1|localhost|\[::1\])(?::\d+)?/gi, "this Mac")
    .replace(/\bsidecar\b/gi, "CanonGraph")
    .replace(/\bwithin \d+s\b/g, "in time");
}

/** The engine's human message when it sent one, else the raw error — with internal addresses and
 * timings removed (see `plainText`). */
export function errorMessage(e: unknown): string {
  const { body, raw } = parseCallError(e);
  if (body && typeof body.error === "string") return plainText(body.error);
  return plainText(raw);
}

/** The request was dropped because the person left the screen that asked (see `call`'s `signal`). */
export function isAborted(e: unknown): boolean {
  return !!e && typeof e === "object" && (e as { name?: string }).name === "AbortError";
}

export function errorReason(e: unknown): string | null {
  const { body } = parseCallError(e);
  return body && typeof body.reason === "string" ? body.reason : null;
}

/** Both halves required: a 409 the engine did not label is some other conflict. */
export function memoryInUseFrom(e: unknown): { profile: string | null } | null {
  const { status, body } = parseCallError(e);
  if (status !== 409 || !body || body.reason !== "memory_in_use") return null;
  return { profile: typeof body.profile === "string" ? body.profile : null };
}

/** The engine (or the shell's timeout on it) says it is occupied right now — an import or a
 * projection holds it — not that it is broken: 409 `memory_in_use` / `busy`, 503 `engine_busy`, or the
 * shell's "did not answer <path> within Ns" timeout. Worth waiting and asking again; never worth
 * telling the person to restart the engine. */
export function isEngineBusy(e: unknown): boolean {
  const { status, body, raw } = parseCallError(e);
  if (status === 503) return true;
  if (status === 409 && body && (body.reason === "memory_in_use" || body.busy === true)) return true;
  return /did not answer .* within \d+s/.test(raw) || /CanonGraph is busy/.test(raw);
}

/** cg77: the engine REFUSED because it is occupied (409 `memory_in_use` + `busy`, or 503) — as
 * opposed to a timeout, where the work may still have happened. Only a refusal is safe to send
 * again for a call that changes the memory: the engine answers it before recording anything. */
export function isBusyRefusal(e: unknown): boolean {
  const { status, body } = parseCallError(e);
  if (status === 503) return true;
  return status === 409 && !!body && body.reason === "memory_in_use" && body.busy === true;
}

/** How long to wait before asking again after the `attempt`-th busy answer (0-based): 2 s growing
 * to 10 s. */
export function busyDelayMs(attempt: number): number {
  return Math.min(10_000, 2_000 + attempt * 2_000);
}

export function isAdminForbidden(e: unknown): boolean {
  const { status } = parseCallError(e);
  const msg = errorMessage(e);
  return status === 403 && /admin/i.test(msg);
}

/** Structural ingest refusals, turned into something a person can act on (null = show engine's). */
export function refusalMessage(reason: string | null): string | null {
  switch (reason) {
    case "is_directory":
      return "This is a folder, not a file — CanonGraph could not read what was inside it.";
    case "outside_ingest_roots":
      return "CanonGraph only reads files inside your home folder. Move it there, or set CG_INGEST_ROOTS to include its folder.";
    case "unreadable":
      return "CanonGraph is not allowed to read this file. Check its permissions — or, on macOS, allow CanonGraph in System Settings → Privacy & Security → Files and Folders.";
    case "not_found":
      return "The file is no longer there — it may have been moved or renamed. Add it again from its new place.";
    case "disk_full":
      return "The disk is full, so CanonGraph could not save this. Free some space, then try again.";
    case "unknown_memory":
      return "The project these files were dropped into is no longer there, so nothing was added. Open the project you want and drop them again.";
    case "hidden_path":
      return "Hidden files and anything inside a hidden folder are never read — that is how keys and credentials stay out.";
    default:
      return null;
  }
}
