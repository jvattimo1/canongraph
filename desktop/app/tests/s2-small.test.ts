// s2 item 5: the smaller confirmed ones.
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { citeGroups, focusRowsOf } from "../src/lib/tablecite";
import type { CellCitation } from "../src/lib/types";

const compact = (cell: string, column = "Total") => ({ cell, column, raw: "12", src_col: "C", span: [0, 2], src: "x" }) as unknown as CellCitation;
const full = (row: number, cell: string) => ({ ...compact(cell), table: "larch_t", row }) as CellCitation;

describe("s2 Ask table answer: a citation with no row", () => {
  it("groups by cell reference and highlights no row", () => {
    const g = citeGroups([compact("B7"), compact("C7", "Net")]);
    expect(g.map((x) => x.label)).toEqual(["cell B7", "cell C7"]);
    expect(g.every((x) => x.row === null)).toBe(true);
    expect(focusRowsOf([compact("B7")])).toEqual([]);
  });
  it("keeps the row form when the citation has a row", () => {
    const g = citeGroups([full(4, "B4"), full(4, "C4"), full(9, "B9")]);
    expect(g.map((x) => x.label)).toEqual(["row 4", "row 9"]);
    expect(focusRowsOf([full(4, "B4"), full(4, "C4"), full(9, "B9"), compact("Z1")])).toEqual([4, 9]);
  });
  it("the Ask screen draws the groups from the helper, never from c.row directly", () => {
    // (the screen itself needs a WebGL context to import, so this reads its source)
    const src = readFileSync(new URL("../src/screens/Ask.svelte", import.meta.url), "utf8");
    expect(src).toContain("citeGroups(row.citations)");
    expect(src).toContain("focusRowsOf(");
    expect(src).not.toMatch(/row \{rn\}/);
    expect(src).not.toMatch(/c\.row\)\)/);
  });
});

// ---- the rail ------------------------------------------------------------------------------------
import { memory } from "../src/lib/stores/memory.svelte";
import { resetFlights } from "../src/lib/api";
import { setTransport, type Transport } from "../src/lib/transport";

describe("s2 a failed rail refresh", () => {
  it("one failure keeps the project list and the engine reachable; three in a row is an outage", async () => {
    let fail = false;
    const t: Transport = {
      kind: "mock", listen() {}, onDragDrop() {},
      async invoke<T>(_c: string, args?: Record<string, unknown>) {
        const path = String(args?.path ?? "");
        if (fail) throw new Error('500: {"error":"the engine hit a snag"}');
        if (path.startsWith("/api/v1/profiles")) return { active: "Larch", profiles: ["Larch", "Alder"] } as T;
        if (path.startsWith("/api/v1/memory_status")) return { memories: [{ name: "Larch", status: "open" }, { name: "Alder", status: "open" }] } as T;
        return {} as T;
      },
    };
    setTransport(t);
    resetFlights();
    await memory.loadRail();
    expect(memory.memories.length).toBe(2);
    expect(memory.engineReachable).toBe(true);
    fail = true;
    for (const i of [1, 2]) {
      resetFlights();
      await memory.loadRail();
      expect(memory.memories.length, `failure ${i}`).toBe(2);
      expect(memory.engineReachable, `failure ${i}`).toBe(true);
      expect(memory.bootError, `failure ${i}`).toBeNull();
    }
    resetFlights();
    await memory.loadRail();
    expect(memory.engineReachable).toBe(false);
    expect(memory.memories).toEqual([]);
  }, 20000);
});

// ---- the record shortcut ------------------------------------------------------------------------
import { RecorderStore } from "../src/lib/stores/recorder.svelte";
import { library } from "../src/lib/stores/library.svelte";
import { briefingStore } from "../src/lib/stores/briefing.svelte";
import { vi, beforeEach, afterEach } from "vitest";

