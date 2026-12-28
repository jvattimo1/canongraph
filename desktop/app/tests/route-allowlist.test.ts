// The Rust proxy (`cg_call`) only forwards the routes in src-tauri/allowed_routes.txt. This keeps
// that list and the page in step, both ways:
//   * every engine route the page source names is on the list (else the feature would be refused
//     at run time, in a built app, where nobody tests it), and
//   * every listed route is named by the page (else the list grows into a wider door than the page
//     needs, which is the whole thing it exists to prevent).
// The engine side (every listed route is served) is tests/test_proxy_allowlist.py.
import { describe, expect, it } from "vitest";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";

const ROOT = join(__dirname, "..");
const SRC = join(ROOT, "src");
const LIST = join(ROOT, "..", "src-tauri", "allowed_routes.txt");

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((n) => {
    const p = join(dir, n);
    return statSync(p).isDirectory() ? walk(p) : [p];
  });
}

// NOT scanned: src/mocks (the browser-only fake engine; its calls never reach Rust).
const CODE = walk(SRC).filter((f) => {
  const rel = relative(SRC, f);
  return /\.(svelte|ts)$/.test(f) && !rel.startsWith("mocks");
});

/** `/api/v1/x/${id}?a=b` -> `/api/v1/x/{}`; a bare prefix such as `/api/v1/` or `/api/v1/entity/` is a
 * `startsWith` test, not a route, and is dropped. */
function shape(lit: string): string | null {
  const p = lit.replace(/\$\{[^}]*\}/g, "{}").split("?")[0];
  return p.endsWith("/") ? null : p;
}

function pageRoutes(): Map<string, string[]> {
  const found = new Map<string, string[]>();
  const re = /(["'`])(\/api\/v1\/(?:(?!\1)[^\n])*)\1/g;
  for (const f of CODE) {
    const text = readFileSync(f, "utf8");
    for (const m of text.matchAll(re)) {
      // A nested template (`?${q ? `&x=${y}` : ""}`) ends the match early; everything after the
      // first `?` is dropped by shape() anyway, so the path part is always intact.
      const s = shape(m[2]);
      if (!s) continue;
      found.set(s, [...(found.get(s) ?? []), relative(ROOT, f)]);
    }
  }
  return found;
}

/** `tag` is the optional third token: `!` (confirm every call) or `!if:field` (only when the body
 * has `field: true`). The Rust shell asks the person natively for these (src-tauri/src/confirm.rs). */
function listed(): { method: string; path: string; tag: string | null }[] {
  return readFileSync(LIST, "utf8")
    .split("\n")
    .map((l) => l.trim())
    .filter((l) => l && !l.startsWith("#"))
    .map((l) => {
      const [method, path, tag] = l.split(/\s+/);
      return { method, path, tag: tag ?? null };
    });
}

const norm = (p: string) => p.replace(/\{[^}/]+\}/g, "{}");

describe("proxy route allow-list vs the page", () => {
  it("scans a real tree", () => {
    expect(pageRoutes().size).toBeGreaterThan(60);
    expect(listed().length).toBeGreaterThan(60);
  });

  it("every route the page names is on the allow-list", () => {
    const on = new Set(listed().map((r) => norm(r.path)));
    const missing = [...pageRoutes()].filter(([p]) => !on.has(p)).map(([p, files]) => `${p}  (${files[0]})`);
    expect(missing, "add these to desktop/src-tauri/allowed_routes.txt").toEqual([]);
  });

  it("every allow-listed route is named by the page", () => {
    const named = new Set(pageRoutes().keys());
    const extra = listed().filter((r) => !named.has(norm(r.path))).map((r) => `${r.method} ${r.path}`);
    expect(extra, "remove these from desktop/src-tauri/allowed_routes.txt or call them").toEqual([]);
  });

  it("the confirmation marks are well formed", () => {
    const bad = listed().filter((r) => r.tag !== null && !/^!(if:[A-Za-z0-9_]+)?$/.test(r.tag));
    expect(bad).toEqual([]);
    // only a write can destroy anything
    expect(listed().filter((r) => r.tag !== null && r.method !== "POST")).toEqual([]);
  });

  it("the routes marked `!` are exactly the routes the Rust shell has a dialog sentence for", () => {
    const rs = readFileSync(join(ROOT, "..", "src-tauri", "src", "confirm.rs"), "utf8");
    const withSentence = [...rs.matchAll(/^\s*route: "((?:GET|POST) [^"]+)",$/gm)].map((m) => m[1]).sort();
    const marked = listed().filter((r) => r.tag !== null).map((r) => `${r.method} ${r.path}`).sort();
    expect(marked.length).toBeGreaterThan(0);
    expect(withSentence, "every `!` route needs a sentence in confirm.rs, and every sentence a `!` route").toEqual(marked);
  });

  it("every route marked `!` is one the page calls, and the page handles the Cancel answer", () => {
    // `cg_call` answers "cancelled" when the person says no. A call site that shows that word as an
    // error would be a bug; the sites that make these calls import the quiet check.
    const errs = readFileSync(join(SRC, "lib", "errors.ts"), "utf8");
    expect(errs).toMatch(/export const CANCELLED = "cancelled"/);
    const rs = readFileSync(join(ROOT, "..", "src-tauri", "src", "proxy.rs"), "utf8");
    expect(rs).toMatch(/pub\(crate\) const CANCELLED: &str = "cancelled"/);
    const named = pageRoutes();
    for (const r of listed().filter((x) => x.tag !== null)) {
      expect(named.has(norm(r.path)), `${r.path} is marked but the page never calls it`).toBe(true);
    }
  });
});
