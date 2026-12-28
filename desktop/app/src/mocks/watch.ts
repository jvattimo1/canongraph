// Mock of the folder watcher's Tauri commands + the engine's /api/v1/sources, so Settings →
// Sources and the Library's "watched from" badge render in a plain browser (`npm run dev`).
import type { DocumentSource, InboxView, WatchActivity, WatchView } from "../lib/watch";

const HOME = "/Users/demo";
const now = Date.now();

const W: { watches: WatchView[]; inbox: InboxView; activity: WatchActivity[] } = {
  inbox: { state: "unasked", root: `${HOME}/CanonGraph Inbox`, exists: false },
  watches: [
    {
      id: "w-beacon", path: `${HOME}/Diligence/Project Beacon`, memory: "", kind: "folder", paused: false,
      added_at_ms: now - 86400e3, max_files: 1000, max_file_mb: 200, over_cap_ok: false,
      status: {
        state: "watching", detail: null, tracked: 5, missing: 1, waiting_download: 1, pending: 0, found: 7, too_large: [],
        last_activity_ms: now - 600e3, last_scan_ms: now - 120e3, live: true, failed: 2,
        failures: [
          { path: `${HOME}/Diligence/Project Beacon/Board deck (old).pptx`, reason: "damaged", detail: "the file is damaged" },
          { path: `${HOME}/Diligence/Project Beacon/Scanned NDA.pdf`, reason: "no_text" },
        ],
      },
    },
    {
      id: "w-archive", path: `${HOME}/Archive/Project Beacon 2024`, memory: "", kind: "folder", paused: false,
      added_at_ms: now - 30 * 86400e3, max_files: 1000, max_file_mb: 200, over_cap_ok: false,
      status: {
        state: "missing_root", detail: "the folder no longer exists (moved, renamed or deleted)", tracked: 12, missing: 0,
        waiting_download: 0, pending: 0, found: 12, too_large: [], last_activity_ms: now - 7 * 86400e3,
        last_scan_ms: now - 7 * 86400e3, live: false, failed: 0, failures: [],
      },
    },
  ],
  activity: [
    { at_ms: now - 600e3, watch_id: "w-beacon", memory: "", kind: "ingested", path: `${HOME}/Diligence/Project Beacon/Northwind CIM 2026.pdf`, doc_id: "Northwind CIM 2026.pdf" },
    { at_ms: now - 540e3, watch_id: "w-beacon", memory: "", kind: "waiting_download", path: `${HOME}/Diligence/Project Beacon/Data room index.xlsx`, reason: "not_downloaded" },
    { at_ms: now - 300e3, watch_id: "w-beacon", memory: "", kind: "missing", path: `${HOME}/Diligence/Project Beacon/Customer call — Aldermoor.md`, doc_id: "Customer call — Aldermoor.md" },
  ],
};

export const mockSources: Record<string, DocumentSource> = {
  "Northwind CIM 2026.pdf": { doc_id: "Northwind CIM 2026.pdf", path: `${HOME}/Diligence/Project Beacon/Northwind CIM 2026.pdf`, root: `${HOME}/Diligence/Project Beacon`, state: "present", sha256: null, watch_id: "w-beacon", updated_at: now / 1000 },
  "Customer call — Aldermoor.md": { doc_id: "Customer call — Aldermoor.md", path: `${HOME}/Diligence/Project Beacon/Customer call — Aldermoor.md`, root: `${HOME}/Diligence/Project Beacon`, state: "missing", sha256: null, watch_id: "w-beacon", updated_at: now / 1000 },
};

const clone = <T>(x: T): T => JSON.parse(JSON.stringify(x));
const inboxDir = (m: string) => `${W.inbox.root}/${m.replace(/[/:]/g, "-")}`;

