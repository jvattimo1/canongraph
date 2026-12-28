// CG 2.3 feature-completeness: the request shapes of the newly wired actions, driven through a fake
// transport. The real behaviour is covered by the engine's tests and by e2e/real.mjs.
import { beforeEach, describe, expect, it } from "vitest";
import { setTransport, type Transport } from "../src/lib/transport";
import { facts } from "../src/lib/api";

const calls: { cmd: string; args?: Record<string, unknown> }[] = [];
function fake(): Transport {
  return {
    kind: "mock",
    async invoke<T>(cmd: string, args?: Record<string, unknown>) {
      calls.push({ cmd, args });
      return {} as T;
    },
    listen() {},
    onDragDrop() {},
  };
}

beforeEach(() => {
  calls.length = 0;
  setTransport(fake());
});

describe("fact actions (the dossier)", () => {
  it("speaks entity ids, one POST per verb, undo only when asked", async () => {
    await facts.impact("person:a b");
    await facts.retract("person:1");
    await facts.retractRelationship("works_at", "person:1", "organization:2");
    await facts.merge("organization:w", "organization:l");
    await facts.alias("organization:w", "W Co");
    await facts.confirm("person:1");
    await facts.confirm("person:1", true);
    await facts.distrust("person:1");
    await facts.distrust("person:1", true);
    expect(calls.map((c) => c.args)).toEqual([
      { path: "/api/v1/facts/impact?entity_id=person%3Aa%20b" },
      { path: "/api/v1/facts/retract", body: { entity_id: "person:1" } },
      { path: "/api/v1/facts/retract", body: { rel_key: "works_at", from_id: "person:1", to_id: "organization:2" } },
      { path: "/api/v1/facts/merge", body: { winner_id: "organization:w", loser_id: "organization:l" } },
      { path: "/api/v1/facts/alias", body: { entity_id: "organization:w", alias: "W Co" } },
      { path: "/api/v1/facts/confirm", body: { entity_id: "person:1" } },
      { path: "/api/v1/facts/confirm", body: { entity_id: "person:1", undo: true } },
      { path: "/api/v1/facts/distrust", body: { entity_id: "person:1" } },
      { path: "/api/v1/facts/distrust", body: { entity_id: "person:1", undo: true } },
    ]);
  });
});

import { diagnostics, portable } from "../src/lib/api";
import { sizeLabel, splitArchives } from "../src/lib/stores/portable.svelte";

describe("export / import a project", () => {
  it("routes .canongraph files to Import and everything else to ingest", () => {
    expect(splitArchives(["/a/x.md", "/b/Atlas-2026-09-27.canongraph", "/c/y.CANONGRAPH", "/d/z.pdf"])).toEqual({
      archives: ["/b/Atlas-2026-09-27.canongraph", "/c/y.CANONGRAPH"],
      documents: ["/a/x.md", "/d/z.pdf"],
    });
  });
  it("labels sizes", () => {
    expect(sizeLabel(512)).toBe("512 B");
    expect(sizeLabel(14_200_000)).toBe("14 MB");
    expect(sizeLabel(1_500_000)).toBe("1.4 MB");
    expect(sizeLabel(null)).toBe("");
  });
  it("sends the engine what it expects", async () => {
    await portable.exportArchive();
    await portable.exportArchive("atlas");
    await portable.inspect("/Users/x/Down loads/a.canongraph");
    await portable.importArchive("/p/a.canongraph", "atlas-2");
    await portable.exportGraph("markdown");
    await diagnostics.build(["l"], { version: "2.3.0" });
    expect(calls.map((c) => c.args)).toEqual([
      { path: "/api/v1/profiles/export", body: {} },
      { path: "/api/v1/profiles/export", body: { name: "atlas" } },
      { path: "/api/v1/profiles/import/inspect?path=%2FUsers%2Fx%2FDown%20loads%2Fa.canongraph" },
      { path: "/api/v1/profiles/import", body: { path: "/p/a.canongraph", name: "atlas-2" } },
      { path: "/api/v1/export/graph", body: { format: "markdown" } },
      { path: "/api/v1/diagnostics", body: { engine_log: ["l"], app: { version: "2.3.0" } } },
    ]);
  });
});

