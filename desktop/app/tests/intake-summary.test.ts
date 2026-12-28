// A finished import says what happened: read, already there, failed (by reason, with names), the
// same content as a file already in the project, and how long it took. It stays until dismissed.
// Invented file names only.
import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { absorbRow, unabsorbRow, durationText, failureLabel, newRun, summarise, summaryLines } from "../src/lib/importSummary";
import { ImporterStore, fromEngineItem } from "../src/lib/stores/importer.svelte";
import { memory } from "../src/lib/stores/memory.svelte";
import { resetFlights } from "../src/lib/api";
import { setTransport, type Transport } from "../src/lib/transport";
import type { EngineImportItem } from "../src/lib/types";

const eng = (id: number, name: string, extra: Partial<EngineImportItem>): EngineImportItem => ({
  id, path: `/p/${name}`, name, state: "done", doc_id: name, reason: null, ...extra,
});
const take = (run: ReturnType<typeof newRun>, row: Parameters<typeof absorbRow>[1]) => { run.members.add(row.id); absorbRow(run, row); };
const asRow = (x: EngineImportItem) => ({ id: `r${x.id}`, name: x.name ?? "", ...fromEngineItem(x) });

describe("the tally", () => {
  it("counts read, already there, failed by reason with names, and same content", () => {
    const run = newRun(1000);
    for (const x of [
      eng(1, "a.md", {}), eng(2, "b.md", { same_content_as: "a.md" }), eng(3, "c.md", { state: "unchanged" }),
      eng(4, "scan1.pdf", { state: "failed", reason: "no text", reason_code: "no_text" }),
      eng(5, "scan2.pdf", { state: "failed", reason: "no text", reason_code: "no_text" }),
      eng(6, "odd.xyz", { state: "failed", reason: "an odd thing happened", reason_code: "something_new" }),
    ]) take(run, asRow(x));
    const s = summarise(run, 1000 + 192_000);
    expect(s).toMatchObject({ read: 2, alreadyThere: 1, failed: 3, sameContent: 1, files: 6, durationMs: 192_000 });
    expect(s.failures.map((g) => [g.label, g.count, g.files])).toEqual([
      ["no text could be read from it", 2, ["scan1.pdf", "scan2.pdf"]],
      ["an odd thing happened", 1, ["odd.xyz"]],
    ]);
  });
  it("counts a row once, and not while it is still moving", () => {
    const run = newRun(0);
    const r = asRow(eng(1, "a.md", {}));
    take(run, r);
    take(run, r);
    take(run, { ...asRow(eng(2, "b.md", { state: "reading" })) });
    expect(summarise(run, 0)).toMatchObject({ read: 1, files: 1 });
  });
  it("reads a zip by what was inside it, with the unopened files named and the rest counted", () => {
    const run = newRun(0);
    take(run, asRow(eng(1, "data.zip", {
      inside: { done: 9, total: 9, not_added: 3, imported: 5, unchanged: 1, finished: true, by_reason: { encrypted: 3 },
        not_opened: [{ name: "x/secret.pdf", reason: "encrypted", reason_code: "encrypted" }] },
    })));
    const s = summarise(run, 0);
    expect(s).toMatchObject({ read: 5, alreadyThere: 1, failed: 3 });
    expect(s.failures[0]).toEqual({ label: "password-protected", count: 3, files: ["data.zip: x/secret.pdf"] });
  });
  it("counts a zip's failures once when the code has no plain words, and names it in words", () => {
    const run = newRun(0);
    take(run, asRow(eng(1, "bundle.zip", {
      inside: { done: 4, total: 4, not_added: 3, imported: 1, unchanged: 0, finished: true, by_reason: { call_refused: 1, weird_new_code: 2 },
        not_opened: [
          { name: "agenda.docx", reason: "looks like an agenda", reason_code: "call_refused" },
          { name: "x.bin", reason: "something odd happened", reason_code: "weird_new_code" },
        ] },
    })));
    const s = summarise(run, 0);
    expect(s.failed).toBe(3);
    expect(s.failures.map((g) => [g.label, g.count, g.files])).toEqual([
      ["something odd happened", 2, ["bundle.zip: x.bin"]],
      ["it looks like an agenda or a schedule, not a call", 1, ["bundle.zip: agenda.docx"]],
    ]);
  });
  it("has plain words for every code the engine can send, so none shows raw", () => {
    for (const code of ["not_added", "call_refused", "io_error", "engine_error", "locked", "disk_full", "refused", "file_busy", "engine_busy", "unreadable", "is_directory"]) {
      expect(failureLabel(code, null), code).not.toBe(code);
      expect(failureLabel(code, null), code).not.toMatch(/_/);
    }
  });
  it("does not count a file the engine will retry by itself, and says how many wait", () => {
    const run = newRun(0);
    take(run, { ...asRow(eng(1, "slow.pdf", { state: "failed", reason: "busy", reason_code: "file_busy", retrying: true })) });
    expect(summarise(run, 0, 1)).toMatchObject({ failed: 0, files: 0, retrying: 1 });
    expect(summaryLines(summarise(run, 0, 1)).map((l) => l.text)).toContain("1 will be tried again automatically");
  });
  it("takes a retried file out of the failures", () => {
    const run = newRun(0);
    take(run, asRow(eng(1, "a.pdf", { state: "failed", reason: "busy", reason_code: "file_busy" })));
    take(run, asRow(eng(2, "b.pdf", { state: "failed", reason: "busy", reason_code: "file_busy" })));
    unabsorbRow(run, "r1");
    expect(summarise(run, 0)).toMatchObject({ failed: 1, files: 1 });
    expect(summarise(run, 0).failures[0].files).toEqual(["b.pdf"]);
    unabsorbRow(run, "r2");
    expect(summarise(run, 0)).toMatchObject({ failed: 0, files: 0, failures: [] });
  });
  it("says the lines plainly, and leaves out what did not happen", () => {
    const run = newRun(0);
    for (let i = 1; i <= 14; i++) take(run, asRow(eng(i, `copy${i}.md`, { same_content_as: "orig.md" })));
    const t = summaryLines(summarise(run, 45_000)).map((l) => l.text);
    expect(t).toEqual(["14 files read and added", "14 files have the same content as a file already in the project", "Took 45 s"]);
  });
  it("words the reasons and the time", () => {
    expect(failureLabel("encrypted", "x")).toBe("password-protected");
    expect(failureLabel(null, "the file is gone")).toBe("the file is gone");
    expect(failureLabel(undefined, "")).toBe("it could not be added");
    expect(durationText(400)).toBe("under a second");
    expect(durationText(192_000)).toBe("3 min 12 s");
    expect(durationText(3_660_000)).toBe("1 h 1 min");
  });
});