/** Returns `undefined` for commands it does not own. */
export function watchInvoke(command: string, args: Record<string, unknown> | undefined, active: string, emit: (ev: string, p: unknown) => void): unknown {
  for (const w of W.watches) if (!w.memory) w.memory = active;
  for (const a of W.activity) if (!a.memory) a.memory = active;
  const find = (id: unknown) => {
    const w = W.watches.find((x) => x.id === id);
    if (!w) throw "no such watch";
    return w;
  };
  switch (command) {
    case "cg_watch_list":
      return clone({ watches: W.watches, inbox: W.inbox });
    case "cg_watch_activity":
      return clone(W.activity.slice().reverse().slice(0, Number(args?.limit ?? 50)));
    case "cg_watch_pick":
    case "cg_watch_add": {
      const path = command === "cg_watch_add" ? String(args?.path) : `${HOME}/Projects/Harbor`;
      const w: WatchView = {
        id: `w-${W.watches.length + 1}`, path, memory: String(args?.memory ?? active), kind: "folder", paused: false,
        added_at_ms: Date.now(), max_files: 1000, max_file_mb: 200, over_cap_ok: false,
        status: { state: "over_cap", detail: "2,417 documents found — more than the 1000 this folder may add without asking", tracked: 0, missing: 0, waiting_download: 0, pending: 0, found: 2417, too_large: [], last_activity_ms: null, last_scan_ms: Date.now(), live: true, failed: 0, failures: [] },
      };
      W.watches.push(w);
      const a: WatchActivity = { at_ms: Date.now(), watch_id: w.id, memory: w.memory, kind: "cap_exceeded", path, reason: "too_many_files", detail: w.status.detail ?? undefined };
      W.activity.push(a);
      emit("watch://activity", a);
      return clone(w);
    }
    case "cg_watch_candidates": {
      const w = find(args?.id);
      if (w.status.state !== "missing_root") return [];
      return [{ path: `${HOME}/Archive-Larch/Project Beacon 2024`, matched: 12, sampled: 12 }];
    }
    case "cg_watch_reconnect_pick":
    case "cg_watch_reconnect": {
      const w = find(args?.id);
      if (w.status.state !== "missing_root") throw "this folder is still where it was, so there is nothing to reconnect";
      const path = command === "cg_watch_reconnect" ? String(args?.path) : `${HOME}/Archive-Larch/Project Beacon 2024`;
      // a folder below the bar asks first (a path naming a "Lookalike" folder stands in for it)
      if (path.includes("Lookalike") && args?.force !== true) return { needs_confirm: true, path, matched: 2, sampled: 12 };
      Object.assign(w, { path, previous_paths: [...(w.previous_paths ?? []), w.path] });
      Object.assign(w.status, { state: "watching", detail: null, live: true });
      return clone(w);
    }
    case "cg_watch_remove":
      W.watches = W.watches.filter((w) => w.id !== args?.id);
      return undefined;
    case "cg_watch_pause":
      Object.assign(find(args?.id), { paused: true }).status.state = "paused";
      return undefined;
    case "cg_watch_resume":
      Object.assign(find(args?.id), { paused: false }).status.state = "watching";
      return undefined;
    case "cg_watch_set_limits": {
      const w = find(args?.id);
      if (args?.overCapOk) Object.assign(w.status, { state: "watching", detail: null, tracked: w.status.found });
      if (args?.maxFileMb) Object.assign(w, { max_file_mb: args.maxFileMb }).status.too_large = [];
      return undefined;
    }
    case "cg_watch_reveal":
      return undefined;
    case "cg_inbox_status":
      return clone(W.inbox);
    case "cg_inbox_setup":
      W.inbox = { ...W.inbox, state: args?.accept ? "accepted" : "declined", exists: !!args?.accept };
      return clone(W.inbox);
    case "cg_inbox_path": {
      const m = String(args?.memory);
      return { path: inboxDir(m), enabled: W.inbox.state === "accepted", exists: W.inbox.state === "accepted", watch_id: null };
    }
    default:
      return undefined;
  }
}
