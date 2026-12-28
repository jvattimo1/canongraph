// cg221 — the page's follow-ups to the call list's review. Invented names.
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it } from "vitest";
import { resetFlights } from "../src/lib/api";
import { setTransport, type Transport } from "../src/lib/transport";
import { resolveCall, type ListedCall } from "../src/lib/calllist";
import { CallListStore } from "../src/lib/stores/callList.svelte";

const row = (o: Partial<ListedCall>): ListedCall => ({
  id: "a", key: "@a", doc_id: null, job_id: "a", title: "Call", started: "2026-12-03T09:15:00Z", duration_s: 1800, source: "recorded",
  participants: ["Mara Lind"], participants_total: 1, project: null, filed: false, state: "ready", has_summary: false, action_items_open: null, ...o,
});

let calls: { path: string; body?: unknown }[] = [];
let rows: ListedCall[] = [];
function engine() {
  calls = [];
  rows = [row({ id: "u1", key: "@u1", job_id: "u1" }), row({ id: "u2", key: "@u2", job_id: "u2" }),
          row({ id: "f1", key: "tidewater/doc-f1", doc_id: "doc-f1", job_id: "f1", project: "tidewater", filed: true })];
  const t: Transport = {
    kind: "mock",
    async invoke<T>(cmd: string, args?: Record<string, unknown>) {
      const path = String(args?.path);
      const url = new URL(path, "http://mock");
      const body = args?.body as { ids?: string[]; id?: string; project?: string } | undefined;
      calls.push({ path, body });
      if (url.pathname === "/api/v1/calls/all") return { calls: rows, total: rows.length, not_filed: rows.filter((r) => !r.project).length, offset: 0, limit: 50 } as T;
      if (url.pathname === "/api/v1/calls/file") {
        const results = body!.ids!.map((id) => ({ id, ok: true, doc_id: `doc-${id}` }));
        rows = rows.map((r) => (body!.ids!.includes(r.id) ? { ...r, key: `${body!.project}/doc-${r.id}`, doc_id: `doc-${r.id}`, project: body!.project!, filed: true } : r));
        return { project: body!.project, results, filed: results.length, failed: 0 } as T;
      }
      if (url.pathname === "/api/v1/calls/unfile") {
        const r = rows.find((x) => x.id === body!.id)!;
        rows = rows.map((x) => (x === r ? { ...x, key: `@${x.id}`, doc_id: null, project: null, filed: false } : x));
        return { ok: true, job_id: r.id, project: body!.project, doc_id: r.doc_id } as T;
      }
      throw new Error(`unexpected ${url.pathname}`);
    },
    listen() {},
    onDragDrop() {},
  };
  setTransport(t);
}
const lists = () => calls.filter((c) => c.path.startsWith("/api/v1/calls/all")).length;
beforeEach(() => resetFlights());

describe("the page finds a call just filed into a project that is not the open one", () => {
  it("a key naming a known project resolves to that project's document before the list has it", () => {
    expect(resolveCall("tidewater/doc-u1", [], "copperline", ["copperline", "tidewater"])).toEqual({ id: "doc-u1", project: "tidewater", row: null });
    expect(resolveCall("copperline/doc-u1", [], "copperline", ["copperline", "tidewater"])).toEqual({ id: "doc-u1", project: null, row: null });
    // a document id that merely contains a slash is still read in the open project
    expect(resolveCall("old/legacy.vtt", [], "copperline", ["copperline", "tidewater"])).toEqual({ id: "old/legacy.vtt", project: null, row: null });
    // without projects the old behaviour stands
    expect(resolveCall("tidewater/doc-u1", [], "copperline")).toEqual({ id: "tidewater/doc-u1", project: null, row: null });
  });
  it("Calls.svelte hands the project names to the resolver", () => {
    expect(readFileSync("src/screens/Calls.svelte", "utf8")).toMatch(/resolveCall\(want, rows, active, names\)/);
  });
});