// ---- the store: the summary appears when the run ends, survives clearing the rows, and is dismissed

const wait = async (ok: () => boolean, ms = 6000) => {
  const end = Date.now() + ms;
  while (!ok() && Date.now() < end) await new Promise((r) => setTimeout(r, 25));
  if (!ok()) throw new Error("timed out");
};

function engineWith(plan: Record<string, Partial<EngineImportItem>>) {
  const ids = new Map<number, string>();
  let next = 0;
  const t: Transport = {
    kind: "mock", listen() {}, onDragDrop() {},
    async invoke<T>(_c: string, args?: Record<string, unknown>) {
      const path = String(args?.path ?? "");
      const body = args?.body as { paths?: string[] } | undefined;
      if (path.startsWith("/api/v1/imports/clear")) return { cleared: 1 } as T;
      if (body?.paths) {
        const out = body.paths.map((p) => { ids.set(++next, p); return next; });
        return { queued: out.length, refused: 0, ids: out } as T;
      }
      if (path.startsWith("/api/v1/imports")) {
        const items = [...ids].map(([id, p]) => eng(id, p.split("/").pop()!, plan[p] ?? {}));
        return { items, counts: {}, total: items.length, stages: { searchable: { done: 0, total: items.length }, extracted: { done: 0, total: 0 } }, extraction: { paused: false }, waiting_for: null } as T;
      }
      return {} as T;
    },
  };
  setTransport(t);
}

beforeEach(() => { resetFlights(); memory.active = "Larch"; });
afterEach(() => { memory.active = null; });

