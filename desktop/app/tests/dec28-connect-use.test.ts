import { describe, expect, it } from "vitest";
import { useLine } from "../src/lib/clientState";
import type { ConnectRow } from "../src/lib/types";

const row = (x: Partial<ConnectRow>): ConnectRow => ({ client: "claude_desktop", wired: true, command: "/x", profile: null, config_path: "/c", command_ok: true, ...x });
const now = new Date(2026, 11, 28, 12, 0).getTime();

describe("the connect card says Connected only after a call", () => {
  it("settings alone read as added", () => {
    expect(useLine(row({ use_known: true, last_used: null }), "Claude Desktop", now)).toEqual({ used: false, text: "Added to Claude Desktop, not used in this project yet" });
  });
  it("says nothing about use when it is not recorded, or the engine is older", () => {
    expect(useLine(row({ use_known: false }), "Codex", now).text).toBe("Added to Codex");
    expect(useLine(row({}), "Codex", now).text).toBe("Added to Codex");
  });
  it("a call reads as connected, with when", () => {
    const today = useLine(row({ use_known: true, last_used: new Date(2026, 11, 28, 11, 41).getTime() / 1000 }), "Claude Desktop", now);
    expect(today.used).toBe(true);
    expect(today.text).toMatch(/^Connected, last used here today at /);
    expect(useLine(row({ last_used: new Date(2026, 11, 20, 9, 0).getTime() / 1000 }), "Claude Desktop", now).text).toMatch(/2026/);
  });
});
