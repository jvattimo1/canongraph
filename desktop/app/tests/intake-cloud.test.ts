// Files still in the cloud (not downloaded yet) are noticed when a folder is dropped or added, and
// the person is told in one plain line, in the import box, before the files are read.
// Invented names only.
import { beforeEach, describe, expect, it } from "vitest";
import { cloudLine, ImporterStore } from "../src/lib/stores/importer.svelte";
import { folderPlan } from "../src/lib/stores/folderImport.svelte";
import { memory } from "../src/lib/stores/memory.svelte";
import { resetFlights } from "../src/lib/api";
import { setTransport, type Transport } from "../src/lib/transport";
import type { Expansion, FolderPick } from "../src/lib/types";

const x = (files: string[], cloud?: string[]): Expansion => ({
  files, folders_walked: 1, hidden_skipped: 0, symlinks_skipped: 0, unreadable: 0,
  hit_file_cap: false, hit_depth_cap: false, hit_entry_cap: false, cancelled: false,
  ...(cloud ? { cloud_only_files: cloud } : {}),
});

describe("the cloud line", () => {
  it("says how many of the files are still in the cloud, in one plain line", () => {
    const files = Array.from({ length: 300 }, (_, i) => `/p/f${i}.pdf`);
    const cloud = files.slice(0, 212);
    expect(cloudLine(files, cloud)).toBe("212 of 300 files are still in the cloud and will be downloaded as they are read");
  });
  it("uses the singular for one file", () => {
    expect(cloudLine(["/p/a.pdf"], ["/p/a.pdf"])).toBe("1 of 1 file is still in the cloud and will be downloaded when it is read");
  });
  it("says nothing when nothing is in the cloud, or the engine of an older app did not say", () => {
    expect(cloudLine(["/p/a.pdf"], [])).toBeNull();
    expect(cloudLine(["/p/a.pdf"], undefined)).toBeNull();
  });
  it("counts only files that are being imported (a cloud file filtered out is not counted)", () => {
    expect(cloudLine(["/p/a.pdf"], ["/p/a.pdf", "/p/gone.xyz"])).toBe("1 of 1 file is still in the cloud and will be downloaded when it is read");
  });
});

describe("a dropped folder (apply)", () => {
  let sent: string[][] = [];
  beforeEach(() => {
    resetFlights();
    memory.active = "Larch";
    sent = [];
    const t: Transport = {
      kind: "mock", listen() {}, onDragDrop() {},
      async invoke<T>(_c: string, args?: Record<string, unknown>) {
        const body = args?.body as { paths?: string[] } | undefined;
        if (body?.paths) { sent.push(body.paths); return { queued: body.paths.length, refused: 0, ids: body.paths.map((_, i) => i + 1) } as T; }
        return { items: [], counts: {}, total: 0, stages: { searchable: { done: 0, total: 0 }, extracted: { done: 0, total: 0 } }, extraction: { paused: false } } as T;
      },
    };
    setTransport(t);
  });

  it("shows the line and still imports every file (nothing is blocked)", () => {
    const s = new ImporterStore();
    s.apply(x(["/p/a.pdf", "/p/b.pdf", "/p/c.pdf"], ["/p/a.pdf", "/p/b.pdf"]), "Larch");
    expect(s.cloudNote).toBe("2 of 3 files are still in the cloud and will be downloaded as they are read");
    expect(s.queue.map((q) => q.path)).toEqual(["/p/a.pdf", "/p/b.pdf", "/p/c.pdf"]);
  });
  it("shows no line for an ordinary drop", () => {
    const s = new ImporterStore();
    s.apply(x(["/p/b.pdf"]), "Larch");
    expect(s.cloudNote).toBeNull();
  });
  it("is not overwritten or cleared by a second drop while the first still runs: the counts add up", () => {
    const s = new ImporterStore();
    s.apply(x(["/p/a.pdf", "/p/b.pdf"], ["/p/a.pdf"]), "Larch");
    s.apply(x(["/q/c.pdf"]), "Larch");          // an ordinary drop does not wipe the line
    expect(s.cloudNote).toBe("1 of 3 files are still in the cloud and will be downloaded as they are read");
    s.apply(x(["/q/d.pdf"], ["/q/d.pdf"]), "Larch");
    expect(s.cloudNote).toBe("2 of 4 files are still in the cloud and will be downloaded as they are read");
  });
  it("is kept per project: a switch of project neither shows nor clears it", () => {
    const s = new ImporterStore();
    s.apply(x(["/p/a.pdf"], ["/p/a.pdf"]), "Larch");
    memory.active = "Elm";
    expect(s.cloudNote).toBeNull();
    s.dropFinished();                           // what a project switch does
    memory.active = "Larch";
    expect(s.cloudNote).not.toBeNull();
  });
  it("goes when its import has ended (here: every file failed at once, so nothing will be downloaded)", async () => {
    const s = new ImporterStore();
    s.apply(x(["/p/a.pdf"], ["/p/a.pdf"]), "Larch");
    expect(s.cloudNote).not.toBeNull();
    await new Promise((r) => setTimeout(r, 1800));
    s.queue = s.queue.map((it) => ({ ...it, status: "failed", error: "read-only", finishedAt: Date.now() }));
    (s as unknown as { finishRuns(): void }).finishRuns();
    expect(s.cloudNote).toBeNull();
  });
});

describe("Add a folder (the plan)", () => {
  it("finds the cloud files in linear time (40,000 files, all in the cloud)", () => {
    const files = Array.from({ length: 40_000 }, (_, i) => `/p/f${i}.pdf`);
    const t0 = performance.now();
    const plan = folderPlan({ cancelled: false, refused: [], folders: [{ path: "/p", display: "~/p", expansion: x(files, files) }] }, new Set([".pdf"]));
    expect(plan.cloudOnly.length).toBe(40_000);
    expect(performance.now() - t0).toBeLessThan(150);
  });
  const pick = (files: string[], cloud: string[]): FolderPick => ({
    cancelled: false, refused: [],
    folders: [{ path: "/p", display: "~/p", expansion: x(files, cloud) }],
  });
  it("carries the cloud files that will actually be imported", () => {
    const plan = folderPlan(pick(["/p/a.pdf", "/p/b.pdf", "/p/c.xyz"], ["/p/a.pdf", "/p/c.xyz"]), new Set([".pdf"]));
    expect(plan.files).toEqual(["/p/a.pdf", "/p/b.pdf"]);
    expect(plan.cloudOnly).toEqual(["/p/a.pdf"]);
  });
});
