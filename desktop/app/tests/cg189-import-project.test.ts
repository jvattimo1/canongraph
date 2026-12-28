// cg189 — an upload belongs to the project it was dropped into, whatever is on screen afterwards.
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { ENQUEUE_CHUNK, ImporterStore } from "../src/lib/stores/importer.svelte";
import { folderImport } from "../src/lib/stores/folderImport.svelte";
import { memory } from "../src/lib/stores/memory.svelte";
import { setTransport, type Transport } from "../src/lib/transport";

type Call = { path: string; body: Record<string, unknown> | undefined };
const many = (tag: string, n: number) => Array.from({ length: n }, (_, i) => `/r/${tag}${i}.md`);
const tick = (ms = 60) => new Promise((r) => setTimeout(r, ms));

/** an engine with one numbering per project, like the real one; `settle` = what a poll reports */
function engine(opts: { legacy?: boolean; settled?: boolean } = {}) {
  const calls: Call[] = [];
  const next: Record<string, number> = {};
  const rows: Record<string, Map<number, string>> = {};
  const t: Transport = {
    kind: "mock",
    listen: () => {},
    onDragDrop: () => {},
    invoke: async <T,>(_cmd: string, args?: Record<string, unknown>) => {
      const path = String(args?.path ?? "");
      const body = args?.body as Record<string, unknown> | undefined;
      calls.push({ path, body });
      if (path.startsWith("/api/v1/imports") && !path.includes("retry") && !path.includes("clear")) {
        if (opts.legacy) throw new Error(`404: ${JSON.stringify({ error: "not found" })}`);
        if (body?.paths) {
          const m = String(body.memory ?? "");
          const ps = body.paths as string[];
          rows[m] ??= new Map();
          const ids = ps.map((p) => {
            const id = (next[m] = (next[m] ?? 0) + 1);
            rows[m].set(id, p);
            return id;
          });
          return { queued: ps.length, refused: 0, ids } as T;
        }
        const q = new URLSearchParams(path.split("?")[1] ?? "");
        const m = q.get("memory") ?? "";
        const ids = (q.get("ids") ?? "").split(",").filter(Boolean).map(Number);
        const items = ids.filter((i) => rows[m]?.has(i)).map((i) => ({ id: i, path: rows[m].get(i)!, name: rows[m].get(i)!.split("/").pop(), doc_id: `d${i}`, state: opts.settled ? "done" : "queued", reason: null }));
        return { items, counts: {}, total: items.length, stages: { searchable: { done: 0, total: items.length, failed: 0 }, extracted: { done: 0, total: 0 } }, extraction: { paused: false } } as T;
      }
      if (path === "/api/v1/ingest_file") return { extracted: true, doc_id: String(body?.path) } as T;
      return {} as T;
    },
  };
  setTransport(t);
  return { calls, rows, settle: () => (opts.settled = true) };
}
const posts = (calls: Call[]) => calls.filter((c) => c.path === "/api/v1/imports" && c.body?.paths);
const statuses = (calls: Call[]) => calls.filter((c) => c.path.startsWith("/api/v1/imports?"));

beforeEach(() => {
  memory.active = "Larch";
});
afterEach(() => {
  memory.active = null;
});

