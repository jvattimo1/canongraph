// CanonGraph 2.1 "Autopilot": the activity feed (write → show → undo). Live: any write the /changes poller sees refreshes the feed, so a pass
// finishing on a watched folder shows up here without a click.

import { untrack } from "svelte";
import { autopilot as api, packs as packsApi } from "../api";
import { bus, EVENTS } from "../bus";
import { conflictsShown } from "../features";
import { quiet } from "../quiet";
import { failureOf, isUpdating, NOTE_STILL, NOTE_UPDATING, QuietRetry } from "../calm";
import { errorMessage, parseCallError } from "../errors";
import { mergeFeed, type FeedItem } from "../autopilot";
import type { ActivityEntry, AutoSchemaEntry } from "../types";
import { ui } from "./ui.svelte";
import { memory } from "./memory.svelte";

const SEEN_KEY = "cg.activity.seen";

function readJSON<T>(key: string, fallback: T): T {
  try {
    const v = localStorage.getItem(key);
    return v ? (JSON.parse(v) as T) : fallback;
  } catch {
    return fallback;
  }
}
function writeJSON(key: string, v: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify(v));
  } catch {
    /* preference only */
  }
}

class AutopilotStore {
  entries = $state<ActivityEntry[]>([]);
  schemaEntries = $state<AutoSchemaEntry[]>([]);
  head = $state<number | null>(null);
  status = $state<"idle" | "loading" | "loaded" | "error">("idle");
  error = $state<string | null>(null);
  /** cg151: busy with nothing to show yet (calm waiting state); `note`: quiet line over the last known feed */
  waiting = $state(false);
  note = $state<string | null>(null);
  private retry = new QuietRetry(() => this.load(true));
  /** false once the engine 404s /activity — it predates 2.1 */
  supported = $state<boolean | null>(null);
  /** group ids currently being undone */
  undoing = $state<Set<string>>(new Set());

  /** per memory: the event head the person last looked at (daily brief + unread dot) */
  seen = $state<Record<string, number>>(readJSON(SEEN_KEY, {}));

  private loading: Promise<void> | null = null;

  get items(): FeedItem[] {
    return mergeFeed(this.entries, this.schemaEntries);
  }

  get lastSeen(): number | null {
    return this.seen[memory.active ?? ""] ?? null;
  }

  /** entries written since the person last opened the feed */
  get unread(): number {
    const s = this.lastSeen;
    if (s == null) return 0;
    return this.entries.filter((e) => (e.last_event_id ?? 0) > s && e.kind !== "spotcheck" && e.kind !== "undo" && (conflictsShown() || e.kind !== "consistency")).length;
  }

  async load(force = false) {
    if (this.loading && !force) return this.loading;
    this.loading = (async () => {
      if (this.status !== "loaded") this.status = "loading";
      try {
        const [feed, sch] = await Promise.all([
          api.activity(null, 80),
          packsApi.autoActivity().catch(() => null),
        ]);
        this.entries = feed.entries ?? [];
        this.head = feed.head ?? null;
        this.schemaEntries = sch?.activity ?? [];
        this.noticeCoreMove();
        this.supported = true;
        this.status = "loaded";
        this.error = null;
        this.waiting = false;
        this.note = isUpdating(feed) ? NOTE_UPDATING : null;
        this.retry.reset();
        const key = memory.active ?? "";
        if (this.seen[key] == null && this.head != null) this.markSeen(this.head);
      } catch (e) {
        if (parseCallError(e).status === 404) {
          this.supported = false;
          this.status = "loaded";
        } else {
          const how = failureOf(e, this.entries.length > 0);
          if (how === "keep") {
            this.status = "loaded";
            this.note = NOTE_STILL;
            this.retry.schedule();
          } else if (how === "wait") {
            this.status = "loading";
            this.waiting = true;
            this.error = null;
            this.retry.schedule();
          } else {
            this.status = "error";
            this.error = errorMessage(e);
            this.waiting = false;
          }
        }
      } finally {
        this.loading = null;
      }
    })();
    return this.loading;
  }

  retryNow() {
    this.retry.cancel();
    return this.load(true);
  }

  markSeen(head = this.head) {
    if (head == null) return;
    const key = memory.active ?? "";
    if (untrack(() => this.seen[key]) === head) return;
    this.seen = { ...untrack(() => this.seen), [key]: head };
    writeJSON(SEEN_KEY, this.seen);
  }

  /** cg80: take back one automatic merge; the two records come back and are never merged
   *  automatically again (asked only if a new document suggests it). */
  async undoMerge(item: FeedItem, mergeEventId: number): Promise<boolean> {
    const key = `${item.id}#${mergeEventId}`;
    this.undoing = new Set([...this.undoing, key]);
    try {
      await api.undoMerge(item.id, mergeEventId);
      ui.toast("ok", "Merge undone", "The two records are separate again and won't be merged automatically.");
      bus.emit(EVENTS.GRAPH_CHANGED, { source: "activity" });
      bus.emit(EVENTS.PROPOSALS_CHANGED, { source: "activity" });
      await this.load(true);
      return true;
    } catch (e) {
      ui.toast("danger", "Could not undo", errorMessage(e));
      return false;
    } finally {
      const s = new Set(this.undoing);
      s.delete(key);
      this.undoing = s;
    }
  }

  /** cg80 review I7: a move onto the universal core is told ONCE per memory (then it lives in
   *  Activity with its one-click restore). */
  noticeCoreMove() {
    const c = this.schemaEntries.find((x) => x.kind === "core_moved" && x.undoable);
    if (!c) return;
    const key = `cg.coreMoveSeen:${memory.active ?? ""}:${c.change_id}`;
    try {
      if (localStorage.getItem(key)) return;
      localStorage.setItem(key, "1");
    } catch {
      return;
    }
    const q = (c.quieted ?? []).join(", ");
    ui.toast("info", "Tagging simplified", `${q || "Generic kinds"} are no longer tagged from new documents; nothing was deleted. Restore it from Activity in one click.`, 12000);
  }

  async undo(item: FeedItem): Promise<boolean> {
    const id = item.id;
    this.undoing = new Set([...this.undoing, id]);
    try {
      if (item.source === "schema" && item.schema) {
        await packsApi.autoUndo(item.schema.change_id);
        if (item.schema.kind === "core_moved") ui.toast("ok", "Restored", "Those kinds are tagged from documents again.");
        else ui.toast("ok", "Undone", "The schema change was reverted — it is in Schema → History.");
        bus.emit(EVENTS.SCHEMA_CHANGED, { source: "activity" });
      } else {
        const r = await api.undo(id);
        ui.toast("ok", "Undone", r.undone ? "Removed exactly what it added." : (r.reason ?? "Nothing left to undo."));
        bus.emit(EVENTS.GRAPH_CHANGED, { source: "activity" });
        bus.emit(EVENTS.PROPOSALS_CHANGED, { source: "activity" });
      }
      await this.load(true);
      return true;
    } catch (e) {
      ui.toast("danger", "Could not undo", errorMessage(e));
      return false;
    } finally {
      const s = new Set(this.undoing);
      s.delete(id);
      this.undoing = s;
    }
  }

  reset() {
    this.entries = [];
    this.schemaEntries = [];
    this.status = "idle";
    this.supported = null;
  }
}

export const autopilotStore = new AutopilotStore();

const refresh = () => quiet("activity", () => autopilotStore.load(true), 400);
bus.on(EVENTS.ACTIVITY_CHANGED, refresh);
bus.on(EVENTS.MEMORY_SWITCHED, () => {
  autopilotStore.reset();
  return autopilotStore.load(true);
});
