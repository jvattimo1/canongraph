// cg212 — an imported call's source link opens in the system browser through the shell's
// `cg_open_external`, with a real link and the copy button beside it.
// Deliberate break (applied, failed, reverted): letting the click through (no preventDefault) failed the wiring test.
import { readFileSync } from "node:fs";
import { describe, expect, it, vi } from "vitest";
import { openExternal } from "../src/lib/external";
import { importedLine } from "../src/lib/calls";
import { setTransport, type Transport } from "../src/lib/transport";
import { openExternalApi } from "../src/lib/external";

const src = readFileSync("src/screens/Calls.svelte", "utf8");

describe("opening a source link", () => {
  it("asks the shell with the address as is", async () => {
    const invoke = vi.fn().mockResolvedValue(undefined);
    setTransport({ kind: "mock", invoke, listen: () => {}, onDragDrop: () => {} } as Transport);
    expect(await openExternal("https://www.notion.so/Weekly-sync-0a1b", openExternalApi)).toBeNull();
    expect(invoke).toHaveBeenCalledWith("cg_open_external", { url: "https://www.notion.so/Weekly-sync-0a1b" });
  });

  it("hands the shell's reason back when it refuses", async () => {
    const api = { open: vi.fn().mockRejectedValue("only https addresses are opened") };
    expect(await openExternal("http://example.com/", api)).toBe("only https addresses are opened");
    const api2 = { open: vi.fn().mockRejectedValue(new Error("that address is longer than 2000 characters")) };
    expect(await openExternal("https://example.com/" + "a".repeat(3000), api2)).toMatch(/longer than 2000/);
  });

  it("only a web link is ever offered: no other scheme reaches the link", () => {
    expect(importedLine({ imported_from: { platform: "Notion", url: "javascript:alert(1)" } } as never)?.url).toBeNull();
    expect(importedLine({ imported_from: { platform: "Notion", url: "https://www.notion.so/x" } } as never)?.url).toBe("https://www.notion.so/x");
  });

  it("is wired as a real link that does not navigate the app, beside the copy button", () => {
    const link = src.match(/.*data-testid="source-address".*/)?.[0] ?? "";
    expect(link).toMatch(/<a [^>]*href=\{imp\.url\}/);
    expect(link).toMatch(/e\.preventDefault\(\);\s*void openLink\(imp\.url!\)/);
    expect(link).toMatch(/data-testid="copy-link"/);          // the copy button stays
    expect(src).toMatch(/openExternal\(url\)/);
  });
});
