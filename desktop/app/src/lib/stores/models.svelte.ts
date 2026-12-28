// Settings → AI: the catalog + downloads (Rust), the supervised local model (Rust), and what
// the engine itself is running (GET /api/v1/models/status).
import { engineModels, llm, models, type EngineModelsStatus, type LlmStatus, type ModelProgress, type ModelsList } from "../models";
import { errorMessage } from "../errors";
import { shell } from "../api";
import { needsUnverifiedConsent, smoothSpeed } from "../modelsView";

type Load = "idle" | "loading" | "loaded" | "error";

export interface ImportFlow {
  path: string;
  phase: "choosing" | "importing" | "consent" | "done" | "error";
  message: string | null;
  consent: boolean;
  resultId: string | null;
}

class ModelsStore {
  list = $state<ModelsList | null>(null);
  listStatus = $state<Load>("idle");
  listError = $state<string | null>(null);
  engine = $state<EngineModelsStatus | null>(null);
  engineError = $state<string | null>(null);
  llm = $state<LlmStatus | null>(null);
  llmError = $state<string | null>(null);
  llmBusy = $state(false);
  progress = $state<Record<string, ModelProgress>>({});
  speeds = $state<Record<string, number>>({});
  rowError = $state<Record<string, string | null>>({});
  importFlow = $state<ImportFlow | null>(null);
  private wired = false;

  wire() {
    if (this.wired) return;
    this.wired = true;
    try {
      models.onProgress((p) => this.onProgress(p));
      llm.onStatus((s) => {
        this.llm = s;
        this.llmBusy = false;
        void this.loadEngine();
      });
    } catch (e) {
      console.warn("model events unavailable", e);
    }
  }

  async loadAll() {
    this.wire();
    await Promise.all([this.loadList(), this.loadLlm(), this.loadEngine()]);
  }

  async loadList() {
    this.listStatus = this.list ? "loaded" : "loading";
    try {
      this.list = await models.list();
      this.listStatus = "loaded";
      this.listError = null;
    } catch (e) {
      this.listStatus = "error";
      this.listError = errorMessage(e);
    }
  }

  async loadLlm() {
    try {
      this.llm = await llm.status();
      this.llmError = null;
    } catch (e) {
      this.llmError = errorMessage(e);
    }
  }

  async loadEngine() {
    try {
      this.engine = await engineModels.status();
      this.engineError = null;
    } catch (e) {
      this.engineError = errorMessage(e);
    }
  }

  private onProgress(p: ModelProgress) {
    this.progress = { ...this.progress, [p.id]: p };
    if (p.state === "downloading") this.speeds = { ...this.speeds, [p.id]: smoothSpeed(this.speeds[p.id] ?? 0, p.bytes_per_sec) };
    if (p.state === "error") this.rowError = { ...this.rowError, [p.id]: p.error ?? "the download failed" };
    if (p.state === "done" || p.state === "cancelled" || p.state === "error") {
      const { [p.id]: _gone, ...rest } = this.progress;
      this.progress = rest;
      void this.loadList();
    }
  }

  async download(id: string) {
    this.rowError = { ...this.rowError, [id]: null };
    this.progress = { ...this.progress, [id]: { id, state: "downloading", received: this.list?.models.find((m) => m.id === id)?.partial_bytes ?? 0, total: this.list?.models.find((m) => m.id === id)?.size_bytes ?? 0, bytes_per_sec: 0, error: null } };
    try {
      await models.download(id);
    } catch (e) {
      const { [id]: _g, ...rest } = this.progress;
      this.progress = rest;
      this.rowError = { ...this.rowError, [id]: errorMessage(e) };
    }
  }

  async cancel(id: string) {
    try {
      await models.cancel(id);
    } catch (e) {
      this.rowError = { ...this.rowError, [id]: errorMessage(e) };
    }
  }

  async remove(id: string) {
    try {
      await models.remove(id);
      await this.loadList();
    } catch (e) {
      this.rowError = { ...this.rowError, [id]: errorMessage(e) };
    }
  }

  async setRunning(on: boolean, modelId?: string) {
    this.llmBusy = true;
    this.llmError = null;
    try {
      this.llm = on ? await llm.start(modelId) : await llm.stop();
    } catch (e) {
      // A refusal (RAM, not installed) is a sentence written for the user — show it verbatim.
      this.llmError = errorMessage(e);
      await this.loadLlm();
    } finally {
      if (!on || this.llm?.status !== "starting") this.llmBusy = false;
      void this.loadEngine();
    }
  }

  // ---- "use a model file I already have" ---------------------------------------------------------

  async chooseFile() {
    this.importFlow = { path: "", phase: "choosing", message: null, consent: false, resultId: null };
    try {
      const x = await shell.pickFiles();
      const path = x?.files?.[0];
      if (!path || x.cancelled) {
        this.importFlow = null;
        return;
      }
      await this.importPath(path, false);
    } catch (e) {
      this.importFlow = { path: "", phase: "error", message: errorMessage(e), consent: false, resultId: null };
    }
  }

  async importPath(path: string, acceptUnverified: boolean) {
    this.importFlow = { path, phase: "importing", message: null, consent: acceptUnverified, resultId: null };
    try {
      const m = await models.importFile(path, acceptUnverified);
      this.importFlow = { path, phase: "done", message: m.verified ? `Installed as ${m.display_name} — the checksum matches the catalog.` : `Installed as ${m.display_name}, marked unverified.`, consent: acceptUnverified, resultId: m.id };
      await this.loadList();
    } catch (e) {
      if (needsUnverifiedConsent(e)) {
        this.importFlow = { path, phase: "consent", message: errorMessage(e), consent: false, resultId: null };
      } else {
        this.importFlow = { path, phase: "error", message: errorMessage(e), consent: false, resultId: null };
      }
    }
  }
}

export const modelsStore = new ModelsStore();
