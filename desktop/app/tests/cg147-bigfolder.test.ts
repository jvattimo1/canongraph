// cg147 — the owner dropped a data room and the import stopped at 500 with no word about the rest.
import { describe, expect, it } from "vitest";
import { cutNotice, folderPlan, largeNotice, LARGE_IMPORT } from "../src/lib/stores/folderImport.svelte";
import { ENQUEUE_CHUNK, expansionNote, ImporterStore } from "../src/lib/stores/importer.svelte";
import { setTransport, type Transport } from "../src/lib/transport";

const x = (files: string[], extra: Record<string, unknown> = {}) => ({ files, folders_walked: 1, hidden_skipped: 0, symlinks_skipped: 0, unreadable: 0, hit_file_cap: false, hit_depth_cap: false, hit_entry_cap: false, cancelled: false, ...extra });
const many = (n: number) => Array.from({ length: n }, (_, i) => `/r/f${i}.md`);
const pickOf = (e: ReturnType<typeof x>) => ({ cancelled: false, folders: [{ path: "/r", display: "~/r", expansion: e }], refused: [] });

describe("a big drop says so before it starts", () => {
  it("an ordinary folder gets no notice", () => {
    expect(largeNotice(folderPlan(pickOf(x(many(40))), null))).toBeNull();
    expect(cutNotice(folderPlan(pickOf(x(many(40))), null))).toBeNull();
  });
  it("a thousand files or more says it will take a while and that the person can keep working", () => {
    const msg = largeNotice(folderPlan(pickOf(x(many(LARGE_IMPORT))), null));
    expect(msg).toMatch(/1,000 files/);
    expect(msg).toMatch(/take a while/);
    expect(msg).toMatch(/keep working/);
  });
  it("a cut list says exactly how many were found, taken and left out", () => {
    const plan = folderPlan(pickOf(x(many(10), { hit_file_cap: true, files_over_cap: 25 })), null);
    expect(plan.leftOut).toBe(25);
    const msg = cutNotice(plan)!;
    expect(msg).toContain("at least 35 files");
    expect(msg).toContain("10 will be imported now");
    expect(msg).toContain("25 are left out");
    expect(msg).toMatch(/Import the rest/);
  });
  it("a walk that stopped on the entry bound says part of the folder was not scanned", () => {
    const plan = folderPlan(pickOf(x(many(3), { hit_entry_cap: true })), null);
    expect(cutNotice(plan)).toMatch(/could not be scanned/);
  });
  it("the plain-drop note names the numbers, not just 'the file limit'", () => {
    const note = expansionNote(x(many(10), { hit_file_cap: true, files_over_cap: 5 }) as never)!;
    expect(note.capped[0]).toMatch(/Found 15 files, importing 10; 5 were left out/);
  });
});

describe("thousands of files reach the engine in short requests, none dropped", () => {
  it("sends the queue in chunks and records every engine id", async () => {
    const sent: number[] = [];
    let next = 1;
    const t: Transport = {
      kind: "mock",
      listen: () => {},
      onDragDrop: () => {},
      invoke: async <T,>(_cmd: string, args?: Record<string, unknown>) => {
        const body = args?.body as { paths?: string[] } | undefined;
        if (args?.path === "/api/v1/imports" && body?.paths) {
          sent.push(body.paths.length);
          return { queued: body.paths.length, refused: 0, ids: body.paths.map(() => next++) } as T;
        }
        return { items: [], counts: {}, stages: null, extraction: {} } as T;
      },
    };
    setTransport(t);
    const s = new ImporterStore();
    const n = ENQUEUE_CHUNK * 2 + 123;
    s.enqueue(many(n));
    await new Promise((r) => setTimeout(r, 50));
    expect(sent.reduce((a, b) => a + b, 0)).toBe(n);
    expect(Math.max(...sent)).toBeLessThanOrEqual(ENQUEUE_CHUNK);
    expect(sent.length).toBe(3);
    expect(s.queue.filter((q) => q.engineId == null)).toHaveLength(0);
  });
});
