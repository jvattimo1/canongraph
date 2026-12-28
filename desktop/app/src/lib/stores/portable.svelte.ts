// CG 2.3: Settings → Project export / import, and Settings → Advanced' "Copy diagnostics".
//
// Export writes to ~/Downloads (the engine does the writing; the webview never touches a file) and
// the UI says exactly where. Import is two steps: INSPECT the archive (what it holds, whether this
// engine can read it — a newer schema is refused with the engine's own words), then IMPORT it as a
// NEW memory under a name the person can change. Nothing overwrites an existing memory.
import { diagnostics, portable, shell } from "../api";
import { errorMessage } from "../errors";
import { effectiveTier, roundGB, chipLine } from "../tiers";
import type { ArchiveInfo, DiagnosticsBundle, ExportResult, ImportResult } from "../types";
import { memory } from "./memory.svelte";
import { modelsStore as models } from "./models.svelte";
import { tiersStore } from "./tiers.svelte";
import { ui } from "./ui.svelte";
import pkg from "../../../package.json";

export const ARCHIVE_SUFFIX = ".canongraph";

/** PURE. Split picked/dropped paths into memory archives and ordinary documents. */
export function splitArchives(paths: string[]): { archives: string[]; documents: string[] } {
  const archives: string[] = [];
  const documents: string[] = [];
  for (const p of paths) (String(p).toLowerCase().endsWith(ARCHIVE_SUFFIX) ? archives : documents).push(p);
  return { archives, documents };
}

/** PURE. "12.4 MB" */
export function sizeLabel(bytes: number | null | undefined): string {
  if (bytes == null || !Number.isFinite(bytes)) return "";
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB"];
  let v = bytes / 1024;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v < 10 ? v.toFixed(1) : Math.round(v)} ${units[i]}`;
}

type ExportKind = "archive" | "markdown" | "json";

class PortableStore {
  // export — keyed by memory name
  exporting = $state<{ name: string; kind: ExportKind } | null>(null);
  exported = $state<Record<string, (ExportResult & { kind: ExportKind }) | undefined>>({});
  exportError = $state<Record<string, string | undefined>>({});

  // import
  importPath = $state<string | null>(null);
  info = $state<ArchiveInfo | null>(null);
  importName = $state("");
  importStatus = $state<"idle" | "choosing" | "inspecting" | "ready" | "importing" | "done">("idle");
  importError = $state<string | null>(null);
  imported = $state<ImportResult | null>(null);

  // diagnostics
  diag = $state<DiagnosticsBundle | null>(null);
  diagStatus = $state<"idle" | "building" | "ready">("idle");
  diagError = $state<string | null>(null);

  async exportMemory(name: string, kind: ExportKind) {
    if (this.exporting) return;
    this.exporting = { name, kind };
    this.exportError = { ...this.exportError, [name]: undefined };
    try {
      const r = kind === "archive" ? await portable.exportArchive(name) : await portable.exportGraph(kind);
      this.exported = { ...this.exported, [name]: { ...r, kind } };
    } catch (e) {
      this.exportError = { ...this.exportError, [name]: errorMessage(e) };
    } finally {
      this.exporting = null;
    }
  }

  async copy(text: string, what = "Copied"): Promise<boolean> {
    try {
      await navigator.clipboard.writeText(text);
      ui.toast("ok", what);
      return true;
    } catch {
      ui.toast("warn", "Could not reach the clipboard", "Select the text and press ⌘C.");
      return false;
    }
  }

  resetImport() {
    this.importPath = null;
    this.info = null;
    this.importName = "";
    this.importStatus = "idle";
    this.importError = null;
    this.imported = null;
  }

  async chooseArchive() {
    this.resetImport();
    this.importStatus = "choosing";
    try {
      const x = await shell.pickFiles();
      if (!x || x.cancelled) {
        this.importStatus = "idle";
        return;
      }
      const { archives } = splitArchives(x.files ?? []);
      if (!archives.length) {
        this.importStatus = "idle";
        this.importError = "That is not a CanonGraph archive. Choose a .canongraph file — made with Export on another Mac or project.";
        return;
      }
      await this.inspect(archives[0]);
    } catch (e) {
      this.importStatus = "idle";
      this.importError = `The file chooser could not be opened — ${errorMessage(e)}`;
    }
  }

  /** A `.canongraph` file dropped anywhere in the app lands here (Settings → Project). */
  async inspect(path: string) {
    this.importPath = path;
    this.importError = null;
    this.imported = null;
    this.importStatus = "inspecting";
    try {
      this.info = await portable.inspect(path);
      this.importName = this.info.suggested_name;
      this.importStatus = "ready";
    } catch (e) {
      this.info = null;
      this.importStatus = "idle";
      this.importError = errorMessage(e);
    }
  }

  async importNow() {
    if (!this.importPath || this.importStatus === "importing") return;
    this.importStatus = "importing";
    this.importError = null;
    try {
      this.imported = await portable.importArchive(this.importPath, this.importName.trim() || undefined);
      this.importStatus = "done";
      ui.toast("ok", `Imported ${this.imported.imported}`, this.imported.rebuilt ? "Its graph and search index were rebuilt on this Mac." : this.imported.note ?? undefined);
      await memory.reloadAll();
    } catch (e) {
      this.importStatus = "ready";
      this.importError = errorMessage(e);
    }
  }

  async buildDiagnostics() {
    this.diagStatus = "building";
    this.diagError = null;
    try {
      const [st] = await Promise.all([
        memory.fetchEngineStatus().catch(() => null),
        tiersStore.hw ? null : tiersStore.loadHardware(),
        models.list ? null : models.loadList().catch(() => null),
      ]);
      const hw = tiersStore.hw;
      const llm = models.llm;
      const app: Record<string, unknown> = {
        version: pkg.version,
        hardware: hw
          ? { chip: chipLine(hw.chip), ram_gb: roundGB(hw.total_ram_bytes), free_disk_gb: roundGB(hw.free_disk_bytes), tier: effectiveTier(models.list), power: hw.power ? `${hw.power.on_ac === false ? "battery" : "mains"}, memory pressure ${hw.power.memory_pressure ?? "?"}, thermal ${hw.power.thermal ?? "?"}` : null }
          : { tier: effectiveTier(models.list) },
        llm: llm ? { status: llm.status, model_id: llm.model_id, restarts: llm.restarts, detail: llm.detail } : null,
        engine: st ? { status: st.status } : null,
      };
      this.diag = await diagnostics.build(st?.log ?? [], app);
      this.diagStatus = "ready";
    } catch (e) {
      this.diagStatus = "idle";
      this.diagError = errorMessage(e);
    }
  }
}

export const portableStore = new PortableStore();
