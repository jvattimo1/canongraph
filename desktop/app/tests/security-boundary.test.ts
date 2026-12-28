// Security invariants the retired vanilla UI (desktop/ui/, deleted in Phase 2) pinned in
// tests/test_desktop_ui_contract.py and tests/test_review_filters.py, carried over to the Svelte app
// so deleting the old tests did not delete the guarantees:
//
//   * index.html carries no inline <script> body (CSP `script-src 'self'` would refuse it)
//   * the webview has no network or file-bytes path of its own: every engine request goes through
//     the transport (`cg_call` in Rust attaches the token and validates the URL), and a dropped
//     file reaches the engine as a PATH, never as bytes read in JS
//   * the page never asks for the Tauri shell / fs / dialog plugins from JS (Rust owns them)
import { describe, expect, it } from "vitest";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";

const ROOT = join(__dirname, "..");
const SRC = join(ROOT, "src");

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((n) => {
    const p = join(dir, n);
    return statSync(p).isDirectory() ? walk(p) : [p];
  });
}

// The mock transport (src/mocks/) only runs in a plain browser without Tauri; it is excluded.
const CODE = walk(SRC).filter((f) => /\.(svelte|ts|js)$/.test(f) && !relative(SRC, f).startsWith("mocks"));

function offenders(re: RegExp): string[] {
  const out: string[] = [];
  for (const f of CODE) {
    readFileSync(f, "utf8")
      .split("\n")
      .forEach((line, i) => {
        if (re.test(line)) out.push(`${relative(ROOT, f)}:${i + 1}: ${line.trim().slice(0, 120)}`);
      });
  }
  return out;
}

describe("security boundary (carried over from the retired desktop/ui)", () => {
  it("index.html has no inline script body", () => {
    const html = readFileSync(join(ROOT, "index.html"), "utf8");
    const scripts = [...html.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/gi)];
    expect(scripts.length).toBeGreaterThan(0);
    for (const m of scripts) {
      expect(m[1]).toMatch(/\bsrc=/);
      expect(m[2].trim()).toBe("");
    }
  });

  it("has no network API of its own — every engine call goes through the transport", () => {
    expect(offenders(/\bfetch\s*\(|XMLHttpRequest|new\s+WebSocket|new\s+EventSource|navigator\.sendBeacon/)).toEqual([]);
  });

  it("never reads dropped file bytes — the engine gets a path", () => {
    expect(offenders(/FileReader|readAsText|readAsDataURL/)).toEqual([]);
    // cg48 — the ONE exception: a drop that is only a PROMISE (an Outlook attachment, a browser
    // download) has no path at all. The page hands its bytes straight to Rust (`cg_stage_import`),
    // which saves them in the app's import area; the engine still gets a path. Exactly one call,
    // in importer.svelte.ts `stageFiles`, on a file the person just dropped.
    const reads = offenders(/\.arrayBuffer\s*\(/);
    expect(reads).toHaveLength(1);
    expect(reads[0]).toMatch(/^src\/lib\/stores\/importer\.svelte\.ts:\d+:.*stage\(f\.name/);
  });

  it("never calls a Tauri plugin command from JS (shell / fs / dialog stay Rust-only)", () => {
    expect(offenders(/["'`]plugin:(shell|fs|dialog|http|process)\|/)).toEqual([]);
    expect(offenders(/__TAURI__\.(shell|fs|dialog|http|process)\b/)).toEqual([]);
  });
});