describe("filing, moving and taking out reload the list once", () => {
  it("file: one reload, and the answer names where the call is now", async () => {
    engine();
    const S = new CallListStore();
    await S.load();
    const before = lists();
    expect(await S.file("tidewater", ["u1"])).toBe(true);
    await new Promise((r) => setTimeout(r));
    expect(lists() - before).toBe(1);
    expect(S.lastReply?.results[0]).toMatchObject({ id: "u1", doc_id: "doc-u1" });
    expect(S.rows.find((r) => r.id === "u1")?.key).toBe("tidewater/doc-u1");
  });
  it("several at once: one reload, a result per id", async () => {
    engine();
    const S = new CallListStore();
    await S.load();
    const before = lists();
    expect(await S.file("tidewater", ["u1", "u2"])).toBe(true);
    await new Promise((r) => setTimeout(r));
    expect(lists() - before).toBe(1);
    expect(S.lastReply?.results.map((r) => r.id)).toEqual(["u1", "u2"]);
  });
  it("unfile: one reload, and the call is found by its job id as '@id'", async () => {
    engine();
    const S = new CallListStore();
    await S.load();
    const before = lists();
    expect(await S.unfile({ id: "f1", project: "tidewater" })).toBe("f1");
    await new Promise((r) => setTimeout(r));
    expect(lists() - before).toBe(1);
    expect(resolveCall("@f1", S.rows, "copperline", [])?.row?.project).toBeNull();
  });
  it("move: taken out and filed, one reload for the whole move", async () => {
    engine();
    const S = new CallListStore();
    await S.load();
    const before = lists();
    expect(await S.move({ id: "f1", project: "tidewater" }, "copperline")).toBe(true);
    await new Promise((r) => setTimeout(r));
    expect(lists() - before).toBe(1);
    expect(S.rows.find((r) => r.id === "f1")?.key).toBe("copperline/doc-f1");
    expect(S.outcome?.text).toBe("Moved from tidewater to copperline.");
  });
});

describe("filing several at once follows the open call", () => {
  it("the bulk filer opens the call it filed, by its id, in its new project", () => {
    const src = readFileSync("src/screens/Calls.svelte", "utf8");
    const fn = /async function fileBulk\(\)[^{]*\{([\s\S]*?)\n  \}/.exec(src)?.[1] ?? "";
    expect(fn).toMatch(/L\.lastReply\?\.results\.find\(\(r\) => r\.id === open\.slice\(1\)/);
    expect(fn).toMatch(/openId\(`\$\{to\}\/\$\{hit\.doc_id\}`\)/);
  });
});

describe("with the bus listening (the real app)", () => {
  it("a move is still one reload of the list: the filing's own change event does not start another", async () => {
    engine();
    const S = new CallListStore();
    S.start();                                        // the only started store of this file
    await new Promise((r) => setTimeout(r, 5));
    const before = lists();
    expect(await S.move({ id: "f1", project: "tidewater" }, "copperline")).toBe(true);
    await new Promise((r) => setTimeout(r, 5));
    expect(lists() - before).toBe(1);
  });
});

describe("the summary control says the truth", async () => {
  const { modelWritesFor, writeButton } = await import("../src/lib/recorder");
  const st = (provider: string | null, own: boolean, map: Record<string, boolean> = {}) => ({
    writer: { choice: null, provider, source: "chosen", label: "Claude Code", agreed: [], builtin_label: "Built-in (no model)" },
    memory: { instructions: "", layout: "auto" as const, no_model: own }, memory_no_model: map,
  });
  it("a model writes for the call's own project unless that project says no model", () => {
    expect(modelWritesFor(st("claude-code", false), null)).toBe(true);
    expect(modelWritesFor(st("claude-code", false, { tidewater: true }), "tidewater")).toBe(false);
    expect(modelWritesFor(st("claude-code", true, { tidewater: false }), "tidewater")).toBe(true);
    expect(modelWritesFor(st(null, false), null)).toBe(false);          // the built-in summary chosen
  });
  it("the one button is Write summary, Try again or Write it again, and none while it is being written", () => {
    const w = (over: object = {}) => ({ will_send: true, provider: "claude-code", label: "Claude Code", code: "ready", note: null, choose: false, retry: false, disclosure: null, builtin_label: "", ...over });
    expect(writeButton({ engine: "rules", writer: w() as never, note: null })).toBe("Write summary");
    expect(writeButton({ engine: "rules", writer: w({ retry: true, code: "not-ready" }) as never, note: "Claude Code is not ready" })).toBe("Try again");
    expect(writeButton({ engine: "claude", writer: w() as never, note: null })).toBe("Write it again");
    expect(writeButton({ engine: "rules", writer: w({ choose: true, will_send: false }) as never, note: null })).toBeNull();
    expect(writeButton({ engine: "rules", writer: w() as never, note: null, running: true })).toBeNull();
    expect(writeButton({ engine: "rules", writer: w({ will_send: false, code: "project-off" }) as never, note: "x" })).toBeNull();
  });
  it("the page reads the engine's answer for the call, not the open project's switch", () => {
    const src = readFileSync("src/components/CallSummary.svelte", "utf8");
    expect(src).toMatch(/data\?\.writer/);
    expect(src).not.toMatch(/claudeSummaryFor/);
  });
  it("Settings has no switch for calls not yet filed any more: one choice, and a way back for one turned off before", () => {
    const src = readFileSync("src/components/RecordingSettings.svelte", "utf8");
    expect(src).not.toMatch(/unfiled_summaries/);
    expect(src).toMatch(/data-testid="unfiled-no-model-clear"/);
  });
});
