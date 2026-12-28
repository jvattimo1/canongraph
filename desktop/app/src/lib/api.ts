// The one typed API module. Every engine request goes through `call`, the same single chokepoint
// the old desktop/ui/app.js `CG.call` was:
//
//   * `path` MUST start with "/api/v1/". This check is ADVISORY — the real enforcement is Rust's
//     `resolve_api_url`, which validates the normalized URL. It exists for a clearer typo message.
//   * `cg_call` takes `{path}` for a GET and `{path, body}` for a POST: Rust picks the method from
//     the presence of a body. There is no `method` argument on the wire.
//   * A 409 `reason: "memory_in_use"` is detected HERE, so any module that never heard of that state
//     still raises the "memory is open somewhere else" surface — EXCEPT while a memory switch is in
//     flight, where a 409 describes the TARGET memory and the switch reports it inline instead.

import { busyDelayMs, isBusyRefusal, memoryInUseFrom } from "./errors";
import { transport } from "./transport";
import type {
  AnswerResponse,
  Changes,
  ExtractionStatus,
  MigrateStatus,
  SchemaApplyResult,
  SchemaHistoryEntry,
  SchemaOp,
  SchemaPreview,
  SchemaView,
  AgentRow,
  ClientRow,
  DocumentText,
  DocumentsResponse,
  EngineStatus,
  EntityDossier,
  EntitySection,
  EntitySectionPage,
  Expansion,
  IngestResult,
  ImportSnapshot,
  MemoryStatus,
  NeighborsResponse,
  ProfilesResponse,
  ProposalsResponse,
  RemovalPreview,
  ResolveResponse,
  SearchResponse,
  Template,
  Topology,
  ViewData,
  RebuildGraph,
} from "./types";

type BusyHook = (busy: { profile: string | null }) => void;

const hooks: {
  onMemoryBusy: BusyHook | null;
  isSwitching: () => boolean;
  onBusyWait: ((waiting: boolean) => void) | null;
  sleep: (ms: number) => Promise<void>;
} = {
  onMemoryBusy: null,
  isSwitching: () => false,
  onBusyWait: null,
  sleep: (ms) => new Promise((r) => setTimeout(r, ms)),
};

export function configureCall(opts: {
  onMemoryBusy?: BusyHook;
  isSwitching?: () => boolean;
  /** cg77: called with true while a busy refusal is being waited out, false when it ends */
  onBusyWait?: (waiting: boolean) => void;
  /** tests: how a pause between busy retries is made */
  sleep?: (ms: number) => Promise<void>;
}) {
  if (opts.onMemoryBusy) hooks.onMemoryBusy = opts.onMemoryBusy;
  if (opts.isSwitching) hooks.isSwitching = opts.isSwitching;
  if (opts.onBusyWait) hooks.onBusyWait = opts.onBusyWait;
  if (opts.sleep) hooks.sleep = opts.sleep;
}

/** cg77: the actions that change the memory and answer a BUSY REFUSAL (409 `memory_in_use` +
 * `busy`) before recording anything — alias, redact, forget, retract, undo, restore, accept, a
 * schema change, prune. A refusal is sent again calmly (2 s growing to 10 s, 5 times) instead of
 * surfacing as "engine stuck". A timeout is NEVER retried for these: the work may have happened. */
const BUSY_RETRY_WRITES: RegExp[] = [
  /^\/api\/v1\/redact$/,
  /^\/api\/v1\/documents\/[^/]+\/forget$/,
  /^\/api\/v1\/facts\/(retract|merge|alias|confirm|distrust)$/,
  /^\/api\/v1\/activity\/undo$/,
  /^\/api\/v1\/proposals\/(accept|reject|restore|clear)$/,
  /^\/api\/v1\/conflicts\/(resolve|undo|resolve_batch|undo_batch|resolve_question|check)$/,
  /^\/api\/v1\/schema\/(apply|undo|auto\/undo)$/,
  /^\/api\/v1\/prune(\/commit|\/undo)?$/,
  /^\/api\/v1\/subject\/links\/remove$/,
];
const BUSY_RETRIES = 5;

export function retriesBusyRefusal(path: string): boolean {
  const p = path.split("?")[0];
  return BUSY_RETRY_WRITES.some((re) => re.test(p));
}

/** cg151: one read per (route, parameters) in flight at a time. A second identical GET joins the
 * first instead of asking the engine again (the engine cannot cancel work it already started, so a
 * duplicate is pure extra load). Writes are never joined. */
const flights = new Map<string, Promise<unknown>>();

/** s2: a read begun before a project switch or a successful write must never answer a read made
 * after it, so the join key carries this counter. Bumped on every project switch and every
 * successful write; a read in flight keeps its old key and finishes on its own. */
let epoch = 0;

export function bumpEpoch(): number {
  return ++epoch;
}

export function currentEpoch(): number {
  return epoch;
}

/** Test helper: forget every read in flight. */
export function resetFlights() {
  flights.clear();
}

export interface CallOpts {
  /** When it aborts, THIS caller's promise rejects with an AbortError and its result is dropped.
   * The shared request is not cut (the transport cannot) — other callers still get their answer. */
  signal?: AbortSignal;
}

