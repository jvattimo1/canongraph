// The anonymous "app opened" count: Settings has one plain switch, on by default, with one sentence
// that lists exactly what is sent. No sign-in exists anywhere in the page. Invented data only.
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { describe, expect, it } from "vitest";
import { render } from "svelte/server";
import { setTransport, type Transport } from "../src/lib/transport";
import { usage, LEAD, NO_KEY_SENTENCE, SENT_SENTENCE, SWITCH_LABEL, UNKNOWN_SENTENCE } from "../src/lib/usageCount";
import { UsageNotice, usageNotice } from "../src/lib/stores/usageNotice.svelte";
import UsagePanel from "../src/components/UsagePanel.svelte";

const SRC = new URL("../src", import.meta.url).pathname;
const walk = (d: string): string[] => readdirSync(d).flatMap((f) => { const p = join(d, f); return statSync(p).isDirectory() ? walk(p) : [p]; });

function fake(): Transport & { calls: [string, unknown][] } {
  let enabled = true;
  const calls: [string, unknown][] = [];
  return {
    calls,
    invoke: async (cmd: string, args?: Record<string, unknown>) => {
      calls.push([cmd, args]);
      if (cmd === "cg_usage_set") enabled = !!args?.enabled;
      return { enabled, configured: true } as never;
    },
  } as unknown as Transport & { calls: [string, unknown][] };
}

describe("the usage switch", () => {
  it("says what it does in plain words, and lists exactly what is sent", () => {
    expect(SWITCH_LABEL).toBe("Send an anonymous count that the app was opened (no documents, no names)");
    for (const w of ["app version", "operating system", "CPU"]) expect(SENT_SENTENCE).toContain(w);
    expect(SENT_SENTENCE).not.toMatch(/email|user id|document name/i);
    expect(SENT_SENTENCE).toContain("IP address");
  });

  it("makes no blanket claim that nothing leaves the Mac or that all documents stay", () => {
    const all = [SENT_SENTENCE, LEAD, NO_KEY_SENTENCE, readFileSync(new URL("../src/components/UsagePanel.svelte", import.meta.url), "utf8")].join("\n");
    expect(all).not.toMatch(/nothing else leaves/i);
    expect(all).not.toMatch(/stay on this Mac/i);
    expect(LEAD).toContain("only through features you switch on");
  });

  it("a build with no key says it sends no count and shows no switch", () => {
    // the shell reports configured:false; the panel's markup is chosen on it
    const src = readFileSync(new URL("../src/components/UsagePanel.svelte", import.meta.url), "utf8");
    expect(src).toContain("{:else if !configured}");
    expect(src.indexOf("NO_KEY_SENTENCE")).toBeGreaterThan(-1);
    expect(src.indexOf("{:else if !configured}")).toBeLessThan(src.indexOf('data-testid="usage-switch"'));
  });

  it("claims nothing about what is sent when the shell cannot be asked", async () => {
    setTransport({ invoke: async () => { throw new Error("no shell"); } } as unknown as Transport);
    await usageNotice.load();
    const html = render(UsagePanel, { props: {} }).body;
    expect(html).toContain(UNKNOWN_SENTENCE);
    expect(html).not.toContain(NO_KEY_SENTENCE);
    expect(html).not.toContain('data-testid="usage-switch"');
    setTransport(fake());
    await usageNotice.load(); // asked again and answered: the switch is back
    expect(usageNotice.unknown).toBe(false);
    expect(render(UsagePanel, { props: {} }).body).toContain('data-testid="usage-switch"');
    expect(new UsageNotice().visible).toBe(false);
  });

  it("is on by default, and asking the shell is how the choice is read and stored", async () => {
    const t = fake();
    setTransport(t);
    expect((await usage.status()).enabled).toBe(true);
    expect((await usage.set(false)).enabled).toBe(false);
    expect((await usage.status()).enabled).toBe(false);
    expect(t.calls.map((c) => c[0])).toEqual(["cg_usage_status", "cg_usage_set", "cg_usage_status"]);
  });

  it("renders the switch with its label and sentence", () => {
    const html = render(UsagePanel, { props: {} }).body;
    expect(html).toContain("Send an anonymous count that the app was opened (no documents, no names)");
    expect(html).toContain("app version");
  });
});

// Ported from the deleted analytics-schema test: only the Rust sender may talk to an analytics vendor.
describe("only the Rust sender talks to an analytics vendor", () => {
  const ROOT = new URL("../../..", import.meta.url).pathname;
  const VENDOR = /posthog|segment\.io|api\.segment|mixpanel|amplitude|google-analytics|googletagmanager|sentry\.io|@sentry/i;
  const ALLOWED = new Set(["desktop/src-tauri/src/usage.rs", "desktop/src-tauri/src/usage/schema.json", "desktop/src-tauri/usage.config.json"]);
  const SKIP = /node_modules|\/target\/|\/dist\/|\.git\/|package-lock|Cargo\.lock|\/docs\/|\/legal\/|\/site\/|\.md$|\.txt$|\/tests\/|\/scripts\/|\.sh$|\.yml$|\.yaml$/;
  it("names no analytics vendor outside usage.rs, its schema and its config", () => {
    const hits: string[] = [];
    for (const dir of ["desktop/app/src", "desktop/src-tauri/src", "canongraph"]) {
      for (const f of walk(join(ROOT, dir))) {
        const rel = relative(ROOT, f);
        if (SKIP.test("/" + rel) || ALLOWED.has(rel) || !/\.(svelte|ts|rs|py|json|js)$/.test(f)) continue;
        if (VENDOR.test(readFileSync(f, "utf8"))) hits.push(rel);
      }
    }
    expect(hits).toEqual([]);
  });
});

describe("no sign-in anywhere in the page", () => {
  it("has no auth folder, no auth command and no entitlement word in the sources", () => {
    const files = walk(SRC).filter((f) => /\.(svelte|ts)$/.test(f));
    expect(files.filter((f) => relative(SRC, f).startsWith("lib/auth/"))).toEqual([]);
    const bad = files.filter((f) => /cg_auth_|auth:\/\/|entitled|entitlement|SignInScreen|AuthGate|cg_analytics_/.test(readFileSync(f, "utf8")));
    expect(bad.map((f) => relative(SRC, f))).toEqual([]);
  });
});
