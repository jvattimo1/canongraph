// cg328 — an AI app's addition saved without asking: the mark on its block ("Added by <app> · Undo · Why"), the checks
// in words, the proposal card's failed checks, the Settings choice, Undo, and the mock engine's whole path.
import { beforeEach, describe, expect, it, vi } from "vitest";

const calls: { path: string; body?: unknown }[] = [];
let reply: (path: string, body?: unknown) => unknown = () => ({});
vi.mock("../src/lib/api", () => ({
  call: (path: string, body?: unknown) => {
    calls.push({ path, body });
    try {
      return Promise.resolve(reply(path, body));
    } catch (e) {
      return Promise.reject(e);
    }
  },
}));

import { addedByLine, DIRECT_CHOICES, DIRECT_TITLE, projectChoice, whyLines, type DirectMark, type DirectSettings } from "../src/lib/direct";
import { overviewStore } from "../src/lib/stores/overview.svelte";
import type { Overview } from "../src/lib/overview";
import { workspacePage } from "../src/mocks/workspace329";
import { readFileSync } from "node:fs";

const mark = (o: Partial<DirectMark> = {}): DirectMark => ({ pid: "pr1", by: "Claude Desktop", score: 100, undo: true, why: ["3 figures cited"], ...o });

describe("the mark", () => {
  it("says who added it, in words", () => {
    expect(addedByLine(mark())).toBe("Added by Claude Desktop");
    expect(addedByLine(mark({ by: null }))).toBe("Added by an AI app");
    expect(addedByLine(mark({ by: "  " }))).toBe("Added by an AI app");
  });
  it("Why lists the checks that passed and is never empty", () => {
    expect(whyLines(mark({ why: ["3 figures cited", " ", "no wording addressed to an AI app"] }))).toEqual(["3 figures cited", "no wording addressed to an AI app"]);
    expect(whyLines(mark({ why: [] }))).toEqual(["CanonGraph checked it before saving it."]);
  });
  it("shows no number of the score to the person", () => {
    expect(whyLines(mark({ score: 97 })).join(" ")).not.toMatch(/97/);
  });
});

describe("the choice", () => {
  const s = (o: Partial<DirectSettings> = {}): DirectSettings => ({ all: "checked", project: null, mode: "checked", daily: 20, ...o });
  it("has three choices, the default one being 'when checked'", () => {
    expect(DIRECT_CHOICES.map((c) => c.id)).toEqual(["ask", "checked", "follow"]);
    expect(DIRECT_TITLE).toBe("Let AI apps add to my pages without asking when the app can check the addition");
    expect(projectChoice(s())).toBe("follow");
    expect(projectChoice(s({ project: "ask" }))).toBe("ask");
  });
  it("talks to the engine's route", async () => {
    calls.length = 0;
    reply = () => s({ project: "ask", mode: "ask" });
    const { overviewApi } = await import("../src/lib/stores/overview.svelte");
    await overviewApi.directSet({ project: "ask" });
    await overviewApi.directGet();
    expect(calls.map((c) => c.path)).toEqual(["/api/v1/overview/direct", "/api/v1/overview/direct"]);
    expect(calls[0].body).toEqual({ project: "ask" });
  });
});

describe("the store", () => {
  beforeEach(() => {
    calls.length = 0;
    overviewStore.data = { page: workspacePage("t:1", true) } as unknown as Overview;
  });
  it("finds the mark of a block and none for another", () => {
    expect(overviewStore.directOf("x:1")?.by).toBe("Claude Desktop");
    expect(overviewStore.directOf("x:3")?.by).toBe("Claude Code");
    expect(overviewStore.directOf("x:2")).toBeNull();
    expect(overviewStore.directOf("nope")).toBeNull();
  });
  it("Undo asks the engine to take back exactly that addition, then reads the page again", async () => {
    reply = (p) => (p.endsWith("/undo") ? { undone: true, removed: 1, kept: 0 } : { page: { tabs: [] } });
    await overviewStore.undoDirect("pr1a2b3c4d");
    expect(calls[0].path).toBe("/api/v1/overview/direct/pr1a2b3c4d/undo");
    expect(calls.some((c) => c.path === "/api/v1/overview")).toBe(true);
  });
  it("an Undo the engine refuses is not a crash", async () => {
    reply = (p) => {
      if (p.endsWith("/undo")) throw new Error("no such addition to undo");
      return {};
    };
    await expect(overviewStore.undoDirect("gone")).resolves.toBeUndefined();
  });
});

describe("the screens", () => {
  const src = (f: string) => readFileSync(new URL(f, import.meta.url), "utf8");
  it("a direct block's header carries the mark in place of 'Yours', with Undo (when offered) and Why", () => {
    const frame = src("../src/components/overview/BlockFrame.svelte");
    expect(frame).toContain("{#if direct}<DirectMark mark={direct}");
    expect(frame).toContain("{:else if blockMark(mark)}<MarkLabel {mark} />{/if}");
    const dm = src("../src/components/overview/DirectMark.svelte");
    expect(dm).toContain("{#if mark.undo}");
    expect(dm).toContain('data-testid="direct-undo"');
    expect(dm).toContain('data-testid="direct-why"');
    expect(dm).not.toContain("innerHTML");
  });
  it("'Written by X, approved by you' is not said of a block saved without asking", () => {
    for (const f of ["TextBlock", "DiagramBlock"]) expect(src(`../src/components/overview/${f}.svelte`)).toContain("S.directOf(block.id) ? null : byLine(");
  });
  it("a waiting proposal's card lists the failed checks, as text", () => {
    const ov = src("../src/screens/Overview.svelte");
    expect(ov).toContain('data-testid="proposal-held"');
    expect(ov).toContain("{#each p.held as h, i (i)}<li>{h}</li>{/each}");
  });
  it("Settings > AI holds the choice", () => {
    expect(src("../src/screens/Settings.svelte")).toContain("<DirectSavePanel />");
    const p = src("../src/components/DirectSavePanel.svelte");
    expect(p).toContain("DIRECT_TITLE");
    expect(p).toContain('data-testid="direct-all"');
  });
  it("the three routes are on the proxy's list", () => {
    const list = readFileSync(new URL("../../src-tauri/allowed_routes.txt", import.meta.url), "utf8");
    for (const l of ["GET /api/v1/overview/direct", "POST /api/v1/overview/direct", "POST /api/v1/overview/direct/{id}/undo"]) expect(list).toContain(l + "\n");
  });
});

// cg354 — the switch setting beside "Always ask / When checked"
import { SWITCH_CHOICES, SWITCH_TITLE } from "../src/lib/direct";

describe("the switch setting (cg354)", () => {
  it("offers ask once per session (first), always ask and never ask, in words", () => {
    expect(SWITCH_TITLE).toBe("When an AI app wants to switch project:");
    expect(SWITCH_CHOICES.map((c) => c.id)).toEqual(["session", "always", "never"]);
    expect(SWITCH_CHOICES.map((c) => c.label)).toEqual(["Ask me once per session", "Always ask", "Never ask"]);
  });
  it("the panel sends the choice to the engine's direct route", () => {
    const src = readFileSync("src/components/DirectSavePanel.svelte", "utf8");
    expect(src).toContain('data-testid="switch-choice"');
    expect(src).toContain("set({ switch:");
    expect(src).not.toContain("innerHTML");
  });
});
