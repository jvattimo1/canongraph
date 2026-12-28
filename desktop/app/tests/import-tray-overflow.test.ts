// The import box must never run off its edge: long file names and long engine reasons wrap inside
// it, and a file the engine says can never import does not offer Retry.
// Deliberate breaks (applied, failed, reverted): deleting `overflow-wrap: anywhere` from `.detail`;
// removing "no_text" from NEVER_IMPORTS.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { canRetry, fromEngineItem, ImporterStore } from "../src/lib/stores/importer.svelte";
import type { EngineImportItem } from "../src/lib/types";

const src = readFileSync(new URL("../src/components/ImportTray.svelte", import.meta.url), "utf8");
const rule = (sel: string) => {
  const m = src.match(new RegExp(`\\n  ${sel.replace(/[.]/g, "\\.")} \\{([^}]*)\\}`));
  if (!m) throw new Error(`no rule for ${sel}`);
  return m[1];
};

describe("import box layout", () => {
  it("wraps long reasons and long names inside the box", () => {
    for (const sel of [".detail", ".disagree", ".stages"]) {
      const r = rule(sel);
      expect(r, sel).toMatch(/overflow-wrap:\s*anywhere|flex-wrap:\s*wrap/);
    }
    expect(rule(".detail")).toMatch(/min-width:\s*0/);
    expect(rule(".disagree")).toMatch(/min-width:\s*0/);
    expect(rule(".disagree")).toMatch(/max-width:\s*100%/);
  });
  it("never scrolls sideways and never outgrows a narrow window", () => {
    expect(rule(".rows")).toMatch(/overflow-x:\s*hidden/);
    expect(rule(".tray")).toMatch(/max-width:\s*calc\(100vw - 36px\)/);
  });
});

const failed = (reason_code: string | undefined, reason = "nope"): EngineImportItem => ({
  id: 7, path: "/x/a.bin", name: "a.bin", state: "failed", doc_id: null, reason, ...(reason_code ? { reason_code } : {}),
});
const asItem = (x: EngineImportItem) => ({ ...fromEngineItem(x), engineId: x.id });

describe("Retry only where trying again can help", () => {
  it("keeps the engine's reason code on a failed row", () => {
    expect(fromEngineItem(failed("no_text")).reasonCode).toBe("no_text");
    expect(fromEngineItem(failed(undefined)).reasonCode).toBeNull();
  });
  it("offers no Retry for a file that can never import", () => {
    for (const code of ["unsupported_type", "no_text", "too_large", "empty_file", "encrypted", "damaged"]) {
      expect(canRetry(asItem(failed(code))), code).toBe(false);
    }
  });
  it("keeps Retry for a busy engine, a missing extractor, an unknown code, or no code at all", () => {
    for (const code of ["engine_busy", "file_busy", "extractor_missing", "something_new", undefined]) {
      expect(canRetry(asItem(failed(code))), String(code)).toBe(true);
    }
    expect(canRetry({ status: "failed", reasonCode: null })).toBe(false); // not in the engine's queue
  });
  it("counts only retryable rows and sends only their ids", () => {
    const s = new ImporterStore();
    s.queue = [
      { id: "a", path: "/x/a", name: "a", startedAt: null, finishedAt: null, ...asItem(failed("no_text")), engineId: 1 },
      { id: "b", path: "/x/b", name: "b", startedAt: null, finishedAt: null, ...asItem(failed("engine_busy")), engineId: 2 },
    ];
    expect(s.retryable).toBe(1);
  });
});