describe("s2 the record shortcut", () => {
  const SETTINGS = { enabled: true, consent_ack_at: 1789394585, user_name: "Priya Rao", live_transcript: true, shortcut: true, calendar: false, mic_offer: true, summary_model: "haiku", summary_budget_usd: 0.5, keep_audio: false, transcription: { enabled: true, installed: true }, claude: { ready: false, why: "x" }, writer: { choice: null, provider: null, source: "none", label: "Built-in", agreed: [], builtin_label: "Built-in" }, unfiled: { no_model: false, daily_limit: 40 }, memory: { instructions: "", layout: "management", no_model: false }, layouts: [] };
  const IDLE = { phase: "idle", session_id: null, title: null, memory: null, layout: null, consent_told: false, elapsed_s: 0, mic: null, system: null, notes: 0, shortcut: null, calendar: false };

  function rig() {
    const starts: unknown[] = [];
    let release!: () => void;
    const hold = new Promise<void>((r) => (release = r));
    const listeners = new Map<string, (p: unknown) => void>();
    let recording = false;
    setTransport({
      kind: "mock", onDragDrop() {}, listen(ev, cb) { listeners.set(ev, cb); },
      async invoke<T>(cmd: string, args?: Record<string, unknown>) {
        if (cmd === "cg_call") return (String(args?.path).includes("recording/settings") ? SETTINGS : { jobs: [] }) as T;
        if (cmd === "cg_rec_status") return { ...IDLE, phase: recording ? "recording" : "idle" } as T;
        if (cmd === "cg_rec_pending") return [] as T;
        if (cmd === "cg_rec_permissions") return { microphone: "not_determined", system_audio_supported: true } as T;
        if (cmd === "cg_rec_request_mic") { await hold; return {} as T; }
        if (cmd === "cg_rec_start") {
          starts.push(args);
          if (recording) throw new Error("a recording is already running");
          recording = true;
          return { ...IDLE, phase: "recording", session_id: "s1", title: "x" } as T;
        }
        return null as T;
      },
    });
    return { starts, release, listeners };
  }

  it("a second press while the first start is waiting (the microphone prompt) is not a second start", async () => {
    const r = rig();
    const s = new RecorderStore();
    s.start();
    await new Promise((x) => setTimeout(x, 20));
    const first = s.record();
    await new Promise((x) => setTimeout(x, 5));
    const second = s.record(); // the shortcut pressed again
    r.listeners.get("rec://shortcut")?.(undefined); // and by the global shortcut
    r.release();
    await Promise.all([first, second]);
    await new Promise((x) => setTimeout(x, 20));
    expect(r.starts.length).toBe(1);
    expect(s.error).toBeNull();
    expect(s.status.phase).toBe("recording");
  });

  it("a refusal 'already running' re-reads the state and shows no error", async () => {
    const r = rig();
    const s = new RecorderStore();
    s.start();
    await new Promise((x) => setTimeout(x, 20));
    r.release();
    await s.record();
    expect(s.status.phase).toBe("recording");
    s.status = { ...s.status, phase: "idle" } as never; // the page's view lagged behind the shell
    await s.record();
    expect(s.error).toBeNull();
    expect(s.status.phase).toBe("recording");
  });

  it("'already running' goes through onStatus so the live poll starts", async () => {
    const r = rig();
    const s = new RecorderStore();
    s.start();
    await new Promise((x) => setTimeout(x, 20));
    r.release();
    await s.record();
    s.status = { ...s.status, phase: "idle" } as never;
    const poll = vi.spyOn(s as never, "pollLive");
    await s.record();
    expect(poll).toHaveBeenCalled();
  });
});

describe("s2 the Remove-document dialog can retry", () => {
  let fail = true;
  let forgets = 0;
  beforeEach(() => {
    fail = true; forgets = 0;
    setTransport({
      kind: "mock", onDragDrop() {}, listen() {},
      async invoke<T>(_c: string, args?: Record<string, unknown>) {
        const path = String(args?.path);
        if (path.includes("removal_preview")) return { will_retract: ["a fact"], will_retract_count: 1, will_keep_count: 0, caveat: null } as T;
        if (path.endsWith("/forget")) { forgets++; if (fail) throw new Error("500: busy"); return {} as T; }
        return {} as T;
      },
    });
    library.removal = null;
  });

  it("after a failed removal the red button tries again", async () => {
    await library.previewRemoval("larch.md");
    expect(await library.confirmRemoval()).toBe(false);
    expect(library.removal?.status).toBe("error");
    fail = false;
    expect(await library.confirmRemoval()).toBe(true);
    expect(forgets).toBe(2);
  });

  it("after a failed preview the button asks for the preview again", async () => {
    let n = 0;
    setTransport({
      kind: "mock", onDragDrop() {}, listen() {},
      async invoke<T>(_c: string, args?: Record<string, unknown>) {
        if (String(args?.path).includes("removal_preview")) { if (++n === 1) throw new Error("500: busy"); return { will_retract: [], will_retract_count: 0, will_keep_count: 0, caveat: null } as T; }
        return {} as T;
      },
    });
    await library.previewRemoval("larch.md");
    expect(library.removal?.status).toBe("error");
    await library.confirmRemoval();
    expect(library.removal?.status).toBe("loaded");
  });

  it("Escape or a click outside while it is removing does not dismiss it", async () => {
    await library.previewRemoval("larch.md");
    library.removal = { ...library.removal!, status: "removing" };
    library.cancelRemoval();
    expect(library.removal?.status).toBe("removing");
  });
});

