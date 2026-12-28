// The call offer is its own window and page (main.ts mounts MeetingOffer, not App), so it must set
// up its own connection to the app. Before this, it never did: every call threw "transport used
// before initTransport()" synchronously, outside any .catch, so nothing reached the app and no error
// showed — the buttons did nothing and only the app's own 45 s close took the window away.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { offerActions } from "../src/lib/offer";

const src = readFileSync(new URL("../src/components/MeetingOffer.svelte", import.meta.url), "utf8");

describe("call offer window", () => {
  it("waits for its connection before it asks or answers", async () => {
    const order: string[] = [];
    let open!: () => void;
    const ready = new Promise<void>((r) => (open = () => { order.push("ready"); r(); }));
    const api = {
      offer: async () => { order.push("offer"); return { id: "m", title: "Weekly", starts_at: 0, attendees: [] }; },
      offerAnswer: async (record: boolean) => { order.push(`answer:${record}`); },
    };
    let shown: unknown = null;
    const a = offerActions(ready, api, (m) => (shown = m), () => order.push("error"));
    const loading = a.load();
    const answering = a.answer(true);
    open();
    await Promise.all([loading, answering]);
    expect(order).toEqual(["ready", "offer", "answer:true"]);
    expect(shown).toMatchObject({ title: "Weekly" });
  });

  it("shows an error that is thrown at once, instead of losing it", async () => {
    const errors: unknown[] = [];
    const api = {
      offer: () => { throw new Error("transport used before initTransport()"); },
      offerAnswer: () => { throw new Error("no connection"); },
    };
    const a = offerActions(Promise.resolve(), api as never, () => {}, (e) => errors.push(e));
    await a.load();
    await a.answer(false);
    expect(errors.map((e) => (e as Error).message)).toEqual(["transport used before initTransport()", "no connection"]);
  });

  it("is wired that way in the window itself", () => {
    expect(src).toMatch(/initTransport\(\)/);
    expect(src).toMatch(/offerActions\(/);
    expect(src).not.toMatch(/recApi\.offerAnswer\(record\)\.catch/);
  });
});