describe("cg189 the rows carry the project of the drop", () => {
  it("1,200 paths dropped in Larch, project switched to Alder after the first chunk: every request says Larch", async () => {
    const e = engine();
    const s = new ImporterStore();
    s.enqueue(many("a", 1200));
    await tick(5);
    memory.active = "Alder"; // the switch, mid-upload
    await tick(200);
    const sent = posts(e.calls);
    expect(sent.reduce((n, c) => n + (c.body!.paths as string[]).length, 0)).toBe(1200);
    expect(sent.length).toBe(3);
    expect(sent.every((c) => c.body!.memory === "Larch")).toBe(true);
    expect(Math.max(...sent.map((c) => (c.body!.paths as string[]).length))).toBeLessThanOrEqual(ENQUEUE_CHUNK);
  });

  it("the poll for Larch's rows asks Larch, and Alder's own drop goes to Alder", async () => {
    const e = engine();
    const s = new ImporterStore();
    s.enqueue(many("a", 3));
    await tick(80);
    memory.active = "Alder";
    s.enqueue(many("b", 2));
    await tick(1700);
    const sent = posts(e.calls);
    expect(sent.map((c) => c.body!.memory)).toEqual(["Larch", "Alder"]);
    const polls = statuses(e.calls);
    expect(polls.some((c) => c.path.includes("memory=Larch") && c.path.includes("ids=1,2,3"))).toBe(true);
    expect(polls.some((c) => c.path.includes("memory=Alder") && c.path.includes("ids=1,2"))).toBe(true);
    // never Larch's ids against the active project (no memory, or Alder, with ids 1,2,3)
    expect(polls.some((c) => !c.path.includes("memory=Larch") && c.path.includes("ids=1,2,3"))).toBe(false);
  });

  it("legacy mode (an engine without the queue) names the project on every file", async () => {
    const e = engine({ legacy: true });
    const s = new ImporterStore();
    s.enqueue(many("a", 6));
    await tick(5);
    memory.active = "Alder";
    await tick(150);
    const single = e.calls.filter((c) => c.path === "/api/v1/ingest_file");
    expect(single.length).toBe(6);
    expect(single.every((c) => c.body!.profile === "Larch")).toBe(true);
  });

  it("a folder still being listed at the switch keeps the project of the drop", async () => {
    const e = engine();
    const { shell } = await import("../src/lib/api");
    const orig = shell.expandPaths;
    let release: (x: unknown) => void = () => {};
    (shell as { expandPaths: unknown }).expandPaths = () => new Promise((r) => (release = r));
    try {
      const s = new ImporterStore();
      const walking = s.expandAndEnqueue(["/r/folder"]);
      memory.active = "Alder"; // the walk is still going
      release({ files: many("f", 4), folders_walked: 1, hidden_skipped: 0, symlinks_skipped: 0, unreadable: 0, hit_file_cap: false, hit_depth_cap: false, hit_entry_cap: false, cancelled: false });
      await walking;
      await tick(80);
      expect(s.queue.map((q) => q.memory)).toEqual(["Larch", "Larch", "Larch", "Larch"]);
      expect(posts(e.calls).every((c) => c.body!.memory === "Larch")).toBe(true);
    } finally {
      (shell as { expandPaths: unknown }).expandPaths = orig;
    }
  });

  it("staged copies of promised drops are tied to the project they were dropped into", async () => {
    const e = engine();
    const s = new ImporterStore();
    const file = new File(["x"], "promise.pdf");
    const n = s.stageFiles([file], async () => "/stage/promise.pdf", "Larch");
    memory.active = "Alder";
    expect(await n).toBe(1);
    await tick(80);
    expect(posts(e.calls)[0].body).toMatchObject({ memory: "Larch", paths: ["/stage/promise.pdf"] });
    expect(s.stagedPaths.has("/stage/promise.pdf")).toBe(true);
  });

  it("the folder dialog imports into the project the folders were dropped into", async () => {
    const e = engine();
    const { shell } = await import("../src/lib/api");
    const orig = shell.scanFolders;
    (shell as { scanFolders: unknown }).scanFolders = async () => ({ cancelled: false, folders: [{ path: "/r", display: "~/r", expansion: { files: many("g", 3), folders_walked: 1, hidden_skipped: 0, symlinks_skipped: 0, unreadable: 0, hit_file_cap: false, hit_depth_cap: false, hit_entry_cap: false, cancelled: false } }], refused: [] });
    try {
      await folderImport.scan(["/r"]);
      memory.active = "Alder"; // the dialog is open; the person switched
      await folderImport.confirm();
      await tick(100);
      expect(posts(e.calls)[0].body!.memory).toBe("Larch");
    } finally {
      (shell as { scanFolders: unknown }).scanFolders = orig;
      folderImport.close();
    }
  });
});

