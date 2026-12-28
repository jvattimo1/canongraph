// Settings → AI: typed wrappers for the local-model runtime (Phase 5, part A).
//
// Two halves, mirroring where the work happens:
//   * Rust commands (desktop/src-tauri/src/models.rs, llm_server.rs) — the catalog, downloads,
//     local-file import, and the supervised llama-server. The webview names a model id or a path
//     the user chose; Rust does the network, the hashing and the spawning. No capability was
//     granted for any of it.
//   * One engine route — GET /api/v1/models/status — for what the ENGINE is actually running
//     (embedder, reranker, extractor, and whether it has been told about the local model).
//
// Tauri maps Rust snake_case parameters to camelCase keys: `model_id` is sent as `modelId`.
// Nothing here is wired into a screen yet; it exists so the UI can be built against final shapes.

import { call } from "./api";
import { transport } from "./transport";

// ── events ──────────────────────────────────────────────────────────────────────────────────

/** Download/import progress. Import progress arrives under id "import". */
export const MODELS_PROGRESS_EVENT = "models://progress";
/** Every llama-server status change (starting → ready, crash + restart, refusal, stop). */
export const LLM_STATUS_EVENT = "llm://status";

// ── shapes (mirror the Rust serde structs) ──────────────────────────────────────────────────

export interface CatalogEntry {
  id: string;
  display_name: string;
  purpose: "conductor";
  params: string;
  quant: string;
  license: string;
  license_url: string;
  base_model: string;
  repo: string;
  /** 40-hex Hugging Face commit the file is pinned to (never a branch). */
  commit: string;
  file: string;
  url: string;
  size_bytes: number;
  sha256: string;
  context: number;
  runtime_overhead_bytes: number;
  recommended_min_total_ram_bytes: number;
  default: boolean;
  // ── Track C: tiers (model_catalog.json v2) ──
  runtime: "llama" | "colibri";
  tier: TierId;
  tier_default: boolean;
  speed_class: "fast" | "moderate" | "slow" | "batch";
  uses: ("answers" | "extraction" | "schema_design" | "overnight_batch")[];
  /** One sentence the UI shows under the model. */
  summary: string;
  experimental?: boolean;
  /** RAM kept resident when less than the weights (Colibri streams experts from disk). */
  resident_bytes?: number | null;
  /** A split GGUF or a safetensors container; empty for a single file. */
  parts?: { path: string; size_bytes: number; sha256: string }[];
  /** false = the runtime refuses JSON-schema output, so no conductor job can use it (measured for
   * Colibri's qwen36 engine). */
  json_schema?: boolean;
}

export type TierId = "lite" | "standard" | "max" | "overnight";

export interface Tier {
  id: TierId;
  label: string;
  min_total_ram_bytes: number;
  summary: string;
  why: string;
  experimental?: boolean;
}

export interface Recommendation {
  tier: TierId;
  model_id: string;
  /** One sentence, in terms of this machine. */
  why: string;
}

export interface MemInfo {
  total_bytes: number;
  /** free + inactive + speculative + purgeable — what a new process could get without swapping. */
  available_bytes: number;
}

export type ModelState = "not_installed" | "partial" | "downloading" | "installed";

/** A catalog model (entry fields flattened in) or an imported `local-<sha12>` file (no entry). */
export interface ModelView extends Partial<CatalogEntry> {
  id: string;
  state: ModelState;
  /** Bytes already in the resumable `.part`. */
  partial_bytes: number;
  /** `false` = imported without a catalog match; show it as UNVERIFIED. `null` = not installed. */
  verified: boolean | null;
  path: string | null;
  recommended: boolean;
  /** Whether weights + runtime overhead fit this machine's TOTAL memory; null = unmeasured. */
  fits: boolean | null;
}

export interface ModelsList {
  dir: string;
  memory: MemInfo | null;
  recommended_id: string | null;
  models: ModelView[];
  /** Track C. Absent from an older shell. */
  tiers?: Tier[];
  recommendation?: Recommendation | null;
  /** The tier the user chose over the recommendation; null = follow it. */
  tier_override?: TierId | null;
}

export interface ModelManifest {
  id: string;
  display_name: string;
  sha256: string;
  size_bytes: number;
  verified: boolean;
  source: "download" | "import";
  installed_at: number;
}