function abortError(): Error {
  const e = new Error("aborted");
  e.name = "AbortError";
  return e;
}

function withSignal<T>(p: Promise<T>, signal?: AbortSignal): Promise<T> {
  if (!signal) return p;
  if (signal.aborted) return Promise.reject(abortError());
  return new Promise<T>((resolve, reject) => {
    const onAbort = () => reject(abortError());
    signal.addEventListener("abort", onAbort, { once: true });
    p.then(
      (v) => {
        signal.removeEventListener("abort", onAbort);
        resolve(v);
      },
      (e) => {
        signal.removeEventListener("abort", onAbort);
        reject(e);
      },
    );
  });
}

export function call<T = unknown>(path: string, body?: unknown, opts?: CallOpts): Promise<T> {
  if (typeof path !== "string" || !path.startsWith("/api/v1/")) {
    return Promise.reject(new Error(`call: path must start with "/api/v1/" (got ${JSON.stringify(path)})`));
  }
  if (body !== undefined) {
    return withSignal(
      send<T>(path, body).then((v) => {
        bumpEpoch();
        return v;
      }),
      opts?.signal,
    );
  }
  const key = path + "\u0000" + epoch;
  let p = flights.get(key) as Promise<T> | undefined;
  if (!p) {
    p = send<T>(path, undefined).finally(() => {
      if (flights.get(key) === p) flights.delete(key);
    });
    flights.set(key, p);
  }
  return withSignal(p, opts?.signal);
}

/** cg166: right after a launch the engine answers a whole-project read it has not computed yet
 * with `startup: "building"` and `retry_after` (seconds) instead of computing it on the request;
 * it computes them one at a time behind. A read that gets that answer asks again after
 * `retry_after` (1-10 s), for at most STARTUP_WAIT_MS in all; the screen keeps its loading state
 * and NEVER sees the placeholder: when the wait runs out the read fails as "busy", which every
 * screen already treats calmly (lib/calm.ts: keep what it shows or wait, and ask again), so an
 * empty placeholder can never read as "no documents" or "nothing changed". */
export const STARTUP_WAIT_MS = 15 * 60 * 1000;

export function startupRetryMs(v: unknown): number | null {
  if (!v || typeof v !== "object") return null;
  const o = v as { startup?: unknown; retry_after?: unknown };
  if (o.startup !== "building") return null;
  const s = typeof o.retry_after === "number" && isFinite(o.retry_after) ? o.retry_after : 3;
  return Math.min(10, Math.max(1, s)) * 1000;
}

async function send<T>(path: string, body?: unknown): Promise<T> {
  const args: Record<string, unknown> = body === undefined ? { path } : { path, body };
  const again = body !== undefined && retriesBusyRefusal(path);
  let waited = false;
  let startupWaited = 0;
  try {
    for (let attempt = 0; ; attempt++) {
      try {
        const out = await transport().invoke<T>("cg_call", args);
        const ms = body === undefined ? startupRetryMs(out) : null;
        if (ms !== null && startupWaited + ms <= STARTUP_WAIT_MS) {
          startupWaited += ms;
          await hooks.sleep(ms);
          attempt = -1;
          continue;
        }
        if (ms !== null) throw new Error("CanonGraph is busy: this view is still being built");
        return out;
      } catch (e) {
        if (!again || attempt >= BUSY_RETRIES || !isBusyRefusal(e)) throw e;
        if (!waited) {
          waited = true;
          hooks.onBusyWait?.(true);
        }
        await hooks.sleep(busyDelayMs(attempt));
      }
    }
  } catch (e) {
    const busy = hooks.isSwitching() ? null : memoryInUseFrom(e);
    if (busy && hooks.onMemoryBusy) hooks.onMemoryBusy(busy);
    throw e;
  } finally {
    if (waited) hooks.onBusyWait?.(false);
  }
}

const enc = encodeURIComponent;

export interface ProposalQuery {
  status: "pending" | "accepted" | "rejected" | "set_aside" | "all";
  limit: number;
  offset?: number;
  facets?: boolean;
  docId?: string | null;
  kind?: string | null;
  origin?: string | null;
  /** cg34: the person's questions or the curator's doubts (canongraph/curator/queues.py) */
  queue?: "person" | "doubts" | null;
}

/** PURE. The request for one filtered view. Filters go to the ENGINE, which applies them before
 * `limit` — filtering a truncated page client-side would silently hide part of the queue. */
export function proposalsPath(q: ProposalQuery): string {
  const parts = [`status=${q.status}`];
  if (q.facets) parts.push("facets=1");
  parts.push(`limit=${q.limit}`);
  if (q.offset) parts.push(`offset=${q.offset}`);
  if (q.docId) parts.push(`doc_id=${enc(q.docId)}`);
  if (q.kind) parts.push(`kind=${enc(q.kind)}`);
  if (q.origin) parts.push(`origin=${enc(q.origin)}`);
  if (q.queue) parts.push(`queue=${q.queue}`);
  return `/api/v1/proposals?${parts.join("&")}`;
}