describe("cg189 the tray says whose upload it is; counts follow the project on screen", () => {
  it("groups the other project apart, then says once what was added", async () => {
    const e = engine();
    const s = new ImporterStore();
    s.enqueue(many("a", 5));
    await tick(80);
    memory.active = "Alder";
    s.dropFinished(); // what the switch does
    s.enqueue(many("b", 2));
    await tick(80);
    expect(s.background).toEqual([{ memory: "Larch", settled: 0, total: 5 }]);
    // the page's own counts are Alder's alone
    expect(s.current.length).toBe(2);
    expect(s.progress.total).toBe(2);
    expect(s.running).toBe(2);
    expect(s.importing).toBe(true);
    // Larch's rows finish in the background
    e.settle();
    await tick(1700);
    expect(s.background).toEqual([]);
    expect(s.queue.some((q) => q.memory === "Larch")).toBe(false); // forgotten after the notice
    const { ui } = await import("../src/lib/stores/ui.svelte");
    expect(ui.toasts.some((t) => t.title === "5 documents were added to Larch")).toBe(true);
  });

  it("a switch loses nothing: Larch's rows stay and come back as the current ones", async () => {
    engine();
    const s = new ImporterStore();
    s.enqueue(many("a", 3));
    memory.active = "Alder";
    s.dropFinished();
    expect(s.queue.length).toBe(3);
    expect(s.current.length).toBe(0);
    memory.active = "Larch";
    expect(s.current.length).toBe(3);
    expect(s.background).toEqual([]);
  });

  it("the overlay and rail counts (current) ignore the other project's thousand", () => {
    engine();
    const s = new ImporterStore();
    s.enqueue(many("a", 1200));
    memory.active = "Alder";
    s.enqueue(many("b", 4));
    expect(s.current.length).toBe(4);
    expect(s.progress).toEqual({ done: 0, total: 4 });
    expect(s.background[0]).toMatchObject({ memory: "Larch", total: 1200 });
  });
});

describe("cg189 a project that is gone is not mistaken for an engine without the queue", () => {
  it("unknown_memory fails the rows with a clear line and does not fall back to the legacy path", async () => {
    const calls: string[] = [];
    setTransport({
      kind: "mock",
      listen: () => {},
      onDragDrop: () => {},
      invoke: async <T,>(_c: string, args?: Record<string, unknown>) => {
        calls.push(String(args?.path));
        if ((args?.body as { paths?: string[] } | undefined)?.paths) throw new Error(`404: ${JSON.stringify({ error: "no such project", reason: "unknown_memory" })}`);
        return { items: [], counts: {}, stages: null, extraction: {} } as T;
      },
    });
    const s = new ImporterStore();
    s.enqueue(many("z", 2));
    await tick(120);
    expect(calls.includes("/api/v1/ingest_file")).toBe(false);
    expect(s.queue.every((q) => q.status === "failed" && /no longer there/.test(q.error ?? ""))).toBe(true);
  });
});

describe("cg190 a LARGE drop still being listed at the switch keeps the project of the drop", () => {
  it("the summary dialog opened after the walk imports into the project of the drop", async () => {
    const e = engine();
    const { shell } = await import("../src/lib/api");
    const { importer, LARGE_DROP } = await import("../src/lib/stores/importer.svelte");
    const origX = shell.expandPaths;
    const origS = shell.scanFolders;
    let release: (x: unknown) => void = () => {};
    const big = many("big", LARGE_DROP);
    (shell as { expandPaths: unknown }).expandPaths = () => new Promise((r) => (release = r));
    (shell as { scanFolders: unknown }).scanFolders = async () => ({ cancelled: false, folders: [{ path: "/r/big", display: "~/r/big", expansion: { files: big, folders_walked: 1, hidden_skipped: 0, symlinks_skipped: 0, unreadable: 0, hit_file_cap: false, hit_depth_cap: false, hit_entry_cap: false, cancelled: false } }], refused: [] });
    try {
      const walking = importer.expandAndEnqueue(["/r/big"]);
      memory.active = "Alder"; // the walk is still going
      release({ files: big, folders_walked: 1, hidden_skipped: 0, symlinks_skipped: 0, unreadable: 0, hit_file_cap: false, hit_depth_cap: false, hit_entry_cap: false, cancelled: false });
      await walking;
      await tick(20);
      await folderImport.confirm();
      await tick(150);
      const sent = posts(e.calls);
      expect(sent.length).toBeGreaterThan(0);
      expect(sent.every((c) => c.body!.memory === "Larch")).toBe(true);
    } finally {
      (shell as { expandPaths: unknown }).expandPaths = origX;
      (shell as { scanFolders: unknown }).scanFolders = origS;
      folderImport.close();
      importer.queue = [];
    }
  });
});

