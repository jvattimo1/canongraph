// cg246: the session log on the page: plain words for entries, the routes it calls, and the rules the
// page keeps (no {@html}; the clear goes through the destructive route; empty states in plain words).
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import {
  appName, countsLine, entryWords, placeLine, savedAnswerId, sessionsApi, SESSIONS_EMPTY, SESSIONS_OFF, sizeLine,
} from "../src/lib/sessions";
import { setTransport, type Transport } from "../src/lib/transport";

const src = (p: string) => readFileSync(join(__dirname, "..", "src", p), "utf8");

describe("words", () => {
  it("names the app, or says an AI app when the client gave no name", () => {
    expect(appName("claude-code")).toBe("claude-code");
    expect(appName(null)).toBe("An AI app");
    expect(appName("  ")).toBe("An AI app");
  });
  it("counts calls, documents read and writes", () => {
    expect(countsLine({ calls: 1, documents_read: 1, written: 0 })).toBe("1 call · 1 document read");
    expect(countsLine({ calls: 12, documents_read: 4, written: 2 })).toBe("12 calls · 4 documents read · 2 written");
  });
  it("describes an entry and the places it named, with the removed ones counted", () => {
    expect(entryWords({ tool: "search", action: null })).toBe("Searched");
    expect(entryWords({ tool: "manage", action: "save_answer" })).toBe("Saved an answer");
    const line = placeLine({ returned: [["a.md", "p.2"]], n_returned: 1, removed: 2 }, { "a.md": "Lease" });
    expect(line).toBe("Lease · p.2 (2 places removed)");
  });
  it("finds a saved answer in an entry", () => {
    expect(savedAnswerId(["saved_answer", "12"])).toBe(12);
    expect(savedAnswerId(["note", "notes/x"])).toBeNull();
    expect(savedAnswerId(["saved_answer", "abc"])).toBeNull();
  });
  it("says in plain words when there is nothing, and when it is off", () => {
    expect(SESSIONS_EMPTY).toMatch(/Nothing recorded yet/);
    expect(SESSIONS_OFF).toMatch(/off for this project/);
    expect(sizeLine({ bytes: 0, calls: 0, sessions: 0 })).toMatch(/^Nothing recorded/);
    expect(sizeLine({ bytes: 20480, calls: 31, sessions: 3 })).toBe("3 sessions, 31 calls: 20 KB on this Mac.");
  });
});

describe("the routes", () => {
  it("calls the session routes, and the clear is a POST with a body", async () => {
    const seen: { command: string; args?: Record<string, unknown> }[] = [];
    const t: Transport = {
      kind: "mock",
      invoke: async (command, args) => { seen.push({ command, args }); return {} as never; },
      listen() {}, onDragDrop() {},
    };
    setTransport(t);
    await sessionsApi.list("lease rent");
    await sessionsApi.one("abc-1");
    await sessionsApi.clear();
    const paths = seen.map((s) => JSON.stringify(s.args));
    expect(paths[0]).toContain("/api/v1/sessions?limit=50&q=lease%20rent");
    expect(paths[1]).toContain("/api/v1/sessions/abc-1");
    expect(paths[2]).toContain("/api/v1/session-log/clear");
    expect(paths[2]).toContain("body");
  });
});

describe("the page rules", () => {
  it("shows query text as text, never as HTML", () => {
    for (const f of ["components/SessionsCard.svelte", "components/SessionLogPanel.svelte", "lib/sessions.ts"]) {
      expect(src(f)).not.toMatch(/\{@html/);
      expect(src(f)).not.toMatch(/innerHTML/);
    }
  });
  it("Activity lists the sessions and Settings holds the switch and the clear", () => {
    expect(src("screens/Activity.svelte")).toContain("<SessionsCard />");
    expect(src("screens/Settings.svelte")).toContain("<SessionLogPanel bare />");
    expect(src("components/SessionLogPanel.svelte")).toContain("Clear this project's session log");
    expect(src("components/SessionLogPanel.svelte")).toContain("Keep a record of what AI apps do in this project");
  });
});