describe("s2 the Briefing poll", () => {
  beforeEach(() => { vi.useFakeTimers(); resetFlights(); });
  afterEach(() => { vi.useRealTimers(); });

  const preparing = { header: { project: "Larch", since: null, as_of: "2026-11-30T13:52:00Z", coverage: { read: 1, total: 4 }, state: "preparing", rules_only: true }, arrived: [], disagrees: [], still_open: [], more_open: 0, possible: 0, earlier: null, working: { stage: "reading", done: 1, total: 4 } };

  it("stops when the person leaves the screen", async () => {
    let reads = 0;
    setTransport({ kind: "mock", onDragDrop() {}, listen() {}, async invoke<T>(_c: string, args?: Record<string, unknown>) { if (String(args?.path).includes("/briefing")) reads++; return preparing as T; } });
    briefingStore.start();
    await vi.advanceTimersByTimeAsync(100);
    const afterFirst = reads;
    await vi.advanceTimersByTimeAsync(31_000);
    expect(reads).toBeGreaterThan(afterFirst); // polling while on the screen
    briefingStore.stop();
    const left = reads;
    await vi.advanceTimersByTimeAsync(120_000);
    expect(reads).toBe(left);
  });
});

describe("s2 round 2 the Briefing poll counts its viewers", () => {
  beforeEach(() => { vi.useFakeTimers(); resetFlights(); });
  afterEach(() => { vi.useRealTimers(); });
  const live = { header: { project: "Larch", since: null, as_of: "2026-11-30T13:52:00Z", coverage: { read: 1, total: 4 }, state: "preparing", rules_only: true }, arrived: [], disagrees: [], still_open: [], more_open: 0, possible: 0, earlier: null, working: { stage: "reading", done: 1, total: 4 } };

  it("one viewer leaving keeps the poll; the last one leaving stops it", async () => {
    let reads = 0;
    setTransport({ kind: "mock", onDragDrop() {}, listen() {}, async invoke<T>(_c: string, args?: Record<string, unknown>) { if (String(args?.path).includes("/briefing")) reads++; return live as T; } });
    briefingStore.start("rail");
    briefingStore.start("briefing");
    await vi.advanceTimersByTimeAsync(100);
    briefingStore.stop("briefing"); // the person leaves the Briefing screen; the rail still shows the count
    const afterLeave = reads;
    await vi.advanceTimersByTimeAsync(31_000);
    expect(reads).toBeGreaterThan(afterLeave);
    briefingStore.stop("rail");
    const last = reads;
    await vi.advanceTimersByTimeAsync(120_000);
    expect(reads).toBe(last);
  });

  it("a viewer arriving after everyone left starts the reading again", async () => {
    let reads = 0;
    setTransport({ kind: "mock", onDragDrop() {}, listen() {}, async invoke<T>(_c: string, args?: Record<string, unknown>) { if (String(args?.path).includes("/briefing")) reads++; return live as T; } });
    briefingStore.start("a");
    await vi.advanceTimersByTimeAsync(100);
    briefingStore.stop("a");
    const before = reads;
    briefingStore.start("b");
    await vi.advanceTimersByTimeAsync(31_000);
    expect(reads).toBeGreaterThan(before + 1);
    briefingStore.stop("b");
  });
});
