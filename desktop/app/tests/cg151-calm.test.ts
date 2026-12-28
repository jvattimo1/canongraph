// cg151 — the page stays calm while CanonGraph is busy with an import.
// Invented names only. Covers: reads joined per (route, parameters), screen-scoped requests, the
// import-time refetch limit, the busy/updating states (no red panel, no address in text, no restart
// offer), the already-in-sync note and a scan of user-facing strings for internal addresses.
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { call, resetFlights } from "../src/lib/api";
import { setTransport, type Transport } from "../src/lib/transport";
import { errorMessage, isAborted, isEngineBusy, plainText } from "../src/lib/errors";
import { flushQuiet, IMPORT_GAP_MS, quiet, setImportProbe } from "../src/lib/quiet";
import { failureOf, importLine, isUpdating, NOTE_STILL, NOTE_UPDATING, QuietRetry, waitDelay } from "../src/lib/calm";
import { leaveScreen, screenSignal } from "../src/lib/scope";
import { isAlreadyWatched } from "../src/lib/stores/folderImport.svelte";
import { library } from "../src/lib/stores/library.svelte";
import { WhatChangedStore } from "../src/lib/stores/whatChanged.svelte";
import { memory } from "../src/lib/stores/memory.svelte";

const SHELL_BUSY =
  "CanonGraph is busy right now — it did not answer /api/v1/documents?limit=200 within 60s. It is working through your files in the background and nothing is lost; it will answer as soon as it can.";

function fake(h: (cmd: string, args?: Record<string, unknown>) => unknown | Promise<unknown>): Transport {
  return {
    kind: "mock",
    async invoke<T>(cmd: string, args?: Record<string, unknown>) {
      return (await h(cmd, args)) as T;
    },
    listen() {},
    onDragDrop() {},
  };
}
const pathOf = (args?: Record<string, unknown>) => String((args as { path?: string })?.path ?? "");

beforeEach(() => resetFlights());

describe("one request per route and parameters", () => {
  it("a second identical read joins the first", async () => {
    let n = 0;
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    setTransport(fake(async () => {
      n++;
      await gate;
      return { documents: [] };
    }));
    const a = call("/api/v1/documents?limit=200");
    const b = call("/api/v1/documents?limit=200");
    release();
    await Promise.all([a, b]);
    expect(n).toBe(1);
  });
  it("different parameters are different requests; a finished read is asked again later", async () => {
    let n = 0;
    setTransport(fake(() => ++n));
    await Promise.all([call("/api/v1/documents?limit=1"), call("/api/v1/documents?limit=2")]);
    expect(n).toBe(2);
    await call("/api/v1/documents?limit=1");
    expect(n).toBe(3);
  });
  it("writes are never joined", async () => {
    let n = 0;
    setTransport(fake(() => ++n));
    await Promise.all([call("/api/v1/redact", { doc_id: "d" }), call("/api/v1/redact", { doc_id: "d" })]);
    expect(n).toBe(2);
  });
  it("a failed read is not remembered", async () => {
    let n = 0;
    setTransport(fake(() => {
      if (++n === 1) throw new Error("boom");
      return "ok";
    }));
    await expect(call("/api/v1/x")).rejects.toThrow("boom");
    await expect(call("/api/v1/x")).resolves.toBe("ok");
  });
  it("leaving the screen drops this caller's result, not the other callers'", async () => {
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    setTransport(fake(async () => {
      await gate;
      return "answer";
    }));
    const signal = screenSignal();
    const mine = call("/api/v1/entity/acme", undefined, { signal });
    const other = call("/api/v1/entity/acme");
    leaveScreen();
    release();
    await expect(mine).rejects.toSatisfy((e) => isAborted(e));
    await expect(other).resolves.toBe("answer");
  });
  it("an already-aborted signal rejects without asking", async () => {
    let n = 0;
    setTransport(fake(() => ++n));
    const c = new AbortController();
    c.abort();
    await expect(call("/api/v1/x", undefined, { signal: c.signal })).rejects.toSatisfy((e) => isAborted(e));
  });
});

