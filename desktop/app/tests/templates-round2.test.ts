// 25 Dec 2026, second round: what the independent review found in the path's store. Invented names only.
import { beforeEach, describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { setTransport } from "../src/lib/transport";
import { MakeStore } from "../src/lib/stores/make.svelte";
import { memory } from "../src/lib/stores/memory.svelte";
import { keptLine, needsLook, sourceMarksFor } from "../src/lib/templates";
import type { AgentRow } from "../src/lib/types";

const src = (p: string) => readFileSync(join(__dirname, "..", "src", p), "utf8");
const claude: AgentRow = { id: "claude-code", name: "Claude Code", wired: true, launchable: true, cli_path: "/Users/demo/.local/bin/claude", config_path: "/Users/demo/.claude.json" };
interface Call { cmd: string; path?: string; body?: Record<string, unknown>; prompt?: string }
const calls: Call[] = [];
let gate: Record<string, (() => void) | undefined>;
let hold: string | null;
let kind = "pptx";
const tick = () => new Promise((r) => setTimeout(r, 5));
beforeEach(() => {
  calls.length = 0; gate = {}; hold = null; kind = "pptx"; memory.active = "larch";
  setTransport({ kind: "mock", listen() {}, onDragDrop() {}, invoke: (async (cmd: string, args: Record<string, never>) => {
    const c = { cmd, ...(args as object) } as Call;
    calls.push(c);
    const what = c.path?.endsWith("/request") ? "request" : cmd;
    if (hold === what) await new Promise<void>((r) => (gate[what] = r));
    if (c.path?.endsWith("/look-up")) return { template: c.body!.name, kind, version: "v1", project: "larch", more: 0, next: null, sample: true, empty: false,
      parts: [["s:1", "found"], ["s:2", "none"], ["s:3", "skipped"]].map(([id, status]) => ({ id, label: id, place: "", status })) };
    if (what === "request") return { request: `NOTE=${c.body!.note} OUT=${c.body!.leave_out} MARKS=${c.body!.source_marks}` };
    return {};
  }) as never });
});
const launched = () => calls.find((c) => c.cmd === "cg_launch_agent")?.prompt;

describe("what is sent is what is on the page", () => {
  it("a note and a part changed while the request was being written are in it", async () => {
    const M = new MakeStore();
    await M.start("a");
    M.setNote("old");
    hold = "request";
    const p = M.showRequest();
    await tick();
    M.setNote("new note");
    M.setIncluded("s:2", false);
    hold = null;
    gate.request!();
    await p;
    expect(M.request).toBe("NOTE=new note OUT=s:2 MARKS=false");
    await M.send(claude);
    expect(launched()).toBe("NOTE=new note OUT=s:2 MARKS=false");
  });
  it("a hand-over that ends under another sample says nothing there", async () => {
    const M = new MakeStore();
    await M.start("a");
    hold = "cg_launch_agent";
    const p = M.send(claude);
    await tick();
    hold = null;
    await M.start("b");
    gate.cg_launch_agent!();
    await p;
    expect(M.sample).toBe("b");
    expect(M.sent).toBeNull();
    expect(M.error).toBeNull();
  });
  it("sends what was not found and not looked up as hints", async () => {
    const M = new MakeStore();
    await M.start("a");
    await M.showRequest();
    expect(calls.find((c) => c.path?.endsWith("/request"))!.body).toMatchObject({ not_found: ["s:2"], not_looked: ["s:3"] });
  });
});

describe("source numbers on the pages", () => {
  it("is off for a deck, on for a document, and the person's choice wins", async () => {
    expect([sourceMarksFor("pptx"), sourceMarksFor("docx"), sourceMarksFor("text")]).toEqual([false, true, true]);
    const M = new MakeStore();
    await M.start("a");
    expect(M.marks).toBe(false);
    M.setMarks(true);
    await M.showRequest();
    expect(M.request).toContain("MARKS=true");
    M.setMarks(false);
    expect(M.request).toBeNull();
    kind = "docx";
    await M.start("b");
    expect(M.marks).toBe(true);
  });
});

describe("the list of made files", () => {
  it("a file with things that could not be changed needs a look", () => {
    expect(needsLook({ valid: true, look: true })).toBe(true);
    expect(needsLook({ valid: false })).toBe(true);
    expect(needsLook({ valid: true })).toBe(false);
  });
  it("pictures and charts kept from the sample are one quiet line", () => {
    expect(keptLine({ kept_pictures: 3, kept_charts: 1 })).toBe("Check 3 pictures and 1 chart kept from the sample");
    expect(keptLine({ kept_pictures: 1 })).toBe("Check 1 picture kept from the sample");
    expect(keptLine({ kept_charts: 2 })).toBe("Check 2 charts kept from the sample");
    expect(keptLine({})).toBe("");
    expect(src("components/templates/MadeList.svelte")).toContain("keptLine(o)");
  });
  it("earlier versions are offered to open, and the remove question takes the focus", () => {
    expect(src("components/templates/MadeList.svelte")).toMatch(/o\.earlier/);
    expect(src("screens/Templates.svelte")).toMatch(/alertdialog[^>]*use:takeFocus/);
  });
});
