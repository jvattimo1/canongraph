// cg210 / cg212 — "This is not a call" is asked by the app's own native confirmation (the shell,
// confirm.rs, for the route marked `!`), not by the page: the page sends only the call's id (cg221: no
// title - the shell's sentence names no call), and says nothing when the person pressed Cancel.
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";

const sent: { path: string; body: unknown }[] = [];
let answer: "ok" | "cancelled" = "ok";
vi.mock("../src/lib/api", () => ({
  call: (path: string, body?: unknown) => {
    sent.push({ path, body });
    if (path === "/api/v1/calls/not-a-call" && answer === "cancelled") return Promise.reject(new Error("cancelled"));
    return Promise.resolve({ doc_id: "d1", is_call: false, undo: true, calls: [], total: 0 });
  },
}));

import { callsApi } from "../src/lib/calls";
import { CallsStore } from "../src/lib/stores/calls.svelte";
import { ui } from "../src/lib/stores/ui.svelte";

const src = readFileSync("src/screens/Calls.svelte", "utf8");

describe("'This is not a call' is confirmed by the shell", () => {
  beforeEach(() => {
    sent.length = 0;
    answer = "ok";
    ui.toasts = [];
  });

  it("sends the id and nothing the page chose to show", async () => {
    // cg281: the second argument is the call's PROJECT (null = the open one); there is no title argument
    expect(callsApi.notACall.length).toBeLessThanOrEqual(2);
    await callsApi.notACall("d1");
    expect(sent[0]).toEqual({ path: "/api/v1/calls/not-a-call", body: { id: "d1" } });
    await callsApi.notACall("d2");
    expect(sent[1].body).toEqual({ id: "d2" });
  });

  it("Cancel in the native question leaves everything as it was and says nothing", async () => {
    answer = "cancelled";
    const s = new CallsStore();
    expect(await s.notACall("d1")).toBe(false);
    expect(ui.toasts).toEqual([]);
    expect(sent.map((x) => x.path)).toEqual(["/api/v1/calls/not-a-call"]);   // no reload, no undo kept
    expect(s.lastNotCall).toBeNull();
  });

  it("a yes changes it and offers the undo", async () => {
    const s = new CallsStore();
    expect(await s.notACall("d1")).toBe(true);
    expect(s.lastNotCall).toBe("d1");
    expect(ui.toasts[0]?.title).toBe("Not a call");
  });

  it("the page no longer asks by itself: one click, with the id only", () => {
    const btn = src.match(/.*data-testid="not-a-call".*/)?.[0] ?? "";
    expect(btn).toMatch(/C\.notACall\(d\.doc_id\)/);
    expect(btn).not.toMatch(/callTitle/);
    expect(src).not.toMatch(/not-a-call-confirm|not-a-call-ask|askNotCall/);
  });
});