describe("refetches while an import runs", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    setImportProbe(() => false);
    flushQuiet();
    vi.useRealTimers();
  });

  it("runs at most once every 30 s while importing, then once more when it finishes", () => {
    setImportProbe(() => true);
    const fn = vi.fn();
    quiet("k", fn, 1500);
    vi.advanceTimersByTime(1600);
    expect(fn).toHaveBeenCalledTimes(1);
    // a change every 2 s for a minute: far fewer runs than changes
    for (let t = 0; t < 60_000; t += 2000) {
      quiet("k", fn, 1500);
      vi.advanceTimersByTime(2000);
    }
    expect(fn.mock.calls.length).toBeLessThanOrEqual(3);
    const before = fn.mock.calls.length;
    quiet("k", fn, 1500); // pending
    flushQuiet(); // the importer calls this when it finishes: the one final fetch
    expect(fn.mock.calls.length).toBe(before + 1);
  });
  it("outside an import it keeps the short wait", () => {
    setImportProbe(() => false);
    const fn = vi.fn();
    quiet("k", fn, 1500);
    vi.advanceTimersByTime(1600);
    quiet("k", fn, 1500);
    vi.advanceTimersByTime(1600);
    expect(fn).toHaveBeenCalledTimes(2);
  });
  it("never starts a second run beside one that has not answered", async () => {
    setImportProbe(() => false);
    let release!: () => void;
    const slow = vi.fn(() => new Promise<void>((r) => (release = r)));
    quiet("slow", slow, 100);
    vi.advanceTimersByTime(150);
    expect(slow).toHaveBeenCalledTimes(1);
    quiet("slow", slow, 100);
    vi.advanceTimersByTime(150);
    expect(slow).toHaveBeenCalledTimes(1); // waits for the first
    release();
    await vi.advanceTimersByTimeAsync(2500);
    expect(slow).toHaveBeenCalledTimes(2);
  });
  it("the gap is 30 seconds", () => {
    expect(IMPORT_GAP_MS).toBe(30_000);
  });
  it("the what-changed store goes through the same limit (no 1.5 s timer of its own)", () => {
    const src = readFileSync(new URL("../src/lib/stores/whatChanged.svelte.ts", import.meta.url), "utf8");
    expect(src).toContain('quiet("whatChanged"');
    expect(src).not.toMatch(/setTimeout\(\(\) => void this\.load\(\), 1500\)/);
  });
});

