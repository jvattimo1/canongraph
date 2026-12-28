// Schema: the living topology (Phase 4). Every verb is preview → apply-with-fingerprint; a 409
// `stale_preview` means the memory moved in between, so we preview AGAIN and show the new counts
// before the user confirms a second time. Nothing is ever applied on counts the user did not see.

import { api, schema } from "../api";
import { bus, EVENTS } from "../bus";
import { errorMessage, parseCallError } from "../errors";
import type { SchemaApplyResult, SchemaOp, SchemaPreview, SchemaView, Topology } from "../types";

type Load = "idle" | "loading" | "loaded" | "error";

export interface PendingOp {
  op: SchemaOp;
  params: Record<string, unknown>;
  title: string;
  status: "previewing" | "ready" | "applying" | "error";
  preview: SchemaPreview | null;
  error: string | null;
  /** set when the first apply came back stale and this preview is the re-run */
  stale: boolean;
}

/** PURE. A human title for an op, for the sheet header and toasts. */
export function opTitle(op: SchemaOp, p: Record<string, unknown>): string {
  switch (op) {
    case "add_type":
      return `Add type “${p.type}”`;
    case "add_property":
      return `Add property “${p.property}” to ${p.type}`;
    case "add_relationship":
      return `Add relation “${p.key}” (${p.from} → ${p.to})`;
    case "rename_type":
      return `Rename type ${p.from} → ${p.to}`;
    case "rename_property":
      return `Rename ${p.type}.${p.from} → ${p.to}`;
    case "rename_relationship":
      return `Rename relation ${p.from} → ${p.to}`;
    case "retire_type":
      return `Retire type ${p.type}`;
    case "restore_type":
      return `Restore type ${p.type}`;
    case "retype_property":
      return `Change ${p.type}.${p.property} to ${p.to_type}`;
    case "retarget_relationship":
      return `Retarget ${p.key} → (${p.from_type} → ${p.to_type})`;
    case "describe":
      return `Describe ${p.type ?? p.rel}`;
  }
}

/** PURE. Identifier rule the engine enforces for keys (checked here only to fail early). */
export function validKey(s: string): boolean {
  return /^[a-z][a-z0-9_]{0,48}$/.test(s);
}

export function toKey(s: string): string {
  return s
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
}

class SchemaStore {
  view = $state<SchemaView | null>(null);
  topology = $state<Topology | null>(null);
  status = $state<Load>("idle");
  /** counts are out of date (a graph write since the last load) — the next visit refetches */
  stale = false;
  error = $state<string | null>(null);
  /** false on an engine without /v1/schema — the screen falls back to read-only /topology */
  editable = $state(true);
  pending = $state<PendingOp | null>(null);
  lastApplied = $state<SchemaApplyResult | null>(null);
  undoing = $state<number | null>(null);

  async load(force = false) {
    if (this.status === "loading" || (this.status === "loaded" && !force && !this.stale)) return;
    this.stale = false;
    this.status = this.view || this.topology ? "loaded" : "loading";
    try {
      this.view = await schema.get();
      this.editable = true;
      this.status = "loaded";
      this.error = null;
    } catch (e) {
      if (parseCallError(e).status === 404) {
        this.editable = false;
        try {
          this.topology = await api.topology();
          this.status = "loaded";
          return;
        } catch (e2) {
          e = e2;
        }
      }
      this.status = "error";
      this.error = errorMessage(e);
    }
  }

  // ---- preview → apply -----------------------------------------------------------------------

  async propose(op: SchemaOp, params: Record<string, unknown>) {
    this.pending = { op, params, title: opTitle(op, params), status: "previewing", preview: null, error: null, stale: false };
    await this.runPreview(false);
  }

  private async runPreview(stale: boolean) {
    const p = this.pending;
    if (!p) return;
    try {
      const preview = await schema.preview(p.op, p.params);
      if (this.pending !== p) return;
      this.pending = { ...p, status: "ready", preview, error: null, stale };
    } catch (e) {
      if (this.pending !== p) return;
      this.pending = { ...p, status: "error", error: errorMessage(e), stale };
    }
  }

  async apply(): Promise<SchemaApplyResult | null> {
    const p = this.pending;
    if (!p || p.status !== "ready" || !p.preview) return null;
    this.pending = { ...p, status: "applying" };
    try {
      const res = await schema.apply(p.op, p.params, p.preview.preview_fingerprint);
      this.lastApplied = res;
      this.pending = null;
      await this.load(true);
      bus.emit(EVENTS.SCHEMA_CHANGED);
      bus.emit(EVENTS.GRAPH_CHANGED);
      return res;
    } catch (e) {
      const { status, body } = parseCallError(e);
      if (status === 409 && body?.code === "stale_preview") {
        // The memory moved since the preview. Show the NEW counts; the user confirms again.
        this.pending = { ...p, status: "previewing", stale: true };
        await this.runPreview(true);
        return null;
      }
      this.pending = { ...p, status: "error", error: errorMessage(e) };
      return null;
    }
  }

  cancel() {
    this.pending = null;
  }

  async undo(changeId: number) {
    this.undoing = changeId;
    try {
      const res = await schema.undo(changeId);
      this.lastApplied = res;
      await this.load(true);
      bus.emit(EVENTS.SCHEMA_CHANGED);
      bus.emit(EVENTS.GRAPH_CHANGED);
      return null;
    } catch (e) {
      return errorMessage(e);
    } finally {
      this.undoing = null;
    }
  }
}

/** PURE. Per-type and per-relation counts from the graph snapshot (fallback for old engines). */
export function schemaCounts(nodes: { type: string }[], edges: { rel: string; kind: string }[]) {
  const types: Record<string, number> = {};
  const rels: Record<string, number> = {};
  for (const n of nodes) types[n.type] = (types[n.type] ?? 0) + 1;
  for (const e of edges) if (e.kind !== "mention") rels[e.rel] = (rels[e.rel] ?? 0) + 1;
  return { types, rels };
}

export const schemaStore = new SchemaStore();
bus.on(EVENTS.MEMORY_SWITCHED, () => {
  schemaStore.view = null;
  schemaStore.topology = null;
  schemaStore.status = "idle";
  return schemaStore.load(true);
});
bus.on(EVENTS.SCHEMA_CHANGED, () => (schemaStore.status === "idle" ? undefined : schemaStore.load(true)));
// per-type counts move with every write (extraction, undo, review): refresh them on the next visit
bus.on(EVENTS.GRAPH_CHANGED, () => {
  schemaStore.stale = true;
});
