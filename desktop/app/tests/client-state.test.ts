import { describe, expect, it } from "vitest";
import { afterWriteNote, clientView, REASON_TEXT } from "../src/lib/clientState";
import type { ConnectRow } from "../src/lib/types";

const row = (o: Partial<ConnectRow>): ConnectRow => ({ client: "claude_desktop", wired: false, command: null, profile: null, config_path: "/x", command_ok: false, ...o });

describe("connect card states", () => {
  it("connected: no button, no reason", () => {
    const v = clientView(row({ wired: true, state: "connected" }));
    expect(v).toMatchObject({ kind: "connected", status: "Connected", button: null, why: null });
  });
  it("needs repair: says why in plain words and offers Repair", () => {
    const v = clientView(row({ wired: true, state: "stale", reason: "pinned_project" }));
    expect(v.kind).toBe("repair");
    expect(v.status).toBe("Needs repair");
    expect(v.why).toBe("Connected to one fixed project, not the one you have open");
    expect(v.button).toBe("Repair");
  });
  it("not connected: Connect", () => {
    expect(clientView(row({ state: "not_connected" }))).toMatchObject({ kind: "connect", status: "Not connected", button: "Connect" });
  });
  it("every reason is plain: no jargon", () => {
    for (const t of Object.values(REASON_TEXT)) expect(t).not.toMatch(/profile|argument|--|mcp|json|toml/i);
  });
  it("a hand-written entry gets an explanation and no button", () => {
    expect(clientView(row({ state: "stale", reason: "hand_edited" })).button).toBeNull();
  });
  it("old engines without a state fall back to wired", () => {
    expect(clientView(row({ wired: true })).kind).toBe("connected");
    expect(clientView(row({ wired: false })).kind).toBe("connect");
  });
  it("after a repair the app must be restarted", () => {
    expect(afterWriteNote("Claude Desktop", true)).toMatch(/Quit and reopen Claude Desktop/);
    expect(afterWriteNote("Codex", false)).toMatch(/already/);
  });
});