describe("busy and updating states", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("recognises the busy answers and nothing else", () => {
    expect(isEngineBusy(new Error(SHELL_BUSY))).toBe(true);
    expect(isEngineBusy(new Error('503: {"error":"engine_busy"}'))).toBe(true);
    expect(isEngineBusy(new Error("sidecar unreachable: refused"))).toBe(false);
    expect(failureOf(new Error(SHELL_BUSY), true)).toBe("keep");
    expect(failureOf(new Error(SHELL_BUSY), false)).toBe("wait");
    expect(failureOf(new Error("500: boom"), true)).toBe("error");
  });
  it("reads the engine's updating flag", () => {
    expect(isUpdating({ documents: [], updating: true })).toBe(true);
    expect(isUpdating({ documents: [] })).toBe(false);
    expect(isUpdating(null)).toBe(false);
  });
  it("the quiet retry waits 5, 10, 20 s, then every 30 s, and never stacks", () => {
    expect([1, 2, 3, 4, 5].map(waitDelay)).toEqual([5000, 10000, 20000, 30000, 30000]);
    const run = vi.fn();
    const r = new QuietRetry(run);
    r.schedule();
    r.schedule();
    vi.advanceTimersByTime(5000);
    expect(run).toHaveBeenCalledTimes(1);
    r.schedule();
    vi.advanceTimersByTime(9000);
    expect(run).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(1000);
    expect(run).toHaveBeenCalledTimes(2);
    r.reset();
    expect(r.scheduled).toBe(false);
  });
  it("says how far an import is, in plain words", () => {
    expect(importLine(412, 803)).toBe("412 of 803 files in");
    expect(importLine(0, 1)).toBe("0 of 1 file in");
    expect(importLine(803, 803)).toBeNull();
    expect(importLine(0, 0)).toBeNull();
  });
  it("no internal address and no seconds in any message a person can see", () => {
    for (const e of [SHELL_BUSY, "the engine did not answer /api/v1/subject/undo within 60s", '400: {"error":"bad /api/v1/profiles call within 5s"}']) {
      const t = errorMessage(new Error(e));
      expect(t).not.toMatch(/\/api\//);
      expect(t).not.toMatch(/\d+s\b/);
    }
    expect(plainText(SHELL_BUSY)).not.toContain("/api/");
    expect(errorMessage(new Error(SHELL_BUSY))).toMatch(/busy with your files/);
  });

  it("Library: keeps its documents and shows a quiet note when a refresh is slow", async () => {
    setTransport(fake((_c, a) => {
      if (pathOf(a).startsWith("/api/v1/documents")) return { documents: [{ doc_id: "d1", source: "Harbor deck", findings: { total: 0 } }], total: 1 };
      return {};
    }));
    await library.load();
    expect(library.docs.length).toBe(1);
    resetFlights();
    setTransport(fake(() => {
      throw new Error(SHELL_BUSY);
    }));
    await library.load();
    expect(library.docs.length).toBe(1);
    expect(library.status).toBe("loaded");
    expect(library.error).toBeNull();
    expect(library.waiting).toBe(false);
    expect(library.note).toBe(NOTE_STILL);
  });
  it("Library: the engine's `updating: true` shows the short note and keeps the data", async () => {
    resetFlights();
    setTransport(fake(() => ({ documents: [{ doc_id: "d1", source: "Harbor deck", findings: { total: 0 } }], total: 1, updating: true })));
    await library.load();
    expect(library.note).toBe(NOTE_UPDATING);
    expect(library.docs.length).toBe(1);
    expect(library.status).toBe("loaded");
  });
  it("Library: busy with nothing to show is a waiting state, not an error, and retries by itself", async () => {
    library.docs = [];
    library.note = null;
    resetFlights();
    let n = 0;
    setTransport(fake((_c, a) => {
      if (++n === 1) throw new Error(SHELL_BUSY);
      return pathOf(a).startsWith("/api/v1/documents") ? { documents: [{ doc_id: "d2", source: "Atlas memo", findings: { total: 0 } }], total: 1 } : {};
    }));
    await library.load();
    expect(library.waiting).toBe(true);
    expect(library.status).not.toBe("error");
    expect(library.error).toBeNull();
    await vi.advanceTimersByTimeAsync(5100);
    expect(library.waiting).toBe(false);
    expect(library.docs.map((d) => d.doc_id)).toEqual(["d2"]);
  });
  it("Library: a real failure is still an error", async () => {
    library.docs = [];
    resetFlights();
    setTransport(fake(() => {
      throw new Error("500: broken");
    }));
    await library.load();
    expect(library.status).toBe("error");
    expect(library.waiting).toBe(false);
  });
  it("What changed: keeps its cards and does not show an error when busy", async () => {
    const wc = new WhatChangedStore();
    resetFlights();
    setTransport(fake(() => ({ imports: [{ import_id: "i1" }], conflicts_checked: true })));
    await wc.load();
    expect(wc.imports.length).toBe(1);
    resetFlights();
    setTransport(fake(() => {
      throw new Error(SHELL_BUSY);
    }));
    await wc.load();
    expect(wc.imports.length).toBe(1);
    expect(wc.status).toBe("loaded");
    expect(wc.error).toBeNull();
    expect(wc.note).toBe(NOTE_STILL);
  });
  it("the project list: a busy engine is waiting, not stopped, and offers no restart", async () => {
    resetFlights();
    setTransport(fake(() => {
      throw new Error(SHELL_BUSY);
    }));
    await memory.loadRail();
    expect(memory.engineBusy).toBe(true);
    expect(memory.bootError).toBeNull();
    expect(memory.engineReachable).not.toBe(false);
    const panels = readFileSync(new URL("../src/components/SystemPanels.svelte", import.meta.url), "utf8");
    // the busy panel is its own branch and has no restart button
    const busyBranch = panels.slice(panels.indexOf("{:else if memory.engineBusy"), panels.indexOf("{:else if memory.engineReachable === false"));
    expect(busyBranch).toContain("retryBusy");
    expect(busyBranch).not.toMatch(/restart/i);
  });
});