describe("cg190 a project deleted or renamed while its rows wait", () => {
  it("the rows settle as failed and the page stops asking for the project", async () => {
    const e = engine();
    const s = new ImporterStore();
    s.enqueue(many("w", 3), "Alder");
    await tick(80);
    // one row of Alder already read and still being extracted
    s.queue = [...s.queue, { id: "x1", path: "/r/x1.md", name: "x1.md", status: "done", result: { doc_id: "x1", extracted: true, extraction: { status: "queued" } } as never, error: null, startedAt: 1, finishedAt: 2, engineId: 99, memory: "Alder" }];
    expect(posts(e.calls).every((c) => c.body!.memory === "Alder")).toBe(true);
    // Alder is deleted (or renamed): the engine answers 404 unknown_memory for it from now on
    setTransport({
      kind: "mock",
      listen: () => {},
      onDragDrop: () => {},
      invoke: async <T,>(_c: string, args?: Record<string, unknown>) => {
        const path = String(args?.path ?? "");
        e.calls.push({ path, body: args?.body as Record<string, unknown> | undefined });
        if (path.includes("memory=Alder")) throw new Error(`404: ${JSON.stringify({ error: "no such project", reason: "unknown_memory" })}`);
        return { items: [], counts: {}, stages: null, extraction: { paused: false } } as T;
      },
    });
    await tick(2600);
    expect(s.queue.some((q) => q.memory === "Alder" && (q.status === "queued" || q.status === "reading"))).toBe(false);
    const asked = () => e.calls.filter((c) => c.path.includes("memory=Alder")).length;
    const before = asked();
    await tick(1300);
    expect(asked()).toBe(before);
  }, 15_000); // it waits about 4 s on real timers by design: the default 5 s limit failed one run in three on a busy Mac
});

describe("cg190 one gone project does not fail another project's rows", () => {
  it("Alder is gone: its rows fail, Larch's rows sent in the same pump still go to Larch", async () => {
    const e = engine();
    const inner = (await import("../src/lib/transport")).transport();
    setTransport({
      ...inner,
      invoke: async <T,>(c: string, args?: Record<string, unknown>) => {
        const b = args?.body as { paths?: string[]; memory?: string } | undefined;
        if (b?.paths && b.memory === "Alder") throw new Error(`404: ${JSON.stringify({ error: "no such project", reason: "unknown_memory" })}`);
        return inner.invoke<T>(c, args);
      },
    });
    const s = new ImporterStore();
    s.queue = [
      { id: "a1", path: "/r/a1.md", name: "a1.md", status: "queued", result: null, error: null, startedAt: null, finishedAt: null, memory: "Alder" },
      { id: "l1", path: "/r/l1.md", name: "l1.md", status: "queued", result: null, error: null, startedAt: null, finishedAt: null, memory: "Larch" },
    ];
    s.enqueue(["/r/l2.md"], "Larch");
    await tick(120);
    const larch = s.queue.filter((q) => q.memory === "Larch");
    expect(larch.length).toBe(2);
    expect(larch.every((q) => q.status !== "failed" && q.engineId != null)).toBe(true);
    // Alder is not on screen: its failed row settles (one notice) and leaves the queue
    expect(s.queue.some((q) => q.id === "a1" && q.status !== "failed")).toBe(false);
    expect(posts(e.calls).every((c) => c.body!.memory === "Larch")).toBe(true);
  });
});
