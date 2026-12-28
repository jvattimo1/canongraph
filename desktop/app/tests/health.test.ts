import { describe, expect, it } from "vitest";
import { setTransport, type Transport } from "../src/lib/transport";
import {
  fixFor, fixResultText, healthApi, healthLabel, healthTone, mergeProblems, mergedStatus, needsConfirm, unwatched,
  type HealthSignal, type HealthSnapshot,
} from "../src/lib/health";
import type { WatchView } from "../src/lib/watch";
import { mockHealth } from "../src/mocks/health";

function view(id: string, state: WatchView["status"]["state"], paused = false): WatchView {
  return {
    id, path: "/x/" + id, memory: "work", kind: "folder", paused, added_at_ms: 0, max_files: 1000, max_file_mb: 200,
    over_cap_ok: false,
    status: { state, detail: null, tracked: 1, missing: 0, waiting_download: 0, pending: 0, found: 1, too_large: [], last_activity_ms: null },
  };
}

const sig = (key: string, level: HealthSignal["level"], fix?: HealthSignal["fix"]): HealthSignal =>
  ({ key, level, title: key, detail: "", fix });

function snap(problems: HealthSignal[], status: HealthSnapshot["status"] = problems.length ? "warn" : "ok"): HealthSnapshot {
  return { status, signals: problems, problems };
}

describe("health presentation", () => {
  it("maps levels to the app's status tones and hides the dot while starting", () => {
    expect(healthTone("ok")).toBe("ok");
    expect(healthTone("warn")).toBe("warn");
    expect(healthTone("alert")).toBe("danger");
    expect(healthTone("starting")).toBeNull();
    expect(healthTone(null)).toBeNull();
    expect(healthLabel("alert", 1)).toBe("Health: 1 thing to look at");
    expect(healthLabel("ok")).toBe("Health: all clear");
  });

  it("offers the engine's fix only for a problem, and only a known one", () => {
    expect(fixFor(sig("database", "warn", "compact_database"))).toBe("compact_database");
    expect(fixFor(sig("database", "ok", "compact_database"))).toBeNull();
    expect(fixFor({ ...sig("x", "warn"), fix: "rm_rf" as never })).toBeNull();
    expect(needsConfirm("compact_database")).toBe(true);
    expect(needsConfirm("retry_failed")).toBe(false);
  });

  it("merges the shell's unwatched folders in as ONE sources problem, worst first", () => {
    const ws = [view("a", "watching"), view("b", "missing_root"), view("c", "no_access"), view("d", "error", true)];
    expect(unwatched(ws).map((w) => w.id)).toEqual(["b", "c"]); // a paused folder is the person's choice
    const merged = mergeProblems(snap([sig("backlog", "warn"), sig("stalled", "alert", "restart_worker")]), ws);
    expect(merged.map((p) => p.key)).toEqual(["stalled", "backlog", "sources"]);
    const src = merged.find((p) => p.key === "sources")!;
    expect(src.fix).toBe("reconnect_source");
    expect(src.title).toBe("2 watched folders are not being watched");
    expect(src.detail).toContain("permission");
    // the engine already reported sources: not duplicated
    expect(mergeProblems(snap([sig("sources", "warn", "reconnect_source")]), ws).filter((p) => p.key === "sources")).toHaveLength(1);
  });

  it("raises the overall status when only the shell sees a problem", () => {
    expect(mergedStatus(snap([]), [view("b", "missing_root")])).toBe("warn");
    expect(mergedStatus(snap([]), [])).toBe("ok");
    expect(mergedStatus(snap([], "starting"), [])).toBe("starting");
    expect(mergedStatus(snap([sig("models", "alert")], "alert"), [])).toBe("alert");
    expect(mergedStatus(null, [])).toBeNull();
  });

  it("says what each fix did in a sentence", () => {
    expect(fixResultText("retry_failed", { action: "retry_failed", retried: 3 })).toBe("3 files queued again.");
    expect(fixResultText("retry_failed", { action: "retry_failed", retried: 0 })).toBe("Nothing to retry.");
    expect(fixResultText("reconnect_source", { resumed: 1 })).toBe("Asked 1 folder to reconnect.");
    expect(fixResultText("restart_worker", { action: "restart_worker", restarted: 0, note: "x" })).toContain("Nothing to restart");
  });

  it("calls the engine's two routes through cg_call", async () => {
    const calls: unknown[] = [];
    const t: Transport = {
      invoke: async <T,>(cmd: string, args?: Record<string, unknown>) => {
        calls.push([cmd, args]);
        return (args?.path === "/api/v1/health?graph=0" ? mockHealth(true) : { action: "pause_extraction", paused: true }) as T;
      },
      listen: async () => () => {},
      onDragDrop: async () => () => {},
    } as unknown as Transport;
    setTransport(t);
    const h = await healthApi.get();
    expect(h.status).toBe("alert");
    expect(h.problems.map((p) => p.key)).toEqual(["database", "import_failures", "stalled"]);
    await healthApi.fix("pause_extraction");
    expect(calls).toEqual([
      ["cg_call", { path: "/api/v1/health?graph=0" }],
      ["cg_call", { path: "/api/v1/health/fix", body: { action: "pause_extraction" } }],
    ]);
  });

  it("the preview fixture is healthy unless asked otherwise", () => {
    expect(mockHealth(false).status).toBe("ok");
    expect(mockHealth(false).signals).toHaveLength(10);
  });
});
