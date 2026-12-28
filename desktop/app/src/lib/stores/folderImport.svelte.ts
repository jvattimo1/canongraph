// 2.3: import a whole folder. Import → "Add a folder…" (or ⌘O, or a folder dropped on the Import
// button) asks Rust to validate + walk the folders (the watcher's rules: nothing hidden, no
// node_modules/build, no partial downloads, bounded), then shows a SUMMARY before anything is
// queued: "Import 143 files from ~/Projects/Harbor (12 skipped: unsupported or hidden)". Confirming
// hands the files to the ordinary import queue (same tray, same progress) and, if asked, registers
// the folder with the watcher so it stays in sync.
import { call, shell } from "../api";
import { errorMessage } from "../errors";
import { watch as watchApi } from "../watch";
import type { Expansion, FolderPick } from "../types";
import { importer, LARGE_DROP } from "./importer.svelte";
import { memory } from "./memory.svelte";
import { ui } from "./ui.svelte";

export interface FolderPlanRow {
  path: string;
  display: string;
  files: string[];
  unsupported: number;
  skipped: number;
  capped: boolean;
  /** cg147: files found past the walk's file bound (not in `files`) */
  leftOut: number;
  /** files the walk passed over because they were imported by an earlier "Import the rest" step */
  skippedFirst: number;
  /** raw walk size of this slice (what the next "Import the rest" skips, with `skippedFirst`) */
  sliceSize: number;
  cloudOnly: string[];
}

export interface FolderPlan {
  folders: FolderPlanRow[];
  refused: { path: string; reason: string }[];
  files: string[];
  unsupported: number;
  skipped: number;
  capped: boolean;
  /** cg147: files found but not part of this import because the walk's file bound was reached */
  leftOut: number;
  /** the files of `files` that are still in the cloud (not downloaded yet) */
  cloudOnly: string[];
}

/** A drop at or above this many files gets the "this will take a while" line before it starts. */
export const LARGE_IMPORT = LARGE_DROP;

/** PURE. Lower-cased extension with its dot ("" when none). */
export function extOf(path: string): string {
  const name = path.split("/").pop() ?? "";
  const i = name.lastIndexOf(".");
  return i > 0 ? name.slice(i).toLowerCase() : "";
}

/** PURE. The cloud files that are among `files`, in one pass (a set, not a search per file). */
function cloudIn(files: string[], cloud: string[] | undefined): string[] {
  if (!cloud?.length) return [];
  const keep = new Set(files);
  return cloud.filter((p) => keep.has(p));
}

/** PURE. What will be imported from a pick, given the engine's supported extensions (null = the
 * engine did not say; then nothing is filtered here and the engine refuses what it cannot read). */
export function folderPlan(pick: FolderPick, exts: Set<string> | null): FolderPlan {
  const folders = pick.folders.map((f) => {
    const x: Expansion = f.expansion;
    const all = x.files ?? [];
    const files = exts ? all.filter((p) => exts.has(extOf(p))) : all;
    return {
      path: f.path,
      display: f.display,
      files,
      unsupported: all.length - files.length,
      skipped: (x.hidden_skipped || 0) + (x.ignored_skipped || 0) + (x.symlinks_skipped || 0) + (x.unreadable || 0),
      capped: !!(x.hit_file_cap || x.hit_entry_cap || x.hit_depth_cap),
      leftOut: x.files_over_cap || 0,
      skippedFirst: x.files_skipped_first || 0,
      sliceSize: all.length,
      cloudOnly: cloudIn(files, x.cloud_only_files),
    };
  });
  return {
    folders,
    refused: pick.refused ?? [],
    files: [...new Set(folders.flatMap((f) => f.files))],
    unsupported: folders.reduce((n, f) => n + f.unsupported, 0),
    skipped: folders.reduce((n, f) => n + f.skipped, 0),
    capped: folders.some((f) => f.capped),
    leftOut: folders.reduce((n, f) => n + f.leftOut, 0),
    cloudOnly: [...new Set(folders.flatMap((f) => f.cloudOnly))],
  };
}

