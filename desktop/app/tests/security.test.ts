// The brief's security invariants, enforced over every source file:
//   no {@html}; no inline event-handler attributes in markup strings; no DOM-markup injection APIs;
//   no external URLs (fonts and libs are bundled; CSP is `self`); every colour literal in tokens.css.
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

const CODE = [...walk(SRC), join(ROOT, "index.html")].filter((f) => /\.(svelte|ts|js|css|html)$/.test(f));
const rel = (f: string) => relative(ROOT, f);
const read = (f: string) => readFileSync(f, "utf8");

function offenders(re: RegExp, files = CODE): string[] {
  const out: string[] = [];
  for (const f of files) {
    read(f)
      .split("\n")
      .forEach((line, i) => {
        if (re.test(line)) out.push(`${rel(f)}:${i + 1}: ${line.trim().slice(0, 120)}`);
      });
  }
  return out;
}

describe("security invariants", () => {
  it("scans a real tree", () => {
    expect(CODE.length).toBeGreaterThan(30);
  });

  it("never renders raw HTML ({@html})", () => {
    expect(offenders(/\{@html\b/)).toEqual([]);
  });

  it("never uses markup-injection DOM APIs", () => {
    expect(offenders(/\.(innerHTML|outerHTML)\s*=|insertAdjacentHTML|document\.write\(/)).toEqual([]);
  });

  it("has no inline event-handler attributes in markup strings", () => {
    // Svelte's `onclick={fn}` compiles to addEventListener and is allowed; a QUOTED handler
    // (`onclick="…"`) is an inline script the CSP would refuse — and a code smell anywhere.
    expect(offenders(/\bon[a-z]+\s*=\s*["'`]/)).toEqual([]);
  });

  it("references no external URL — everything is bundled", () => {
    // One address is allowed, in one file: the feedback page, which only the person's browser opens (next test).
    const files = CODE.filter((f) => !f.endsWith(join("lib", "feedback.ts")));
    expect(files.length).toBe(CODE.length - 1);
    expect(offenders(/\b(https?:)?\/\/[a-z0-9-]+\.[a-z]{2,}/i, files)).toEqual([]);
  });

  it("the feedback page is the only address, and nothing but openExternal gets it", () => {
    const text = read(join(SRC, "lib", "feedback.ts"));
    expect(text.match(/https?:\/\/[^"'`\s]+/g)).toEqual(["https://canongraph.net/feedback/"]);
    expect(text).not.toMatch(/fetch\(|XMLHttpRequest|sendBeacon|WebSocket|window\.open/);
    const users = CODE.filter((f) => !f.endsWith(join("lib", "feedback.ts")) && /feedbackUrl|FEEDBACK_PAGE/.test(read(f)));
    expect(users.map((f) => f.slice(SRC.length + 1))).toEqual([join("components", "tutorial", "RailHelp.svelte")]);
    const uses = read(users[0]).split("\n").filter((l) => /feedbackUrl|FEEDBACK_PAGE/.test(l) && !/^\s*import /.test(l));
    expect(uses.length).toBe(1);
    expect(uses[0]).toContain("openExternal(feedbackUrl())");
  });

  it("keeps every colour literal in tokens.css", () => {
    const files = CODE.filter((f) => !f.endsWith("tokens.css"));
    const hex = offenders(/(^|[^&\w])#(?:[0-9a-f]{8}|[0-9a-f]{6}|[0-9a-f]{3,4})(?![\w-])/i, files);
    const fn = offenders(/\b(rgba?|hsla?|oklch|oklab)\(\s*[\d.]/i, files);
    expect([...hex, ...fn]).toEqual([]);
  });

  it("bundles its fonts as same-origin woff2 files", () => {
    const tokens = read(join(SRC, "styles", "tokens.css"));
    expect(tokens).toMatch(/url\("\.\.\/assets\/fonts\/Geist-Variable\.woff2"\)/);
    expect(tokens).toMatch(/url\("\.\.\/assets\/fonts\/GeistMono-Variable\.woff2"\)/);
  });
});
