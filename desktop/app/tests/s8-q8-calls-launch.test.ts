// s8 Q8: the calls list is not read at launch; a What changed citation reads it when clicked.
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it } from "vitest";
import { resetFlights } from "../src/lib/api";
import { setTransport } from "../src/lib/transport";
import { CallsStore } from "../src/lib/stores/calls.svelte";

let seen: string[] = [];
function rig() {
  seen = [];
  setTransport({
    kind: "mock", listen() {}, onDragDrop() {},
    async invoke<T>(_c: string, args?: Record<string, unknown>) {
      const p = String(args?.path ?? "").split("?")[0];
      seen.push(p);
      if (p === "/api/v1/calls") return { calls: [{ doc_id: "doc-larch-1", title: "Larch call" }], total: 1 } as T;
      return {} as T;
    },
  });
}
const n = () => seen.filter((p) => p === "/api/v1/calls").length;

describe("s8 Q8 calls at launch", () => {
  beforeEach(() => { resetFlights(); rig(); });

  it("the app shell no longer starts the calls store at launch", () => {
    const app = readFileSync("src/App.svelte", "utf8");
    expect(app).not.toMatch(/callsStore\.start\(\)/);
  });

  it("a project switch or a documents change reads no list until something asked for it", async () => {
    const s = new CallsStore();
    (s as unknown as { wire(): void }).wire();
    expect(n()).toBe(0);
    s.forgetProject();
    expect(n()).toBe(0);
  });

  it("ensureList reads the list once and the citation can then tell a call from a document", async () => {
    const s = new CallsStore();
    await s.ensureList();
    expect(n()).toBe(1);
    expect(s.calls.map((c) => c.doc_id)).toEqual(["doc-larch-1"]);
    await s.ensureList();
    expect(n()).toBe(1);
  });

  it("the Calls screen's start() still reads the list", async () => {
    const s = new CallsStore();
    s.start();
    await new Promise((r) => setTimeout(r, 10));
    expect(n()).toBe(1);
  });
});