export const api = {
  search: (query: string, topK = 10) =>
    call<SearchResponse>("/api/v1/search", { query, top_k: topK, rerank: true }),
  /** Phase 5b: a written answer over the same passages; `answer: null` when no local model. */
  answer: (query: string, topK = 10) => call<AnswerResponse>("/api/v1/answer", { query, top_k: topK }),
  extractionStatus: (docId?: string) =>
    call<ExtractionStatus>("/api/v1/extraction/status" + (docId ? `?doc_id=${enc(docId)}` : "")),
  /** Cheap incremental poll: what changed since event `since` (a huge `since` returns just the head). */
  changes: (since: number) => call<Changes>(`/api/v1/changes?since=${Math.max(0, Math.floor(since))}`),

  documents: (q: { limit?: number; cursor?: string | null; query?: string; status?: string } = {}) => {
    const parts: string[] = [];
    if (q.limit) parts.push(`limit=${q.limit}`);
    if (q.cursor) parts.push(`cursor=${enc(q.cursor)}`);
    if (q.query) parts.push(`query=${enc(q.query)}`);
    if (q.status) parts.push(`status=${enc(q.status)}`);
    return call<DocumentsResponse>("/api/v1/documents" + (parts.length ? "?" + parts.join("&") : ""));
  },
  document: (docId: string, offset = 0, maxChars?: number, signal?: AbortSignal) =>
    call<DocumentText>(
      `/api/v1/document/${enc(docId)}?offset=${Math.max(0, Math.floor(offset))}` +
        (maxChars != null ? `&max_chars=${Math.max(0, Math.floor(maxChars))}` : ""),
      undefined,
      { signal },
    ),
  removalPreview: (docId: string) =>
    call<RemovalPreview>(`/api/v1/documents/${enc(docId)}/removal_preview`),
  forget: (docId: string, cascade = true) =>
    call<Record<string, unknown>>(`/api/v1/documents/${enc(docId)}/forget`, { cascade }),
  /** `memory` (cg189): the project the file belongs to (the engine's `profile`), whatever is active now */
  ingestFile: (path: string, memory?: string | null) => call<IngestResult>("/api/v1/ingest_file", memory ? { path, profile: memory } : { path }),
  /** cg29 — hand the engine a batch of files to read (its own durable queue) */
  importPaths: (paths: string[], memory?: string | null) => call<{ queued: number; refused: number; ids: number[] }>("/api/v1/imports", memory ? { paths, memory } : { paths }),
  /** cg33: `ids` = the engine rows this app is tracking — returned whatever their age (the
   * unfiltered snapshot is the newest 2,000 rows). */
  /** cg189: `memory` = the project whose queue to read (import ids are numbered per project) */
  importStatus: (ids?: number[], memory?: string | null) => {
    const q = [ids && ids.length ? `ids=${ids.join(",")}` : "", memory ? `memory=${encodeURIComponent(memory)}` : ""].filter(Boolean).join("&");
    return call<ImportSnapshot>(q ? `/api/v1/imports?${q}` : "/api/v1/imports");
  },
  retryImports: (ids?: number[], memory?: string | null) => call<{ retried: number }>("/api/v1/imports/retry", { ...(ids ? { ids } : {}), ...(memory ? { memory } : {}) }),
  clearImports: (memory?: string | null) => call<{ cleared: number }>("/api/v1/imports/clear", memory ? { memory } : {}),
  /** pause / resume background extraction (search and imports keep working) */
  pauseExtraction: (paused: boolean) => call<{ paused: boolean }>("/api/v1/extraction/pause", { paused }),
  /** cg165b: read one file again with the bundled reader ("Read it again" on a file read in part) */
  readAgain: (docId: string) =>
    call<{ doc_id: string; extraction: { status: string; reason?: string | null } }>("/api/v1/documents/read_again", { doc_id: docId }),
  requestExtraction: (docId: string, agent: string) =>
    call<Record<string, unknown>>("/api/v1/documents/request_extraction", { doc_id: docId, agent }),
  extractionPrompt: (docId: string | null, mode: string, purpose?: string) => {
    let path = "/api/v1/extraction_prompt?";
    if (mode !== "design_corpus" && docId) path += `doc_id=${enc(docId)}&`;
    path += `mode=${enc(mode)}`;
    const p = (purpose ?? "").trim();
    if ((mode === "design" || mode === "design_corpus") && p) path += `&purpose=${enc(p)}`;
    return call<{ prompt: string; coverage?: Record<string, unknown> }>(path);
  },

  proposals: (q: ProposalQuery) => call<ProposalsResponse>(proposalsPath(q)),
  accept: (proposalId: string, edit?: Record<string, unknown>) =>
    call<ResolveResponse>(
      "/api/v1/proposals/accept",
      edit && Object.keys(edit).length ? { proposal_id: proposalId, edit } : { proposal_id: proposalId },
    ),
  reject: (proposalId: string, reason?: string) =>
    call<ResolveResponse>(
      "/api/v1/proposals/reject",
      reason ? { proposal_id: proposalId, reason } : { proposal_id: proposalId },
    ),
  /** CG 2.4 — re-read every document with the current engine; engine-written facts it no longer
   *  finds are set aside (undoable from Activity). Admin. */
  rebuildGraph: () => call<RebuildGraph>("/api/v1/graph/rebuild", {}),
  rebuildGraphStatus: () => call<RebuildGraph>("/api/v1/graph/rebuild"),

  /** W2: the exact source behind one link in the graph */
  graphEdge: (q: { kind: string; from: string; to: string; rel?: string | null }) =>
    call<import("./types").EdgeInspect>(
      `/api/v1/graph/edge?kind=${enc(q.kind)}&from=${enc(q.from)}&to=${enc(q.to)}${q.rel ? `&rel=${enc(q.rel)}` : ""}`),
  viewdata: (q: { types?: string[]; minDegree?: number; limit?: number; offset?: number } = {}) => {
    const parts: string[] = [];
    // the engine reads ONE comma-separated `types` (a repeated key keeps only the last value)
    if (q.types?.length) parts.push(`types=${q.types.map(enc).join(",")}`);
    if (q.minDegree) parts.push(`min_degree=${q.minDegree}`);
    if (q.limit) parts.push(`limit=${q.limit}`);
    if (q.offset) parts.push(`offset=${q.offset}`);
    return call<ViewData>("/api/v1/viewdata" + (parts.length ? "?" + parts.join("&") : ""));
  },
  entity: (idOrName: string, signal?: AbortSignal) => call<EntityDossier>(`/api/v1/entity/${enc(idOrName)}`, undefined, { signal }),
  /** cg38: the next page of one dossier list (Evidence, Relations, History) */
  entityMore: <T = unknown>(idOrName: string, section: EntitySection, offset: number, limit = 30) =>
    call<EntitySectionPage<T>>(`/api/v1/entity/${enc(idOrName)}?section=${section}&offset=${offset}&limit=${limit}`),
  neighbors: (idOrName: string, hops = 1, limit = 50) =>
    call<NeighborsResponse>(`/api/v1/neighbors/${enc(idOrName)}?hops=${hops}&limit=${limit}`),
  topology: () => call<Topology>("/api/v1/topology"),

  profiles: () => call<ProfilesResponse>("/api/v1/profiles"),
  /** cg249: the sample project (invented data room, facts prepared in advance) */
  sampleInfo: () => call<{ available: boolean; name: string | null; display: string }>("/api/v1/sample"),
  makeSample: () => call<{ name: string; display: string; queued: number; existing: boolean }>("/api/v1/sample", {}),
  createProfile: (name: string, template?: string) =>
    call<Record<string, unknown>>("/api/v1/profiles", template ? { name, template } : { name }),
  /** cg149: the New project form — about, companies, links and fiscal year ride in the same request;
   *  what the engine could not apply comes back as `warnings` (the project exists either way). */
  createProfileWith: (body: import("./newProject").CreateBody) =>
    call<{ created?: string; warnings?: { field: string; message: string }[]; applied?: Record<string, unknown> }>("/api/v1/profiles", body as unknown as Record<string, unknown>),
  useProfile: (name: string) =>
    call<{ active?: string; previous?: string }>("/api/v1/use_profile", { name }),
  renameProfile: (old: string, nw: string) => call<{ renamed: string; to: string }>("/api/v1/profiles/rename", { old, new: nw }),
  /** Without confirm: a preview that deletes nothing ({would_delete, confirm_required, note}). */
  deleteProfile: (name: string, confirm = false) =>
    call<{ would_delete?: string; confirm_required?: boolean; note?: string; deleted?: string; was_active?: boolean }>(
      "/api/v1/profiles/delete",
      confirm ? { name, confirm: true } : { name },
    ),
  /** cg259: archived projects and the running job (read from the small index; no archive is opened) */
  archiveInfo: () => call<{ archived: import("./archive").ArchivedRow[]; job: import("./archive").ArchiveJob | null; archived_calls: number }>("/api/v1/archive"),
  /** Without confirm: what archiving would do (name, size, documents from the engine); nothing changes. */
  archivePreview: (name: string) => call<import("./archive").ArchivePreview>("/api/v1/archive", { name }),
  archiveStart: (name: string) => call<import("./archive").ArchiveJob>("/api/v1/archive", { name, confirm: true }),
  archiveRestore: (id: string) => call<import("./archive").ArchiveJob>("/api/v1/archive/restore", { id }),
  archiveDelete: (id: string, confirm = false) =>
    call<{ would_delete?: string; deleted?: string; name?: string }>("/api/v1/archive/delete", confirm ? { id, confirm: true } : { id }),
  archiveCancel: () => call<{ cancelled: boolean; reason?: string }>("/api/v1/archive/cancel", {}),
  migrateEmbeddings: (target?: string) => call<MigrateStatus>("/api/v1/embeddings/migrate", target ? { target } : {}),
  migrateStatus: () => call<MigrateStatus>("/api/v1/embeddings/migrate/status"),
  templates: () => call<{ templates: Template[] }>("/api/v1/templates"),
  clients: () => call<{ clients: ClientRow[] }>("/api/v1/clients"),
  agents: () => call<{ agents: AgentRow[] }>("/api/v1/agents"),
  memoryStatus: () => call<MemoryStatus>("/api/v1/memory_status"),
};

