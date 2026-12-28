// Domain packs + auto-schema (CanonGraph 2.1 B1): which packs this memory has, why each is on or
// suggested, and the types auto-schema added on its own — each one undoable.

import { packs as api } from "../api";
import { clearPoll, pollTimeout } from "../visibleTimer";
import { retryDelay } from "../backoff";
import { bus, EVENTS } from "../bus";
import { errorMessage } from "../errors";
import { evidencePhrase } from "../autopilot";
import type { AutoSchemaActivity, AutoSchemaPlan, PackPlanRow, PackRow } from "../types";
import { ui } from "./ui.svelte";

export type PackState = "on-auto" | "on" | "suggested" | "off" | "partial";

export interface PackView extends PackRow {
  state: PackState;
  why: string;
  plan: PackPlanRow | null;
  changeId: number | null;
}

class PacksStore {
  rows = $state<PackRow[]>([]);
  autoActivated = $state<string[]>([]);
  activity = $state<AutoSchemaActivity | null>(null);
  plan = $state<AutoSchemaPlan | null>(null);
  status = $state<"idle" | "loading" | "loaded" | "error" | "unsupported">("idle");
  error = $state<string | null>(null);
  busy = $state<string | null>(null);
  confirming = $state<string | null>(null);

  async load() {
    if (this.status === "idle") this.status = "loading";
    try {
      const [p, a] = await Promise.all([api.list(), api.autoActivity().catch(() => null)]);
      this.rows = p.packs ?? [];
      this.autoActivated = p.auto_activated ?? [];
      this.activity = a;
      this.status = "loaded";
      // The plan explains WHY (signals + grounding): a plain GET, readable by every role.
      this.loadPlan();
    } catch (e) {
      if (/^404/.test(String((e as Error)?.message ?? e))) this.status = "unsupported";
      else {
        this.status = "error";
        this.error = errorMessage(e);
      }
    }
  }

  /** cg31: the plan is made in the background on a large memory — `pending` / a failure asks
   * again with back-off (5 s, 10 s … 60 s), never in a tight loop */
  private planTries = 0;
  private planTimer: ReturnType<typeof setTimeout> | null = null;
  loadPlan() {
    if (this.planTimer) return;
    void api
      .plan()
      .then((pl) => {
        if (!pl?.pending) {
          this.plan = pl;
          this.planTries = 0;
          return;
        }
        throw new Error("pending");
      })
      .catch(() => {
        this.planTries++;
        if (this.planTries > 8) return;
        this.planTimer = pollTimeout(() => {
          this.planTimer = null;
          this.loadPlan();
        }, retryDelay(this.planTries));
      });
  }

  get views(): PackView[] {
    const planned = this.plan?.packs?.plan?.packs ?? {};
    const acts = this.activity?.activity ?? [];
    const out = this.rows.map((r) => {
      const pl = planned[r.pack] ?? null;
      const enable = acts.find((a) => a.kind === "pack_enable" && a.reason.startsWith(`pack:enable:${r.pack}`));
      const auto = this.autoActivated.includes(r.pack);
      let state: PackState;
      if (r.status === "active") state = auto ? "on-auto" : "on";
      else if (r.status === "partial") state = "partial";
      else if (pl?.detected && r.status !== "disabled") state = "suggested";
      else state = "off";
      return { ...r, state, why: whyOf(r, state, pl, enable?.reason ?? null), plan: pl, changeId: enable?.change_id ?? null };
    });
    const rank: Record<PackState, number> = { "on-auto": 0, on: 0, partial: 1, suggested: 2, off: 3 };
    return out.sort((a, b) => rank[a.state] - rank[b.state] || a.label.localeCompare(b.label));
  }

  autoTypeFor(type: string) {
    return this.activity?.auto_types?.find((t) => t.type === type) ?? null;
  }

  async set(pack: string, enabled: boolean) {
    this.busy = pack;
    try {
      await api.set(pack, enabled);
      const label = this.rows.find((r) => r.pack === pack)?.label ?? pack;
      ui.toast("ok", enabled ? `${label} turned on` : `${label} turned off`, enabled ? "Its kinds of thing are looked for from now on. Undo any time from Activity." : "Its types are hidden from extraction; the facts found are kept.");
      this.confirming = null;
      bus.emit(EVENTS.SCHEMA_CHANGED, { source: "packs" });
      bus.emit(EVENTS.ACTIVITY_CHANGED, { source: "packs" });
      await this.load();
    } catch (e) {
      ui.toast("danger", "Could not change the pack", errorMessage(e));
    } finally {
      this.busy = null;
    }
  }

  async undoAutoType(changeId: number, type: string) {
    this.busy = type;
    try {
      await api.autoUndo(changeId);
      ui.toast("ok", `Retired ${type.replace(/_/g, " ")}`, "It was added automatically; its facts are kept, hidden, and it can come back.");
      bus.emit(EVENTS.SCHEMA_CHANGED, { source: "packs" });
      bus.emit(EVENTS.ACTIVITY_CHANGED, { source: "packs" });
      await this.load();
    } catch (e) {
      ui.toast("danger", "Could not undo", errorMessage(e));
    } finally {
      this.busy = null;
    }
  }
}

/** PURE-ish. The one sentence under a pack: why it is on, suggested, or off. */
export function whyOf(r: PackRow, state: PackState, pl: PackPlanRow | null, enableReason: string | null): string {
  const docs = pl?.signal_sources ?? pl?.signal_docs?.length ?? 0;
  const across = docs ? ` across ${docs} document${docs === 1 ? "" : "s"}` : "";
  if (state === "on-auto") {
    const why = enableReason ? /\(([^)]*)\)\s*$/.exec(enableReason)?.[1] ?? "" : "";
    const ev = evidencePhrase(why);
    if (ev) return `Turned on automatically — ${ev}${across}.`;
    return "Turned on automatically — your documents are full of its kinds of thing.";
  }
  if (state === "on") return "You turned this on.";
  if (state === "partial") return "Some of its types are on.";
  if (state === "suggested" && pl) {
    const g = pl.grounding;
    const found = g ? Object.entries(g.types).filter(([, v]) => v.spans > 0).map(([k, v]) => `${k} ×${v.spans}`).join(", ") : "";
    const ev = evidencePhrase(found);
    return `Signals${across}${ev ? ` — ${ev}` : ""}, not enough of its kinds yet to turn on by itself.`;
  }
  if (r.status === "disabled") return "Turned off. Its facts are kept, hidden.";
  return "Nothing in your documents calls for it yet.";
}

export const packsStore = new PacksStore();
bus.on(EVENTS.MEMORY_SWITCHED, () => {
  packsStore.status = "idle";
  packsStore.plan = null;
});
bus.on(EVENTS.SCHEMA_CHANGED, (d) => {
  if ((d as { source?: string } | undefined)?.source !== "packs" && packsStore.status === "loaded") void packsStore.load();
});