/** PURE (cg147). The plain sentence shown BEFORE a big import starts; null for an ordinary one. */
export function largeNotice(p: FolderPlan): string | null {
  const n = p.files.length;
  if (n < LARGE_IMPORT) return null;
  return `${n.toLocaleString()} files \u2014 this will take a while. You can keep working: CanonGraph reads them in the background and each file is searchable as soon as it is read.`;
}

/** PURE (cg147). When a bound still cut the list: exactly what was found, taken and left out. */
export function cutNotice(p: FolderPlan): string | null {
  if (!p.capped) return null;
  if (p.leftOut > 0) {
    const found = p.files.length + p.unsupported + p.leftOut;
    return `This folder has at least ${found.toLocaleString()} files. ${p.files.length.toLocaleString()} will be imported now and ${p.leftOut.toLocaleString()} are left out of this step \u2014 you will be offered "Import the rest" next.`;
  }
  return "Part of this folder could not be scanned (it is very large or nested very deeply), so some files are not in this count. Drop its subfolders to import them.";
}

/** PURE. The one-line summary the dialog leads with. */
export function planHeadline(p: FolderPlan): string {
  const where = p.folders.length === 1 ? p.folders[0].display : `${p.folders.length} folders`;
  const n = p.files.length;
  const skipped = p.unsupported + p.skipped;
  const files = `${n.toLocaleString()} file${n === 1 ? "" : "s"}`;
  return `Import ${files} from ${where}` + (skipped ? ` (${skipped.toLocaleString()} skipped: unsupported or hidden)` : "");
}

class FolderImportStore {
  open = $state(false);
  status = $state<"idle" | "picking" | "scanning" | "ready" | "importing" | "partial">("idle");
  /** cg147: folders whose list was cut at the file bound, and how many files of each are in already */
  rest = $state<{ path: string; display: string; skip: number; left: number }[]>([]);
  imported = $state(0);
  pick = $state<FolderPick | null>(null);
  exts = $state<Set<string> | null>(null);
  keepInSync = $state(false);
  error = $state<string | null>(null);
  /** cg189: the project the folders were dropped or picked into; a switch while the list is being
   * walked, or while the dialog is open, changes nothing */
  private target: string | null = null;

  get plan(): FolderPlan | null {
    return this.pick ? folderPlan(this.pick, this.exts) : null;
  }

  private async loadFormats() {
    if (this.exts) return;
    try {
      const f = await call<{ extensions?: string[] }>("/api/v1/sources/formats");
      if (f?.extensions?.length) this.exts = new Set(f.extensions.map((e) => e.toLowerCase()));
    } catch {
      this.exts = null; // an older engine: it refuses what it cannot read, one by one
    }
  }

  close() {
    this.open = false;
    this.status = "idle";
    this.pick = null;
    this.error = null;
    this.rest = [];
    this.imported = 0;
  }

  /** cg147 "Import the rest": walk each cut folder again, past the files already taken. Re-walking
   * is safe: the engine skips a file it already holds unchanged (by path and size/time). */
  async importRest() {
    if (this.status !== "partial" || !this.rest.length) return;
    const todo = this.rest;
    this.status = "scanning";
    try {
      const [picks] = await Promise.all([Promise.all(todo.map((r) => shell.scanFolders([r.path], r.skip))), this.loadFormats()]);
      this.skipBase = new Map(todo.map((r) => [r.path, r.skip]));
      this.show({ cancelled: false, folders: picks.flatMap((p) => p.folders), refused: picks.flatMap((p) => p.refused) });
    } catch (e) {
      this.status = "partial";
      this.error = errorMessage(e);
    }
  }
  private skipBase = new Map<string, number>();