/** Rust commands that never reach the engine. What comes back is PATH STRINGS — the webview never
 * reads a byte of any file itself. */
export const shell = {
  engineStatus: () => transport().invoke<EngineStatus>("cg_engine_status"),
  restartEngine: () => transport().invoke<EngineStatus>("cg_restart_engine"),
  expandPaths: (paths: string[]) => transport().invoke<Expansion>("cg_expand_paths", { paths }),
  pickFiles: () => transport().invoke<Expansion>("cg_pick_files"),
  /** cg48: a dropped file that arrived as BYTES (a promised Outlook attachment, a browser download):
   * Rust saves it into the app's import area and returns the path the engine can read. */
  stageImport: (name: string, dataB64: string) => transport().invoke<string>("cg_stage_import", { name, dataB64 }),
  /** cg48 fix round (M11): remove a staged copy once its import is done (plaintext outside the
   * memory must not outlive the import). Rust refuses any path that is not a staged copy. */
  unstageImport: (path: string) => transport().invoke<boolean>("cg_unstage_import", { path }),
  /** 2.3: the native FOLDER chooser (several allowed) → each folder validated + walked */
  pickFolder: () => transport().invoke<import("./types").FolderPick>("cg_pick_folder"),
  /** 2.3: validate + walk folders the page already names (dropped on the Import button) */
  scanFolders: (paths: string[], skip?: number) => transport().invoke<import("./types").FolderPick>("cg_scan_folders", skip ? { paths, skip } : { paths }),
  /** In-app updates (src-tauri/src/updater.rs): the feed is fixed at build time; the signature is
   * verified in Rust before anything is installed. `updateInstall` restarts the app on success. */
  updateCheck: () => transport().invoke<import("./types").UpdateStatus>("cg_update_check"),
  updateInstall: () => transport().invoke<void>("cg_update_install"),
  launchAgent: (a: { agent: string; program: string; workingDirectory: string; prompt: string }) =>
    transport().invoke<unknown>("cg_launch_agent", a),
  /** Open Claude Desktop / Codex Desktop on a new chat and copy the prompt. The caller names the
   * agent id and the prompt only; Rust builds the link. */
  openDesktopAgent: (a: { agent: string; prompt: string }) =>
    transport().invoke<import("./types").DesktopOpenResult>("cg_open_desktop_agent", a),
};

