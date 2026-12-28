// cg223 — a project whose reading waits behind another says so, never a spinner that looks stuck.
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { ImporterStore, backgroundText } from "../src/lib/stores/importer.svelte";
import { memory } from "../src/lib/stores/memory.svelte";
import { setTransport, type Transport } from "../src/lib/transport";

const tick = (ms = 60) => new Promise((r) => setTimeout(r, ms));

function engine(waiting: { project: string; files: number } | null) {
  let n = 0;
  const t: Transport = {
    kind: "mock",
    listen: () => {},
    onDragDrop: () => {},
    invoke: async <T,>(_cmd: string, args?: Record<string, unknown>) => {
      const path = String(args?.path ?? "");
      const body = args?.body as Record<string, unknown> | undefined;
      if (path.startsWith("/api/v1/imports") && body?.paths) {
        const ps = body.paths as string[];
        return { queued: ps.length, refused: 0, ids: ps.map(() => ++n) } as T;
      }
      if (path.startsWith("/api/v1/imports")) {
        const q = new URLSearchParams(path.split("?")[1] ?? "");
        const ids = (q.get("ids") ?? "").split(",").filter(Boolean).map(Number);
        const items = ids.map((i) => ({ id: i, path: `/r/${i}.md`, name: `${i}.md`, doc_id: null, state: "queued", reason: null }));
        return { items, counts: {}, total: items.length, stages: { searchable: { done: 0, total: items.length }, extracted: { done: 0, total: 0 } }, extraction: { paused: false }, waiting_for: q.get("memory") === "Alder" ? waiting : null } as T;
      }
      return {} as T;
    },
  };
  setTransport(t);
}

beforeEach(() => { memory.active = "Larch"; });
afterEach(() => { memory.active = null; });

describe("cg223 the tray line for a project that waits", () => {
  it("says who it waits for and how many files", async () => {
    engine({ project: "Larch", files: 5 });
    const s = new ImporterStore();
    memory.active = "Alder";
    s.enqueue(["/r/1.md", "/r/2.md", "/r/3.md", "/r/4.md", "/r/5.md"]);
    await tick(80);
    memory.active = "Larch";                       // the person looks at Larch; Alder is in the background
    await tick(1700);
    const b = s.background.find((x) => x.memory === "Alder")!;
    expect(b.waitingFor).toEqual({ project: "Larch", files: 5 });
    expect(backgroundText(b)).toBe("Waiting for Larch to finish · 5 files");
  });

  it("an ordinary background project keeps the old line", () => {
    expect(backgroundText({ memory: "Alder", settled: 2, total: 5 })).toBe("Adding to Alder · 2 of 5");
    expect(backgroundText({ memory: "Alder", settled: 0, total: 5, waitingFor: { project: "Larch", files: 1 } })).toBe("Waiting for Larch to finish · 1 file");
  });

  it("opening the waiting project drops the waiting line", async () => {
    engine({ project: "Larch", files: 2 });
    const s = new ImporterStore();
    memory.active = "Alder";
    s.enqueue(["/r/1.md", "/r/2.md"]);
    await tick(80);
    memory.active = "Larch";
    await tick(1700);
    expect(s.background[0]?.waitingFor).toBeTruthy();
    memory.active = "Alder";
    await tick(1700);
    expect(s.background).toEqual([]);              // on screen: its rows are the page's own
  });
});