describe("the finished import, in the store", () => {
  it("appears when the last file settles, outlives the cleared rows, and goes when dismissed", async () => {
    engineWith({
      "/p/b.md": { same_content_as: "a.md" },
      "/p/c.md": { state: "unchanged" },
      "/p/d.pdf": { state: "failed", reason: "nothing to read", reason_code: "no_text" },
    });
    const s = new ImporterStore();
    s.enqueue(["/p/a.md", "/p/b.md", "/p/c.md", "/p/d.pdf"], "Larch");
    expect(s.summary).toBeNull();           // still running: nothing yet
    await wait(() => s.summary !== null);
    expect(s.summary).toMatchObject({ read: 2, alreadyThere: 1, failed: 1, sameContent: 1, files: 4 });
    expect(s.summary!.failures[0].files).toEqual(["d.pdf"]);
    s.clearFinished();                      // closing the rows does not close the summary
    expect(s.summary).not.toBeNull();
    s.dismissSummary();
    expect(s.summary).toBeNull();
  });
  it("is not lost when more than 100 files finish (the tray keeps only the last 100 rows)", async () => {
    const paths = Array.from({ length: 130 }, (_, i) => `/p/f${i}.md`);
    engineWith({});
    const s = new ImporterStore();
    s.enqueue(paths, "Larch");
    await wait(() => s.summary !== null);
    expect(s.summary!.read).toBe(130);
  });
  it("waits for nothing the engine will retry itself: it shows them as tried again, then updates when they land", async () => {
    let landed = false;
    const t: Transport = {
      kind: "mock", listen() {}, onDragDrop() {},
      async invoke<T>(_c: string, args?: Record<string, unknown>) {
        const path = String(args?.path ?? "");
        const body = args?.body as { paths?: string[] } | undefined;
        if (body?.paths) return { queued: 2, refused: 0, ids: [1, 2] } as T;
        if (path.startsWith("/api/v1/imports")) {
          const items = [eng(1, "a.md", {}), landed ? eng(2, "slow.pdf", {}) : eng(2, "slow.pdf", { state: "failed", reason: "file is busy", reason_code: "file_busy", retrying: true })];
          return { items, counts: {}, total: 2, stages: { searchable: { done: 0, total: 2 }, extracted: { done: 0, total: 0 } }, extraction: { paused: false }, waiting_for: null } as T;
        }
        return {} as T;
      },
    };
    setTransport(t);
    const s = new ImporterStore();
    s.enqueue(["/p/a.md", "/p/slow.pdf"], "Larch");
    await wait(() => s.summary !== null);
    expect(s.summary).toMatchObject({ read: 1, failed: 0, retrying: 1 });
    landed = true;                       // the engine's own retry succeeded; the page kept following the row
    await wait(() => s.summary?.retrying === 0);
    expect(s.summary).toMatchObject({ read: 2, failed: 0 });
  });
  it("keeps the cloud line while files waiting for the engine's retry may still download", async () => {
    const t: Transport = {
      kind: "mock", listen() {}, onDragDrop() {},
      async invoke<T>(_c: string, args?: Record<string, unknown>) {
        const path = String(args?.path ?? "");
        const body = args?.body as { paths?: string[] } | undefined;
        if (body?.paths) return { queued: 2, refused: 0, ids: [1, 2] } as T;
        if (path.startsWith("/api/v1/imports")) {
          const items = [eng(1, "a.pdf", {}), eng(2, "b.pdf", { state: "failed", reason: "busy", reason_code: "file_busy", retrying: true })];
          return { items, counts: {}, total: 2, stages: { searchable: { done: 0, total: 2 }, extracted: { done: 0, total: 0 } }, extraction: { paused: false }, waiting_for: null } as T;
        }
        return {} as T;
      },
    };
    setTransport(t);
    const s = new ImporterStore();
    s.enqueue(["/p/a.pdf", "/p/b.pdf"], "Larch", ["/p/b.pdf"]);
    await wait(() => s.summary !== null);
    expect(s.summary?.retrying).toBe(1);
    expect(s.cloudNote).toBe("1 of 2 files are still in the cloud and will be downloaded as they are read");
  });
  it("moves a file out of the failed count when Retry is pressed, and keeps the rest of the summary", async () => {
    let phase = 0;
    const t: Transport = {
      kind: "mock", listen() {}, onDragDrop() {},
      async invoke<T>(_c: string, args?: Record<string, unknown>) {
        const path = String(args?.path ?? "");
        const body = args?.body as { paths?: string[]; ids?: number[] } | undefined;
        if (path.startsWith("/api/v1/imports/retry")) { phase = 1; return { retried: 1 } as T; }
        if (body?.paths) return { queued: 2, refused: 0, ids: [1, 2] } as T;
        if (path.startsWith("/api/v1/imports")) {
          const items = [eng(1, "a.md", {}), phase ? eng(2, "b.md", {}) : eng(2, "b.md", { state: "failed", reason: "x", reason_code: "engine_busy" })];
          return { items, counts: {}, total: 2, stages: { searchable: { done: 0, total: 2 }, extracted: { done: 0, total: 0 } }, extraction: { paused: false }, waiting_for: null } as T;
        }
        return {} as T;
      },
    };
    setTransport(t);
    const s = new ImporterStore();
    s.enqueue(["/p/a.md", "/p/b.md"], "Larch");
    await wait(() => s.summary !== null);
    expect(s.summary).toMatchObject({ read: 1, failed: 1, files: 2 });
    await s.retryFailed();
    await wait(() => s.summary?.failed === 0);
    expect(s.summary).toMatchObject({ read: 2, failed: 0, files: 2 });
  });
  it("is replaced when the next import starts", async () => {
    engineWith({});
    const s = new ImporterStore();
    s.enqueue(["/p/a.md"], "Larch");
    await wait(() => s.summary !== null);
    s.enqueue(["/p/z.md"], "Larch");
    expect(s.summary).toBeNull();
    await wait(() => s.summary !== null);
    expect(s.summary!.read).toBe(1);
  });
});

describe("the summary card", () => {
  const tray = readFileSync(new URL("../src/components/ImportTray.svelte", import.meta.url), "utf8");
  it("shows file names as text only and can be dismissed", () => {
    expect(tray).not.toMatch(/@html|innerHTML/);
    expect(tray).toMatch(/data-testid="dismiss-summary"/);
    expect(tray).toMatch(/data-testid="summary-failures"/);
  });
  it("does not paint a file waiting for the engine's own retry as a failure", () => {
    expect(tray).toMatch(/if \(it\.retrying\) return "busy"/);
  });
  it("keeps the tray on screen while only a summary is left", () => {
    expect(tray).toMatch(/\{#if \(importer\.trayOpen && \(total \|\| background\.length\)\) \|\| summary\}/);
  });
});
