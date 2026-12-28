// 25 Dec 2026: Templates as one path (sample, project, what will be filled, create). Invented names only.
import { beforeEach, describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { setTransport } from "../src/lib/transport";
import { MakeStore } from "../src/lib/stores/make.svelte";
import { memory } from "../src/lib/stores/memory.svelte";
import { library } from "../src/lib/stores/library.svelte";
import { templatesStore } from "../src/lib/stores/templates.svelte";
import { groupParts, handOverFailure, lookSummary, madeFrom, mergeLook, type LookUp, type OutputRow, type SamplePart } from "../src/lib/templates";
import { screenText } from "./screenText";
import type { AgentRow } from "../src/lib/types";

const src = (p: string) => readFileSync(join(__dirname, "..", "src", p), "utf8");
const part = (id: string, status: SamplePart["status"], over: Partial<SamplePart> = {}): SamplePart => ({ id, label: `Part ${id}`, place: "", status, ...over });
const look = (parts: SamplePart[], over: Partial<LookUp> = {}): LookUp => ({ template: "alder-deck", kind: "pptx", version: "v1", project: "larch", parts, more: 0, next: null, sample: true, empty: false, ...over });
const claude: AgentRow = { id: "claude-code", name: "Claude Code", wired: true, launchable: true, cli_path: "/Users/demo/.local/bin/claude", config_path: "/Users/demo/.claude.json" };
const desk: AgentRow = { id: "claude-desktop", name: "Claude Desktop", wired: true, launchable: false, openable: true, cli_path: null, config_path: "/Users/demo/x.json" };

type Call = { cmd: string; path?: string; body?: Record<string, unknown>; args?: Record<string, unknown> };
const calls: Call[] = [];
let answer: (c: Call) => unknown;
beforeEach(() => {
  calls.length = 0;
  memory.active = "larch";
  templatesStore.outputs = [];
  answer = (c) => (c.path?.endsWith("/look-up") ? look([part("s:1", "found"), part("s:2", "none")]) : c.path?.endsWith("/request") ? { request: "Make a new deck" } : {});
  setTransport({
    kind: "mock", listen() {}, onDragDrop() {},
    invoke: (async (cmd: string, args?: Record<string, unknown>) => {
      const c = { cmd, path: args?.path as string, body: args?.body as Record<string, unknown>, args };
      calls.push(c);
      return answer(c);
    }) as never,
  });
});
const fail = (status: number, reason: string) => { throw new Error(`${status}: ${JSON.stringify({ error: "x", reason })}`); };

describe("the words of step 3", () => {
  it("counts only what was looked at and promises nothing", () => {
    expect(lookSummary(look([part("a", "found"), part("b", "none"), part("c", "skipped")]))).toBe("Found passages to use for 1 of 2 parts.");
    expect(lookSummary(look([part("a", "found"), part("b", "later")]))).toBe("Found passages to use for 1 of 1 part so far.");
    expect(lookSummary(look([part("c", "skipped")]))).toBe("");
  });
  it("groups the parts and keeps their order", () => {
    const g = groupParts(look([part("a", "none"), part("b", "found"), part("c", "none"), part("d", "skipped"), part("e", "later")]).parts);
    expect(g.none.map((p) => p.id)).toEqual(["a", "c"]);
    expect([g.found.length, g.skipped.length, g.later.length]).toEqual([1, 1, 1]);
  });
  it("a second look fills in what was left for later", () => {
    const m = mergeLook(look([part("a", "found"), part("b", "later")], { next: 1 }), look([part("a", "later"), part("b", "none")]));
    expect(m.parts.map((p) => p.status)).toEqual(["found", "none"]);
    expect(m.next).toBeNull();
  });
  it("a failed hand-over reads as plain words and never repeats the launcher's own", () => {
    for (const reason of ["program_not_found", "unknown_agent", "terminal_unavailable", "prompt_too_large", "unsupported_platform", null]) {
      const t = handOverFailure({ reason, message: "The agent's prompt" }, "Codex");
      expect(t).not.toMatch(/agent|prompt/i);
      expect(t).toMatch(/copy the request/i);
    }
  });
});

describe("the path", () => {
  it("looks the sample up in the open project, and goes on by itself when there is more", async () => {
    const M = new MakeStore();
    let n = 0;
    answer = () => (n++ ? look([part("a", "later"), part("b", "none")]) : look([part("a", "found"), part("b", "later")], { next: 1 }));
    await M.start("alder-deck");
    expect(calls.map((c) => c.body)).toEqual([{ name: "alder-deck", project: "larch", start: 0 }, { name: "alder-deck", project: "larch", start: 1 }]);
    expect(M.look?.parts.map((p) => p.status)).toEqual(["found", "none"]);
  });
  it("an answer for the sample chosen before is dropped", async () => {
    const M = new MakeStore();
    let free!: (v: unknown) => void;
    answer = (c) => (c.body?.name === "old" ? new Promise((r) => (free = r)) : look([part("new", "found")]));
    const first = M.start("old");
    await Promise.resolve();
    await M.start("new");
    free(look([part("old", "none")]));
    await first;
    expect(M.look?.parts[0].id).toBe("new");
  });
  it("sends the note, the parts left out, the project and the version it was chosen from", async () => {
    const M = new MakeStore();
    await M.start("alder-deck");
    M.setIncluded("s:2", false);
    M.note = "keep it to 5 slides";
    await M.send(claude);
    expect(calls.find((c) => c.path?.endsWith("/request"))?.body).toEqual({ name: "alder-deck", project: "larch", version: "v1", leave_out: ["s:2"], note: "keep it to 5 slides", not_found: ["s:2"], not_looked: [], source_marks: false });
    const l = calls.find((c) => c.cmd === "cg_launch_agent")!;
    expect(l.args).toEqual({ agent: "claude-code", program: "/Users/demo/.local/bin/claude", workingDirectory: "/Users/demo", prompt: "Make a new deck" });
    expect(M.sent).toMatchObject({ to: "Claude Code", template: "alder-deck", project: "larch" });
  });
  it("a new sample starts clean; another project keeps the note and the parts left out", async () => {
    const M = new MakeStore();
    await M.start("alder-deck");
    M.setIncluded("s:2", false);
    M.note = "short";
    memory.active = "sorrel";
    await M.again();
    expect([M.note, M.leftOut.has("s:2")]).toEqual(["short", true]);
    await M.start("birch-memo");
    expect([M.note, M.leftOut.size]).toEqual(["", 0]);
  });
  it("opens a desktop app only when it is connected", async () => {
    const M = new MakeStore();
    await M.start("alder-deck");
    library.connectRows = [];
    await M.send(desk);
    expect(calls.some((c) => c.cmd === "cg_open_desktop_agent")).toBe(false);
    library.connectRows = [{ client: "claude_desktop", wired: true, command: null, profile: null, config_path: "/x", command_ok: true, state: "connected" }];
    answer = (c) => (c.cmd === "cg_open_desktop_agent" ? { agent: "claude-desktop", opened: true, copied: true, prompt_in_link: true } : { request: "Make" });
    await M.send(desk);
    expect(M.sent?.notice).toMatch(/Opened Claude Desktop/);
  });
  it("a launch that fails says so, keeps the request on screen and claims nothing", async () => {
    const M = new MakeStore();
    await M.start("alder-deck");
    const was = answer;
    answer = (c) => { if (c.cmd === "cg_launch_agent") throw { reason: "terminal_unavailable", message: "x" }; return was(c); };
    await M.send(claude);
    expect(M.sent).toBeNull();
    expect(M.error).toMatch(/copy the request/i);
    expect(M.request).toBe("Make a new deck");
  });
  it("a sample or project that changed meanwhile is looked up again, not sent", async () => {
    const M = new MakeStore();
    await M.start("alder-deck");
    const was = answer;
    answer = (c) => (c.path?.endsWith("/request") ? fail(409, "sample_changed") : was(c));
    M.setIncluded("s:2", false);
    await M.send(claude);
    expect(calls.some((c) => c.cmd === "cg_launch_agent")).toBe(false);
    expect(calls.filter((c) => c.path?.endsWith("/look-up")).length).toBe(2);
    expect(M.leftOut.size).toBe(0);
    expect(M.error).toMatch(/sample has changed/i);
  });
  it("changing the note or a part clears the request that was shown", async () => {
    const M = new MakeStore();
    await M.start("alder-deck");
    await M.showRequest();
    expect(M.request).toBeTruthy();
    M.setNote("other");
    expect(M.request).toBeNull();
  });
  it("names the new file only when one was made from that sample after it was sent", () => {
    const o = (file: string, template: string, built_at: string): OutputRow => ({ file, template, built_at, citations: 0, sources: [], stale: false, valid: true, exists: true });
    const sent = { template: "alder-deck", at: Date.parse("2026-12-25T10:00:00.900Z") };
    expect(madeFrom([o("a", "alder-deck", "2026-12-25T09:59:59Z"), o("b", "other", "2026-12-25T10:05:00Z")], sent)).toBeNull();
    expect(madeFrom([o("c", "alder-deck", "2026-12-25T10:00:00Z")], sent)?.file).toBe("c");
  });
});

describe("the screen", () => {
  const files = ["screens/Templates.svelte", "components/templates/SampleParts.svelte", "components/templates/CreateStep.svelte", "components/templates/MadeList.svelte", "components/templates/SampleDetails.svelte"];
  it("says project and AI app: never agent, memory, deal or prompt", () => {
    for (const f of files) for (const t of screenText(src(f))) expect(t.text, `${f}:${t.line}`).not.toMatch(/\b(agents?|memory|memories|deals?|prompts?)\b/i);
  });
  it("keeps developer detail inside one closed section", () => {
    const t = src("screens/Templates.svelte");
    expect(t).toMatch(/<SampleDetails/);
    expect(src("components/templates/SampleDetails.svelte")).toMatch(/<details/);
    expect(src("components/templates/SampleDetails.svelte")).not.toMatch(/<details[^>]*\bopen\b(?!=)/);
    for (const f of files.filter((x) => !x.includes("Details"))) expect(src(f)).not.toMatch(/\{\{\$\{|fields\b.*mono/);
  });
  it("has no second Templates / Outputs switch, and the old address still shows the files", () => {
    const t = src("screens/Templates.svelte");
    expect(t).not.toMatch(/role="tablist"/);
    expect(t).toMatch(/param === "outputs"/);
  });
  it("shows engine text as text only and hands over through the existing commands", () => {
    for (const f of files) expect(src(f)).not.toMatch(/\{@html|innerHTML/);
    const s = src("lib/stores/make.svelte.ts");
    expect(s).toMatch(/shell\.launchAgent/);
    expect(s).toMatch(/shell\.openDesktopAgent/);
  });
});