export type ProgressState = "downloading" | "verifying" | "done" | "cancelled" | "error";

export interface ModelProgress {
  id: string;
  state: ProgressState;
  received: number;
  total: number;
  bytes_per_sec: number;
  error: string | null;
}

export type LlmStatusName = "stopped" | "refused" | "starting" | "ready" | "failed";

export interface LlmStatus {
  status: LlmStatusName;
  /** A sentence for the panel (e.g. the RAM refusal names both numbers). */
  detail: string;
  model_id: string | null;
  /** The user's on/off choice; survives relaunch. */
  enabled: boolean;
  /** Consecutive crashes in the current backoff window. */
  restarts: number;
  memory: MemInfo | null;
  /** Untrusted process output — render with textContent, never innerHTML. */
  log: string[];
  /** Track C: why heavy background work is waiting ("on battery", "memory pressure", "the Mac is
   * running hot"), or null. Interactive answers are never paused. */
  paused?: string | null;
  runtime?: "llama" | "colibri";
  tier?: TierId | null;
  /** "batch" = an overnight model is loaded; Ask does not route questions to it. */
  role?: "interactive" | "batch";
}

/** GET /api/v1/models/status — the engine's own view. Never includes the model key. */
export interface EngineModelsStatus {
  embedder: {
    name: string;
    loaded: boolean;
    model?: string;
    revision?: string;
    cached?: boolean;
    identity: Record<string, unknown> | null;
    error?: string;
  };
  reranker: {
    model: string;
    loaded: boolean;
    backend: "onnx" | "sentence-transformers" | null;
    forced_backend: string | null;
    onnx_available: boolean;
    onnx_failed: boolean;
    error?: string;
  };
  extractor: {
    enabled: boolean;
    model: string;
    loaded: boolean;
    backend: string;
    requested_backend: string;
    last_error: string | null;
    last_extract_error: string | null;
    error?: string;
  };
  llm: {
    configured: boolean;
    url: string | null;
    model_id: string | null;
    model_sha256: string | null;
    calls: number;
    failures: number;
    last_error: string | null;
    last_ok_at: number | null;
    reachable: boolean | null;
  };
}

// ── calls ───────────────────────────────────────────────────────────────────────────────────

export const models = {
  list: () => transport().invoke<ModelsList>("cg_models_list"),
  /** Returns at once; follow MODELS_PROGRESS_EVENT. Resumes a `partial` download. */
  download: (id: string) => transport().invoke<void>("cg_models_download", { id }),
  /** true if something was in flight. The `.part` is kept, so a later download resumes. */
  cancel: (id: string) => transport().invoke<boolean>("cg_models_cancel", { id }),
  /** Refused while downloading or while it is the running model. */
  remove: (id: string) => transport().invoke<void>("cg_models_delete", { id }),
  /**
   * "Use a file I already have." A file whose sha256 matches a catalog model is installed as that
   * model, verified. Anything else is refused unless `acceptUnverified` — then it is installed as
   * `local-<sha12>` and shown as unverified. Progress under id "import"; cancel with cancel("import").
   */
  importFile: (path: string, acceptUnverified = false) =>
    transport().invoke<ModelManifest>("cg_models_import_file", { path, acceptUnverified }),
  onProgress: (cb: (p: ModelProgress) => void) =>
    transport().listen(MODELS_PROGRESS_EVENT, (p) => cb(p as ModelProgress)),
};

export const llm = {
  status: () => transport().invoke<LlmStatus>("cg_llm_status"),
  /** Omit modelId to use the saved / recommended installed model. Resolves once spawned;
   * readiness arrives as LLM_STATUS_EVENT. Rejects with the refusal sentence (RAM, not installed). */
  start: (modelId?: string) =>
    transport().invoke<LlmStatus>("cg_llm_start", modelId ? { modelId } : {}),
  stop: () => transport().invoke<LlmStatus>("cg_llm_stop"),
  onStatus: (cb: (s: LlmStatus) => void) =>
    transport().listen(LLM_STATUS_EVENT, (p) => cb(p as LlmStatus)),
};

export const engineModels = {
  status: () => call<EngineModelsStatus>("/api/v1/models/status"),
};

/** "2.6 GB" — the same rounding the Rust refusal sentences use. */
export function formatBytes(n: number): string {
  return `${(n / 2 ** 30).toFixed(1)} GB`;
}