// ---- the living schema (Phase 4) ----------------------------------------------------------------
//
// Every verb is two calls: `preview` returns counts, samples, warnings and a fingerprint; `apply`
// sends the SAME op with that fingerprint and answers 409 `code: stale_preview` if the memory moved
// in between — the UI then previews again and shows the new counts before asking a second time.

export const schema = {
  get: () => call<SchemaView>("/api/v1/schema"),
  history: () => call<{ history: SchemaHistoryEntry[] }>("/api/v1/schema/history"),
  preview: (op: SchemaOp, params: Record<string, unknown>) =>
    call<SchemaPreview>("/api/v1/schema/preview", { op, ...params }),
  apply: (op: SchemaOp, params: Record<string, unknown>, fingerprint: string) =>
    call<SchemaApplyResult>("/api/v1/schema/apply", { op, ...params, preview_fingerprint: fingerprint }),
  undo: (changeId: number) => call<SchemaApplyResult>("/api/v1/schema/undo", { change_id: changeId }),
};

// ---- CanonGraph 2.1 — Autopilot ----------------------------------------------------------------
//
// write → show → undo: the engine writes what it is confident about and says so in the activity
// feed; the activity feed and its exact undo.

import type {
  ActivityFeed,
  ActivityUndoResult,
  AutoSchemaActivity,
  AutoSchemaPlan,
  PacksResponse,
  SchemaApplyResult as _SchemaApplyResult,
  TableInfo,
  SheetInfo,
  TableQueryResult,
  TableResult,
} from "./types";

export const autopilot = {
  activity: (since?: number | null, limit = 60) =>
    call<ActivityFeed>(`/api/v1/activity?limit=${limit}` + (since != null ? `&since=${Math.floor(since)}` : "")),
  undo: (groupId: string) => call<ActivityUndoResult>("/api/v1/activity/undo", { group_id: groupId }),
  /** cg80: undo ONE automatic merge of a self-resolve entry (the others stay) */
  undoMerge: (groupId: string, mergeEventId: number) =>
    call<ActivityUndoResult>("/api/v1/activity/undo", { group_id: groupId, merge_event_id: mergeEventId }),
};

export const contextPack = (question: string, maxTokens?: number) =>
  call<import("./types").ContextPackResponse>("/api/v1/context_pack", maxTokens ? { question, format: "markdown", max_tokens: maxTokens } : { question, format: "markdown" });

