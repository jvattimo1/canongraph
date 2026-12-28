// cg70 — the Templates tab, the outputs list and "Since you were last here": pure helpers, the
// stores against a fake engine, and the UI contract (no markup injection, engine text as text,
// the drop hook, the rail entry).
import { beforeEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import {
  addFailureText, builtText, extOf, kindLabel, outputsSummary, sortOutputs, splitTemplatePaths, staleReason, suggestName,
  type OutputRow,
} from "../src/lib/templates";
import { sinceHasNews, sinceHeadline, sinceTotals, readSeen, writeSeen } from "../src/lib/since";
import { SCREENS } from "../src/lib/stores/ui.svelte";

const src = (p: string) => readFileSync(join(__dirname, "..", "src", p), "utf8");

const out = (over: Partial<OutputRow> = {}): OutputRow => ({
  file: "deck-1.pptx", template: "deck", built_at: "2026-10-20T10:00:00Z", citations: 3, stale: false, valid: true, exists: true,
  sources: [{ doc_id: "fees.xlsx", name: "fees.xlsx", changed: false, removed: false }], ...over,
});

describe("template files", () => {
  it("takes the template types and says which it skipped", () => {
    const r = splitTemplatePaths(["/a/Deck.PPTX", "/a/x.pdf", "/a/m.dotx", "/a/Deck.PPTX", "/a/n.md"]);
    expect(r.take).toEqual(["/a/Deck.PPTX", "/a/m.dotx", "/a/n.md"]);
    expect(r.skipped).toEqual(["/a/x.pdf"]);
  });
  it("lets the engine's accepts list win", () => {
    expect(splitTemplatePaths(["/a/b.md", "/a/c.txt"], [".md"]).skipped).toEqual(["/a/c.txt"]);
  });
  it("names a template from its file", () => {
    expect(extOf("/a/b.Tar.PPTX")).toBe(".pptx");
    expect(suggestName("/Users/x/Board Update (Q3).pptx")).toBe("board-update-q3");
  });
  it("speaks of kinds in words", () => {
    expect(kindLabel("pptx")).toBe("Slides");
    expect(kindLabel("xlsx")).toBe("Spreadsheet");
  });
  it("turns engine refusals into sentences", () => {
    expect(addFailureText('template "a" already exists (pass replace=true to overwrite)')).toMatch(/replace it, or use another name/);
    expect(addFailureText("refusing to read that path: CanonGraph only ingests files inside /Users/x")).toMatch(/home folder/);
    expect(addFailureText("inside a hidden file or directory")).toMatch(/hidden/);
  });
});

describe("outputs", () => {
  it("says why a file is stale", () => {
    expect(staleReason(out())).toBe("");
    const s = out({ stale: true, sources: [{ doc_id: "a", name: "fees.xlsx", changed: true, removed: false }, { doc_id: "b", name: "x.pdf", changed: true, removed: false }, { doc_id: "c", name: "y.pdf", changed: false, removed: true }] });
    expect(staleReason(s)).toBe("fees.xlsx and 1 other changed; y.pdf was removed since this was built");
  });
  it("sorts newest first and summarises", () => {
    const rows = sortOutputs([out({ file: "a", built_at: "2026-10-01T00:00:00Z" }), out({ file: "b", built_at: "2026-10-09T00:00:00Z" })]);
    expect(rows.map((r) => r.file)).toEqual(["b", "a"]);
    expect(outputsSummary({ count: 2, stale: 1 })).toBe("2 files built · 1 out of date");
    expect(outputsSummary({ count: 1, stale: 0 })).toBe("1 file built · all up to date");
    expect(outputsSummary({ count: 0, stale: 0 })).toBe("");
  });
  it("dates a build", () => {
    const now = Date.parse("2026-10-21T12:00:00Z");
    expect(builtText("2026-10-21T10:00:00Z", now)).toBe("2h ago");
    expect(builtText(null)).toBe("");
  });
});

describe("since you were last here", () => {
  it("counts and words the digest", () => {
    const d = { documents: [{ doc_id: "a", name: "A" }, { doc_id: "b", name: "B" }], counts: { changed: 1, new_figures: 2, conflicts: 1 }, stale_outputs: [{ file: "f", template: "t", changed: 1, removed: 0 }] };
    expect(sinceTotals(d as never)).toEqual({ documents: 2, figures: 3, conflicts: 1, stale: 1 });
    expect(sinceHeadline(d as never)).toBe("2 new documents · 3 figures changed or new · 1 conflict · 1 built file out of date");
    expect(sinceHasNews(d as never)).toBe(true);
  });
  it("is silent when nothing arrived", () => {
    expect(sinceHasNews({ nothing_new: true, counts: {}, documents: [], stale_outputs: [] })).toBe(false);
    expect(sinceHasNews(null)).toBe(false);
  });
  it("remembers the baseline per memory and survives a missing localStorage", () => {
    const mem = new Map<string, string>();
    vi.stubGlobal("localStorage", { getItem: (k: string) => mem.get(k) ?? null, setItem: (k: string, v: string) => void mem.set(k, v) });
    expect(readSeen("m1")).toBeNull();
    writeSeen("m1", 42);
    expect(readSeen("m1")).toBe(42);
    expect(readSeen("m2")).toBeNull();
    vi.stubGlobal("localStorage", { getItem: () => { throw new Error("blocked"); }, setItem: () => { throw new Error("blocked"); } });
    expect(readSeen("m1")).toBeNull();
    expect(() => writeSeen("m1", 1)).not.toThrow();
    vi.unstubAllGlobals();
  });
});

describe("the templates store against the mock engine", () => {
  beforeEach(() => vi.resetModules());
  async function boot() {
    const { setTransport } = await import("../src/lib/transport");
    const TPL = await import("../src/mocks/templates");
    TPL.seed(false);
    const route = (p: string, body?: Record<string, unknown>): unknown => {
      if (p === "/api/v1/doc-templates") return body ? TPL.add(body) : TPL.list();
      if (p === "/api/v1/doc-templates/samples") return TPL.samples();
      if (p === "/api/v1/doc-templates/remove") return TPL.remove(String(body?.name));
      if (p.startsWith("/api/v1/doc-templates/")) return TPL.show(decodeURIComponent(p.split("/").pop()!));
      if (p === "/api/v1/outputs") return TPL.outputs();
      throw new Error(`404: {"error":"no route ${p}"}`);
    };
    setTransport({
      kind: "mock", listen() {}, onDragDrop() {},
      invoke: (async (_c: string, a?: Record<string, unknown>) => route(String(a?.path), a?.body as Record<string, unknown>)) as never,
    });
    return (await import("../src/lib/stores/templates.svelte")).templatesStore;
  }
  it("lists, opens a structure, adds, installs samples and removes", async () => {
    const T = await boot();
    await T.load();
    expect(T.templates.map((t) => t.name)).toEqual(["board-update", "memo-two-page"]);
    expect(T.samplesMissing.length).toBe(2);
    await T.open("board-update");
    expect(T.structure?.fields).toContain("project_name");
    await T.addPaths(["/Users/demo/Documents/q3-review.pptx", "/Users/demo/Documents/notes.pdf"]);
    expect(T.templates.some((t) => t.name === "q3-review")).toBe(true);
    // cg158: each refusal is a row of its own, named, with its reason
    expect(T.queue.find((i) => i.state === "failed")?.name).toBe("notes.pdf");
    await T.addPaths(["/Users/demo/Documents/q3-review.pptx"]);
    expect(T.queue.filter((i) => i.state === "failed").map((i) => i.reason).join(" ")).toMatch(/already exists/);
    await T.installSamples();
    expect(T.samplesMissing).toEqual([]);
    await T.remove("q3-review");
    expect(T.templates.some((t) => t.name === "q3-review")).toBe(false);
    await T.loadOutputs();
    expect(T.outputs.length).toBe(2);
    expect(T.staleCount).toBe(1);
  });
});

describe("UI contract", () => {
  const files = ["screens/Templates.svelte", "components/SinceCard.svelte", "lib/stores/templates.svelte.ts", "lib/templates.ts", "lib/since.ts"];
  it("never injects markup", () => {
    for (const f of files) expect(src(f), f).not.toMatch(/\{@html|innerHTML|insertAdjacentHTML/);
  });
  it("is on the rail, the shortcut and the route", () => {
    expect(SCREENS).toContain("templates");
    expect(src("lib/places.ts")).toMatch(/screen: "templates"/); // cg153: the rail's places
    expect(src("App.svelte")).toMatch(/"9": "templates"/);
    expect(src("App.svelte")).toMatch(/<Templates \/>/);
  });
  it("routes a drop on the Templates tab to the library, not the import queue", () => {
    expect(src("lib/stores/importer.svelte.ts")).toMatch(/screen === "templates"/);
    expect(src("lib/stores/templates.svelte.ts")).toMatch(/importer\.onTemplateDrop/);
  });
  it("asks before removing", () => {
    expect(src("screens/Templates.svelte")).toMatch(/confirmRemove/);
  });
});

describe("several folders, one progress view", () => {
  it("counts each folder's settled files and gives a nested folder's files to the inner one", async () => {
    const { folderProgress } = await import("../src/lib/stores/importer.svelte");
    const folders = [{ path: "/h/a", display: "~/a" }, { path: "/h/a/inner", display: "~/a/inner" }, { path: "/h/b", display: "~/b" }, { path: "/h/c", display: "~/c" }];
    const q = [
      { path: "/h/a/x.md", status: "done" }, { path: "/h/a/y.md", status: "queued" },
      { path: "/h/a/inner/z.md", status: "failed" }, { path: "/h/b/p.pdf", status: "reading" },
      { path: "/h/ab/other.md", status: "done" }, { path: "/elsewhere/q.md", status: "done" },
    ] as never;
    expect(folderProgress(q, folders)).toEqual([
      { path: "/h/a", display: "~/a", total: 2, done: 1, failed: 0 },
      { path: "/h/a/inner", display: "~/a/inner", total: 1, done: 1, failed: 1 },
      { path: "/h/b", display: "~/b", total: 1, done: 0, failed: 0 },
    ]);
  });
  it("the tray shows it only for more than one folder, and the dialog hands the folders over", () => {
    expect(src("components/ImportTray.svelte")).toMatch(/importer\.folders\.length > 1/);
    expect(src("lib/stores/folderImport.svelte.ts")).toMatch(/importer\.noteFolders/);
  });
});