  /** Import → "Add a folder…" / ⌘O */
  async pickFolder() {
    if (this.status === "picking" || this.status === "scanning") return;
    this.target = importer.activeMemory();
    this.error = null;
    this.skipBase = new Map();
    this.rest = [];
    this.status = "picking";
    try {
      const [pick] = await Promise.all([shell.pickFolder(), this.loadFormats()]);
      if (!pick || pick.cancelled) {
        this.status = "idle";
        return;
      }
      this.show(pick);
    } catch (e) {
      this.status = "idle";
      ui.toast("danger", "The folder chooser could not be opened", errorMessage(e));
    }
  }

  /** Folders dropped on the Import button. Anything that is not a folder goes to the ordinary
   * import (Rust refuses it as "a file, not a folder"). */
  async scan(paths: string[], target: string | null = importer.activeMemory()) {
    this.target = target;
    this.error = null;
    this.skipBase = new Map();
    this.rest = [];
    this.status = "scanning";
    this.open = true;
    try {
      const [pick] = await Promise.all([shell.scanFolders(paths), this.loadFormats()]);
      const files = pick.refused.filter((r) => /not a folder/.test(r.reason)).map((r) => r.path);
      if (files.length) importer.enqueue(files, this.target);
      const rest = { ...pick, refused: pick.refused.filter((r) => !files.includes(r.path)) };
      if (!rest.folders.length && !rest.refused.length) {
        this.close();
        return;
      }
      this.show(rest);
    } catch (e) {
      this.status = "idle";
      this.error = errorMessage(e);
    }
  }

  private show(pick: FolderPick) {
    this.pick = pick;
    this.keepInSync = false;
    this.status = "ready";
    this.open = true;
  }

  async confirm() {
    const plan = this.plan;
    if (!plan || this.status !== "ready") return;
    this.status = "importing";
    const syncing = this.keepInSync;
    if (plan.files.length) {
      importer.noteFolders(plan.folders.map((f) => ({ path: f.path, display: f.display })));
      importer.enqueue(plan.files, this.target, plan.cloudOnly);
    }
    // cg147: a folder cut at the file bound is not "done": say so and offer the rest
    const cut = plan.folders
      .filter((f) => f.leftOut > 0)
      .map((f) => ({ path: f.path, display: f.display, skip: (this.skipBase.get(f.path) ?? 0) + f.sliceSize, left: f.leftOut }));
    let watched = 0;
    const failures: string[] = [];
    const already: string[] = [];
    if (syncing) {
      const mem = this.target ?? memory.active ?? "default";
      for (const f of plan.folders) {
        try {
          await watchApi.add(f.path, mem);
          watched++;
        } catch (e) {
          // a folder the project already watches, or one inside / around a watched folder, is not a
          // failure: it is already kept in sync
          if (isAlreadyWatched(e)) already.push(f.display);
          else failures.push(`${f.display}: ${errorMessage(e)}`);
        }
      }
    }
    if (watched) ui.toast("ok", `Watching ${watched === 1 ? plan.folders[0].display : `${watched} folders`}`, "New and changed files will be added on their own — manage it in Settings → Sources.");
    if (already.length) ui.toast("info", already.length === 1 ? "This folder is already kept in sync" : "These folders are already kept in sync", "New and changed files are added on their own — manage it in Settings → Sources.");
    if (failures.length) ui.toast("warn", "Could not keep that folder in sync", failures.join(" · "));
    if (cut.length) {
      this.imported += plan.files.length;
      this.rest = cut;
      this.status = "partial";
      return;
    }
    this.close();
  }
}

/** PURE. The shell refused to watch a folder because the project already watches it, or a folder
 * inside it or around it (desktop/src-tauri/src/watch.rs). */
export function isAlreadyWatched(e: unknown): boolean {
  return /overlaps a folder this project already watches/i.test(errorMessage(e));
}

export const folderImport = new FolderImportStore();
importer.onFolderDrop = (paths, memory) => void folderImport.scan(paths, memory === undefined ? importer.activeMemory() : memory);