describe("Restart engine is offered only when the engine is not running or not reachable", () => {
  const panels = readFileSync(new URL("../src/components/SystemPanels.svelte", import.meta.url), "utf8");
  const settings = readFileSync(new URL("../src/screens/Settings.svelte", import.meta.url), "utf8");
  it("Settings shows it only for a stopped or unreachable engine", () => {
    const at = settings.indexOf("memory.restartEngine()");
    expect(settings.slice(at - 260, at)).toMatch(/memory\.engineStopped \|\| memory\.engineReachable === false/);
  });
  it("the error panel for an engine that answered with an error has no restart button", () => {
    expect(panels).toMatch(/\{#if \(memory\.bootErrorStatus \?\? 0\) < 500\}\s*<button[\s\S]{0,120}restartEngine/);
  });
});

describe("folders already kept in sync", () => {
  it("tells the 'overlaps a folder' refusal apart from real failures", () => {
    expect(isAlreadyWatched(new Error("/Users/x/Deals overlaps a folder this project already watches (/Users/x/Deals/2026) — watch one or the other"))).toBe(true);
    expect(isAlreadyWatched(new Error("cannot open that folder: permission denied"))).toBe(false);
  });
  it("the store shows a neutral note for it and the warning only for the others", () => {
    const src = readFileSync(new URL("../src/lib/stores/folderImport.svelte.ts", import.meta.url), "utf8");
    expect(src).toContain('ui.toast("info", already.length === 1 ? "This folder is already kept in sync"');
    expect(src).toContain('ui.toast("warn", "Could not keep that folder in sync"');
    expect(src).toMatch(/if \(isAlreadyWatched\(e\)\) already\.push/);
  });
});

describe("small fixes", () => {
  const read = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
  it("the top bar names Templates and Panels", () => {
    // cg153: the titles moved to lib/places.ts (the top bar shows screenTitle(...))
    const t = read("lib/places.ts");
    expect(t).toContain('templates: "Templates"');
    expect(t).toContain('panels: "Panels"');
    expect(read("components/TopBar.svelte")).toContain("{screenTitle(ui.route.screen)}");
  });
  it("Open connect card goes to the Connections section", () => {
    expect(read("components/HandoffDialog.svelte")).toContain('ui.go("settings", "connections")');
  });
  it("a local model that is off is not shown as a fault, and every status mark has a tooltip", () => {
    // cg153: the three marks are one status chip; its hover text carries all three lines, and a
    // local model that is off is a "Ready" chip (tests/cg153-status-chip.test.ts covers the states)
    const t = read("components/TopBar.svelte");
    expect(read("lib/statusChip.ts")).toContain('i.llm.tone === "off" ? " (optional — answers still work)"');
    expect(t).toContain("title={chipTitle}");
    expect(t).toMatch(/class="chip[^>]*title=\{chipTitle\}/);
    expect(read("lib/statusChip.ts")).toMatch(/const lines = \[engineLine\(i\)\]/);
  });
  it("pointers name places that exist", () => {
    expect(read("screens/Conflicts.svelte")).toContain("Settings → Projects → Source authority");
    expect(read("components/SourceAuthorityPanel.svelte")).not.toContain("Auto-resolved");
    const help = read("components/tutorial/RailHelp.svelte");
    expect(help).not.toContain("6 short steps");
    expect(help).toContain("{tutorial.total} short steps");
  });
});

describe("no internal address in text a person can read", () => {
  const roots = ["components", "screens"].map((d) => join(new URL("../src/", import.meta.url).pathname, d));
  const files: string[] = [];
  const walk = (d: string) => {
    for (const e of readdirSync(d, { withFileTypes: true })) {
      if (e.isDirectory()) walk(join(d, e.name));
      else if (e.name.endsWith(".svelte")) files.push(join(d, e.name));
    }
  };
  roots.forEach(walk);
  it("scans every screen and component: no /api/ in the markup", () => {
    const bad: string[] = [];
    for (const f of files) {
      const src = readFileSync(f, "utf8");
      // markup only: drop the script, style and comments
      const markup = src.replace(/<script[\s\S]*?<\/script>/g, "").replace(/<style[\s\S]*?<\/style>/g, "").replace(/<!--[\s\S]*?-->/g, "");
      if (/\/api\//.test(markup)) bad.push(f);
    }
    expect(bad).toEqual([]);
  });
  it("the waiting and note components carry no address and no seconds", () => {
    for (const f of ["components/Waiting.svelte", "components/QuietNote.svelte"]) {
      const src = readFileSync(new URL(`../src/${f}`, import.meta.url), "utf8");
      expect(src).not.toMatch(/\/api\/|\b\d+\s?s\b/);
    }
    for (const s of [NOTE_STILL, NOTE_UPDATING]) expect(s).not.toMatch(/\/api\/|\d+s\b|engine|restart/i);
  });
});
