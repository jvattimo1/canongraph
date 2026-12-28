// s2 item 3: a read started before a project switch or a write never answers a read made after it.
import { beforeEach, describe, expect, it } from "vitest";
import { bumpEpoch, call, resetFlights } from "../src/lib/api";
import { setTransport, type Transport } from "../src/lib/transport";

function fake(h: (cmd: string, args?: Record<string, unknown>) => unknown | Promise<unknown>): Transport {
  return { kind: "mock", async invoke<T>(cmd: string, args?: Record<string, unknown>) { return (await h(cmd, args)) as T; }, listen() {}, onDragDrop() {} };
}
const deferred = <T,>() => { let resolve!: (v: T) => void; const promise = new Promise<T>((r) => (resolve = r)); return { promise, resolve }; };

beforeEach(() => resetFlights());

describe("s2 the in-flight read table is keyed by an epoch", () => {
  it("a read made after a project switch does not join one begun before it", async () => {
    const slow = deferred<{ active: string }>();
    let n = 0;
    setTransport(fake((_c, a) => {
      n++;
      if (n === 1) return slow.promise;
      return { active: "Alder" };
    }));
    const before = call<{ active: string }>("/api/v1/profiles");
    bumpEpoch(); // the person switched to Alder
    const after = await call<{ active: string }>("/api/v1/profiles");
    expect(n).toBe(2);
    expect(after.active).toBe("Alder");
    slow.resolve({ active: "Larch" });
    expect((await before).active).toBe("Larch");
  });

  it("a read made after a successful write does not join one begun before it", async () => {
    const slow = deferred<{ rows: number }>();
    let reads = 0;
    setTransport(fake((_c, a) => {
      const args = a as { path: string; body?: unknown };
      if (args.body !== undefined) return { ok: true };
      reads++;
      return reads === 1 ? slow.promise : { rows: 2 };
    }));
    const stale = call<{ rows: number }>("/api/v1/documents");
    await call("/api/v1/documents/x/rename", { name: "y" });
    const fresh = await call<{ rows: number }>("/api/v1/documents");
    expect(reads).toBe(2);
    expect(fresh.rows).toBe(2);
    slow.resolve({ rows: 1 });
    await stale;
  });

  it("two identical reads with no switch or write between them still share one request", async () => {
    const gate = deferred<{ x: number }>();
    let n = 0;
    setTransport(fake(() => { n++; return gate.promise; }));
    const a = call("/api/v1/documents");
    const b = call("/api/v1/documents");
    gate.resolve({ x: 1 });
    await Promise.all([a, b]);
    expect(n).toBe(1);
  });

  it("a failed write does not break joining", async () => {
    const gate = deferred<{ x: number }>();
    let n = 0;
    setTransport(fake((_c, a) => {
      if ((a as { body?: unknown }).body !== undefined) throw new Error("400: no");
      n++;
      return gate.promise;
    }));
    const a = call("/api/v1/documents");
    await call("/api/v1/documents/x/rename", { name: "y" }).catch(() => {});
    const b = call("/api/v1/documents");
    gate.resolve({ x: 1 });
    await Promise.all([a, b]);
    expect(n).toBe(1);
  });
});