export const clientsConnect = {
  status: () => call<import("./types").ConnectStatus>("/api/v1/clients/connect"),
  connect: (client: import("./types").ClientId, memory: string) =>
    call<import("./types").ConnectResult>("/api/v1/clients/connect", { client, memory }),
  /** The Claude Code integration: preview what would change, then apply. */
  claudeCodePlan: (action: "install" | "uninstall", memory: string) =>
    call<import("./types").IntegrationPlan>(`/api/v1/integrations/claude-code?action=${action}&memory=${encodeURIComponent(memory)}`),
  claudeCodeApply: (action: "install" | "uninstall", memory: string) =>
    call<import("./types").IntegrationPlan>("/api/v1/integrations/claude-code", { action, memory }),
};

export const insights = {
  gaps: (limit = 25) => call<import("./types").GapsResponse>(`/api/v1/gaps?limit=${limit}`),
  contradictions: (limit = 25) => call<import("./types").ContradictionsResponse>(`/api/v1/contradictions?limit=${limit}`),
};

export const packs = {
  list: () => call<PacksResponse>("/api/v1/schema/packs"),
  set: (pack: string, enabled: boolean) => call<_SchemaApplyResult & { entry?: unknown }>("/api/v1/schema/packs", { pack, enabled }),
  autoActivity: () => call<AutoSchemaActivity>("/api/v1/schema/auto/activity"),
  /** the plan — why each pack is (not) on, and what auto-schema would add next. A READ: any role
   * can see why a pack is suggested; applying one stays an admin POST. */
  plan: () => call<AutoSchemaPlan>("/api/v1/schema/auto"),
  autoUndo: (changeId: number, property?: string) =>
    call<_SchemaApplyResult>("/api/v1/schema/auto/undo", property ? { change_id: changeId, property } : { change_id: changeId }),
};

export const tables = {
  list: (docId?: string | null) => call<{ tables: TableInfo[] }>("/api/v1/tables" + (docId ? `?doc_id=${enc(docId)}` : "")),
  query: (sql: string, limit?: number) => call<TableQueryResult>("/api/v1/tables/query", limit ? { sql, limit } : { sql }),
  ask: (question: string) => call<{ question: string; result: TableResult | null }>("/api/v1/tables/ask", { question }),
  /** CG 3.0: a workbook's sheets (hidden ones flagged, per-sheet read errors) and its tables */
  sheets: (docId: string) => call<{ doc_id: string; sheets: SheetInfo[]; tables: unknown[] }>(`/api/v1/tables/sheets?doc_id=${enc(docId)}`),
};

/** PURE. A quoted SQLite identifier (the table names are engine-made, but quote anyway). */
export function sqlIdent(name: string): string {
  return `"${String(name).replace(/"/g, '""')}"`;
}

// ---- CG 2.3 — edit one fact (the dossier's actions), by entity id --------------------------------
// canongraph/facts_rest.py: each resolves the entity's identity from its current row and calls the
// verb an agent would (retract / merge / alias / confirm) — the same gates, refusals and events.

export const facts = {
  impact: (entityId: string) => call<import("./types").FactImpact>(`/api/v1/facts/impact?entity_id=${enc(entityId)}`),
  retract: (entityId: string) =>
    call<{ retracted: "entity"; entity_id: string; name: string; relationships: number }>("/api/v1/facts/retract", { entity_id: entityId }),
  retractRelationship: (relKey: string, fromId: string, toId: string) =>
    call<{ retracted: "relationship" }>("/api/v1/facts/retract", { rel_key: relKey, from_id: fromId, to_id: toId }),
  merge: (winnerId: string, loserId: string) =>
    call<{ merged: true; winner_id: string; winner: string; loser: string }>("/api/v1/facts/merge", { winner_id: winnerId, loser_id: loserId }),
  alias: (entityId: string, alias: string) =>
    call<{ aliased: true; entity_id: string; alias: string }>("/api/v1/facts/alias", { entity_id: entityId, alias }),
  confirm: (entityId: string, undo = false) =>
    call<{ entity_id: string; confirmed: boolean }>("/api/v1/facts/confirm", undo ? { entity_id: entityId, undo: true } : { entity_id: entityId }),
  /** file merge PROPOSALS for probable duplicates (a person accepts each in Needs you) */
  findDuplicates: (entityType?: string) =>
    call<{ candidates: number; proposed_count: number; deduped: number; not_recommended: number }>("/api/v1/proposals/duplicates", entityType ? { entity_type: entityType } : {}),
  distrust: (entityId: string, undo = false) =>
    call<{ entity_id: string; demoted: boolean; changed: boolean }>("/api/v1/facts/distrust", undo ? { entity_id: entityId, undo: true } : { entity_id: entityId }),
};

// ---- CG 2.3 — take a memory with you (canongraph/portable.py) + Copy diagnostics ----------------

export const portable = {
  /** the whole memory as a `.canongraph` archive in ~/Downloads (any memory, by name) */
  exportArchive: (name?: string) => call<import("./types").ExportResult>("/api/v1/profiles/export", name ? { name } : {}),
  /** what an archive holds and whether this engine can import it — nothing is changed */
  inspect: (path: string) => call<import("./types").ArchiveInfo>(`/api/v1/profiles/import/inspect?path=${enc(path)}`),
  importArchive: (path: string, name?: string) =>
    call<import("./types").ImportResult>("/api/v1/profiles/import", name ? { path, name } : { path }),
  /** the ACTIVE memory as readable JSON or Markdown, with citations */
  exportGraph: (format: "json" | "markdown") => call<import("./types").ExportResult>("/api/v1/export/graph", { format }),
};