import { refusalMessage } from "../src/lib/errors";
describe("error paths say what to do", () => {
  it("names unreadable, missing and disk-full files", () => {
    expect(refusalMessage("unreadable")).toMatch(/Privacy & Security/);
    expect(refusalMessage("not_found")).toMatch(/moved or renamed/);
    expect(refusalMessage("disk_full")).toMatch(/Free some space/);
  });
});

import { extOf, folderPlan, planHeadline } from "../src/lib/stores/folderImport.svelte";
import { droppedOnImport } from "../src/lib/stores/importer.svelte";
import { shell } from "../src/lib/api";

const x = (files: string[], extra: Record<string, unknown> = {}) => ({ files, folders_walked: 1, hidden_skipped: 0, symlinks_skipped: 0, unreadable: 0, hit_file_cap: false, hit_depth_cap: false, hit_entry_cap: false, cancelled: false, ...extra });

describe("import a whole folder", () => {
  it("counts what will be imported and what is skipped, and says so in one line", () => {
    const pick = {
      cancelled: false,
      folders: [
        { path: "/Users/a/Projects/Harbor", display: "~/Projects/Harbor", expansion: x(["/h/a.md", "/h/b.PDF", "/h/c.parquet", "/h/noext"], { hidden_skipped: 2, ignored_skipped: 3 }) },
      ],
      refused: [],
    };
    const plan = folderPlan(pick, new Set([".md", ".pdf"]));
    expect(plan.files).toEqual(["/h/a.md", "/h/b.PDF"]);
    expect(plan.unsupported).toBe(2);
    expect(plan.skipped).toBe(5);
    expect(planHeadline(plan)).toBe("Import 2 files from ~/Projects/Harbor (7 skipped: unsupported or hidden)");
    // an engine that did not list its formats: nothing is filtered client-side
    expect(folderPlan(pick, null).files).toHaveLength(4);
  });
  it("sums several folders, de-duplicates files and flags a capped walk", () => {
    const pick = {
      cancelled: false,
      folders: [
        { path: "/a", display: "~/a", expansion: x(["/a/1.md"]) },
        { path: "/b", display: "~/b", expansion: x(["/a/1.md", "/b/2.md"], { hit_file_cap: true }) },
      ],
      refused: [{ path: "/Users/a", reason: "whole home folder" }],
    };
    const plan = folderPlan(pick, new Set([".md"]));
    expect(plan.files).toEqual(["/a/1.md", "/b/2.md"]);
    expect(plan.capped).toBe(true);
    expect(planHeadline(plan)).toBe("Import 2 files from 2 folders");
    expect(plan.refused).toHaveLength(1);
  });
  it("reads extensions", () => {
    expect(extOf("/x/Report.Final.PDF")).toBe(".pdf");
    expect(extOf("/x/.hidden")).toBe("");
    expect(extOf("/x/README")).toBe("");
  });
  it("knows a drop landed on the Import button (physical → CSS pixels)", () => {
    const el = { getBoundingClientRect: () => ({ left: 100, right: 180, top: 10, bottom: 40 }) };
    const doc = { querySelector: () => el } as unknown as Document;
    const dpr = (globalThis as { window?: { devicePixelRatio?: number } }).window?.devicePixelRatio || 1;
    expect(droppedOnImport({ type: "drop", paths: ["/p"], position: { x: 120 * dpr, y: 20 * dpr } }, doc)).toBe(true);
    expect(droppedOnImport({ type: "drop", paths: ["/p"], position: { x: 500 * dpr, y: 20 * dpr } }, doc)).toBe(false);
    expect(droppedOnImport({ type: "drop", paths: ["/p"] }, doc)).toBe(false);
  });
  it("asks the shell for the folder chooser and for a scan", async () => {
    await shell.pickFolder();
    await shell.scanFolders(["/Users/a/p"]);
    expect(calls.map((c) => [c.cmd, c.args])).toEqual([
      ["cg_pick_folder", undefined],
      ["cg_scan_folders", { paths: ["/Users/a/p"] }],
    ]);
  });
});
