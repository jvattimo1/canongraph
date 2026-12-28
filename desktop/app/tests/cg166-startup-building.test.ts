// cg166 - right after a launch the engine answers a whole-project read it has not computed yet with
// `startup: "building"` + `retry_after`, and computes the first answers one at a time behind. The
// app's `call` asks such a read again after `retry_after` (1-10 s), so a screen keeps its loading
// state instead of showing the empty placeholder ("no documents") as if it were the answer.
//
// Deliberate-break check (apply, see the named test fail, revert): make `startupRetryMs` return
// null -> "asks the documents list again until the real answer arrives" fails.
import { beforeEach, describe, expect, it } from "vitest";
import { call, configureCall, resetFlights, startupRetryMs, STARTUP_WAIT_MS } from "../src/lib/api";
import { isEngineBusy } from "../src/lib/errors";
import { failureOf } from "../src/lib/calm";
import { setTransport, type Transport } from "../src/lib/transport";

type Handler = (cmd: string, args?: Record<string, unknown>) => unknown;
function fake(h: Handler): Transport {
  return {
    kind: "mock",
    async invoke<T>(cmd: string, args?: Record<string, unknown>) {
      return (await h(cmd, args)) as T;
    },
    listen() {},
    onDragDrop() {},
  };
}

const BUILDING = { documents: [], total: 0, truncated: false, startup: "building", retry_after: 3 };
const REAL = { documents: [{ doc_id: "larch-0001.md" }], total: 1, truncated: false };

let sleeps: number[] = [];
beforeEach(() => {
  sleeps = [];
  resetFlights();
  configureCall({ sleep: async (ms) => void sleeps.push(ms) });
});

describe("cg166 start-up 'building' answers", () => {
  it("asks the documents list again until the real answer arrives", async () => {
    let n = 0;
    setTransport(fake(() => (++n < 3 ? BUILDING : REAL)));
    const r = await call<typeof REAL>("/api/v1/documents?limit=50");
    expect(r).toEqual(REAL);
    expect(n).toBe(3);
    expect(sleeps).toEqual([3000, 3000]);
  });

  it("bounds the pause between 1 and 10 seconds", () => {
    expect(startupRetryMs({ startup: "building", retry_after: 0 })).toBe(1000);
    expect(startupRetryMs({ startup: "building", retry_after: 99 })).toBe(10000);
    expect(startupRetryMs({ startup: "building" })).toBe(3000);
    expect(startupRetryMs({ state: "building" })).toBeNull();          // other screens' own states
    expect(startupRetryMs({ decisions_at_risk_state: "building" })).toBeNull();
    expect(startupRetryMs(null)).toBeNull();
  });

  it("never hands the placeholder to a screen: when the wait runs out the read fails as busy", async () => {
    let n = 0;
    setTransport(fake(() => {
      n++;
      return { ...BUILDING, retry_after: 10 };
    }));
    let err: unknown = null;
    const r = await call<typeof BUILDING>("/api/v1/gaps?limit=25").catch((e) => { err = e; return null; });
    expect(r).toBeNull();
    expect(isEngineBusy(err)).toBe(true);               // the screens' calm path: keep or wait
    expect(failureOf(err, false)).toBe("wait");
    expect(failureOf(err, true)).toBe("keep");
    expect(sleeps.reduce((a, b) => a + b, 0)).toBeLessThanOrEqual(STARTUP_WAIT_MS);
    expect(n).toBe(STARTUP_WAIT_MS / 10000 + 1);
  });

  it("never repeats a write that happens to carry the marker", async () => {
    let n = 0;
    setTransport(fake(() => {
      n++;
      return { ok: true, startup: "building", retry_after: 3 };
    }));
    await call("/api/v1/documents/read_again", { doc_id: "larch-0001.md" });
    expect(n).toBe(1);
    expect(sleeps).toEqual([]);
  });
});