export const diagnostics = {
  build: (engineLog: string[], app: Record<string, unknown>) =>
    call<import("./types").DiagnosticsBundle>("/api/v1/diagnostics", { engine_log: engineLog, app }),
};

// ---- cg26 — the memory's subject + its weak links (canongraph/subject_rest.py) --------------------
// Confirming is an ADMIN action (403 otherwise). Weak links are context ("appears in <subject>'s
// documents"), never facts: removing one retracts nothing.

export const subjectApi = {
  get: () => call<import("./types").SubjectView>("/api/v1/subject"),
  undo: () => call<import("./types").SubjectUndoResult>("/api/v1/subject/undo", {}),
  removeLink: (entityId: string) => call<{ removed: number }>("/api/v1/subject/links/remove", { entity_id: entityId }),
  removeAllLinks: () => call<{ removed: number }>("/api/v1/subject/links/remove", { all: true }),
};

// ---- cg27 — the memory's fiscal-year start (canongraph/docdates/fiscal.py) -----------------------
// Setting it is an ADMIN action (403 otherwise). `null` goes back to automatic (what the documents
// state, else the calendar year). Every document dated by an FY label re-dates on change.

// ---- Graph 2.0 K1 — the memory's source-authority order (canongraph/conflicts/authority.py) -------
// Which kind of document wins when two disagree on the same figure for the same period and basis
// (unless the gap is material). An event; changing it re-classifies every disagreement.

export const sourceAuthority = {
  get: () => call<import("./types").SourceAuthoritySetting>("/api/v1/settings/source-authority"),
  set: (order: string[], materialGap: number | null) =>
    call<import("./types").SourceAuthoritySetting>("/api/v1/settings/source-authority", { order, material_gap: materialGap }),
  reset: () => call<import("./types").SourceAuthoritySetting>("/api/v1/settings/source-authority", { reset: true }),
};

// ---- cg168c — whether the conflicts base compares spreadsheet cells (canongraph/conflicts/tables_setting.py)
// A setting of the project; changing it makes the engine rebuild the conflicts base behind the request.
export interface ConflictsSettings { tables: boolean; default: boolean; source: "project" | "default" | "environment" }
export const conflictsSettings = {
  get: () => call<ConflictsSettings>("/api/v1/conflicts/settings"),
  setTables: (tables: boolean) => call<ConflictsSettings>("/api/v1/conflicts/settings", { tables }),
};

export const fiscalYear = {
  get: () => call<import("./types").FiscalYearSetting>("/api/v1/settings/fiscal-year"),
  set: (startMonth: number | null) =>
    call<import("./types").FiscalYearSetting>("/api/v1/settings/fiscal-year", { start_month: startMonth }),
};

/** Reading: a model reads this memory's documents for links and conflicts (canongraph/reading.py). */
/** cg244: one way the engine's own model reading can be done (canongraph/providers.py) */
export type ReaderId = "claude-code" | "codex" | "local" | "command";
export interface ReaderProvider {
  id: ReaderId; label: string;
  /** who receives the text, for the disclosure ("Anthropic, through your own Claude Code") */
  receiver: string;
  /** the text leaves this Mac through it */
  off_mac: boolean;
  ready: boolean;
  state: "ready" | "not_installed" | "not_signed_in" | "no_model" | "not_configured" | null;
  why: string | null;
  max_chars: number;
}
export interface ReaderDisclosure { text: string; version: string; receiver: string }
export interface ReadingStatus {
  settings: { engine: "off" | "claude" | ReaderId; auto: boolean; read_model: string; card_model: string; budget_usd: number;
              daily_usd: number;
              /** a day's limit of calls to Claude; null = no limit */
              daily_calls: number | null };
  running: boolean;
  /** Stop was asked and the run has not ended yet */
  stopping?: boolean;
  spent_today: number;
  /** calls this project's Reading runs made today */
  calls_today?: number;
  claude?: { ready: boolean; why?: string | null };
  /** cg244: the provider this project reads with now (null: off, or never agreed to), the four with
   *  their state, and each one's disclosure (shown BEFORE it takes effect) */
  provider?: ReaderId | null;
  providers?: ReaderProvider[];
  disclosures?: Record<string, ReaderDisclosure>;
  command_set?: boolean;
  /** the disclosure in force and the latest on/off record (canongraph/consent.py) */
  consent?: { version: string; text: string; last_change: { state: "on" | "off"; at: string; disclosure_version: string; via: string; provider?: ReaderId; receiver?: string } | null };
  /** the last time this memory's text was sent (counts only), and the line that says so */
  sent?: { at: string; model: string; calls: number; times: number; documents?: number; characters?: number } | null;
  sent_line?: string;
  /** How far the last run got, in plain words; empty when nothing has been read. */
  progress_line?: string;
  last?: { at: string; route: "whole" | "cards" | "new"; cost_usd: number; calls: number; seconds: number;
           dropped_unquoted: number; tokens_read: number; relations: number; conflicts: number; documents: number };
}
/** cg297: re-reading, the second stage of Reading (canongraph/rereading.py) */
export interface RereadingStatus {
  on: boolean; per_run: number; per_day: number; available: boolean; why_not: string | null;
  disclosure: string; today: number; running: boolean; now: { code: string; note: string };
  /** cg298: re-reading sends only once the person agreed to Reading's current wording (it names notes, calls and the questions asked) */
  agreed: boolean; agreement: { version: string; text: string } | null;
  /** cg299: in a project whose calls stay on this Mac: notes written by hand about a call are still sent (empty otherwise) */
  calls_kept_note?: string;
  /** cg332: let what re-reading learns about a document change how it is used once it has proved right (on by default),
   *  and the documents it changes now */
  act?: boolean;
  affected?: { count: number; documents: string[] };
  runs: { id: string; at: string; calls: number; made: number; dropped: number; failed: string | null; by: string }[];
}
/** cg332: one note re-reading made about a document, and whether it has earned the right to change how the document is used */
export interface RereadNote {
  field: string; value: string; earned: boolean; applied: boolean; confirmed: boolean; seen_in_passes: number;
  why: string[]; missing: string[]; effect: string | null; because: string | null;
}
export const rereading = {
  status: () => call<RereadingStatus>("/api/v1/rereading"),
  set: (body: Partial<Pick<RereadingStatus, "on" | "per_run" | "per_day" | "act">> & { agree?: string }) => call<RereadingStatus>("/api/v1/rereading", body),
  notes: (doc: string) => call<{ on: boolean; notes: RereadNote[] }>(`/api/v1/rereading/meta?doc=${encodeURIComponent(doc)}`),
  judge: (doc: string, field: string, verdict: "right" | "not-right") =>
    call<{ on: boolean; notes: RereadNote[] }>("/api/v1/rereading/meta", { doc, field, verdict }),
  run: () => call<{ started: boolean; note?: string }>("/api/v1/rereading/run", {}),
  links: (doc: string) => call<{ links: RereadLink[] }>(`/api/v1/rereading/links?doc=${encodeURIComponent(doc)}`),
};
export interface RereadLink {
  id: string; type: string; words: string; why: string;
  a: { doc: string; name: string; quote: string; where?: string };
  b: { doc: string; name: string; quote: string; where?: string };
}

export const reading = {
  status: () => call<ReadingStatus>("/api/v1/reading/settings"),
  set: (body: Partial<ReadingStatus["settings"]> & { agreed?: string }) => call<ReadingStatus>("/api/v1/reading/settings", body),
  /** cg244: the `command` provider's program and arguments (Mac-wide; null clears it). Admin-gated. */
  setCommand: (argv: string[] | null) => call<{ command_set: boolean }>("/api/v1/reading/command", { argv }),
  run: (force = false) => call<{ started: boolean; reason?: string }>("/api/v1/reading/run", { force }),
  /** End the run in progress before its next call to Claude. */
  stop: () => call<{ stopped: boolean; reason?: string }>("/api/v1/reading/stop", {}),
};

/** This memory's project card (canongraph/cards.py): what kind of project it is and which other
 *  memories are linked — a linked memory is checked on every question, the rest only on a match. */
export interface ProjectCard {
  memory: string;
  /** The person's one-line description of the project (profile.json); "" when none. */
  about?: string;
  kinds: string[];
  card: { kind?: string | null; kind_by?: "reading" | "person" | null; kind_reason?: string; summary?: string;
          by?: "reading" | "basic"; linked?: string[]; updated?: string };
  others: { name: string; kind: string | null; linked: boolean; read: boolean; share?: ProjectShare;
            /** cg348: this project reads it (a one-way link, in force) / it reads this project */
            reads?: boolean; read_by?: boolean }[];
  /** cg348: set when a one-way link was made or removed */
  one_way?: { direction: "reads"; from: string; other: string; converted: boolean };
  /** Which other projects this one may be opened from, and may open (cards.py). */
  share?: ProjectShare;
  shares?: ProjectShare[];
}
export type ProjectShare = "linked" | "open" | "off";
export const projectCard = {
  setAbout: (about: string) => call<ProjectCard>("/api/v1/reading/card", { about }),
  get: () => call<ProjectCard>("/api/v1/reading/card"),
  setKind: (kind: string | null) => call<ProjectCard>("/api/v1/reading/card", { kind }),
  setShare: (share: ProjectShare) => call<ProjectCard>("/api/v1/reading/card", { share }),
  /** `from` (cg344): link two projects neither of which is the open one (the project map). */
  link: (other: string, linked: boolean, from?: string, direction?: "reads") => call<ProjectCard>("/api/v1/reading/card",
    direction ? { link: other, linked, from, direction } : from ? { link: other, linked, from } : { link: other, linked }),
};

/** cg344: the project map (canongraph/projectmap.py). Linking is NOT here: it is `projectCard.link`. */
export const projectMapApi = {
  get: () => call<import("./projectmap").MapData>("/api/v1/projects/map"),
  set: (body: Record<string, unknown>) => call<import("./projectmap").MapData>("/api/v1/projects/map", body),
};
