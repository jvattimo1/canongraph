// cg307: Settings has five plain sections (AI, Project, Calls, Appearance, Advanced) instead of ten.
// Rendered on the server side of Svelte (no browser): the page is built from invented data and read as HTML.
//
// DELIBERATE BREAK (applied, saw fail, restored): mapping "connections" to "advanced" in settingsAddress.ts
// failed "each old address lands on the section that holds its content"; moving "Calls today" out of the
// closed Limits group failed "no count of calls outside Limits".
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { render } from "svelte/server";
import { ADDRESSES, settingsTarget } from "../src/lib/settingsAddress";
import type { ReadingStatus, RereadingStatus } from "../src/lib/api";

const src = (p: string) => readFileSync(new URL(p, import.meta.url), "utf8");

const READING: ReadingStatus = {
  settings: { engine: "claude", auto: true, read_model: "m", card_model: "m", budget_usd: 1, daily_usd: 5, daily_calls: 40 },
  running: false,
  spent_today: 1,
  calls_today: 7,
  provider: "claude-code",
  providers: [
    { id: "claude-code", label: "Claude Code", receiver: "Anthropic, through your own Claude Code", off_mac: true, ready: true, state: "ready" },
    { id: "codex", label: "Codex", receiver: "OpenAI, through your own Codex", off_mac: true, ready: false, state: "not_installed", why: "not found" },
  ] as ReadingStatus["providers"],
  disclosures: {},
  consent: { version: "v1", text: "Documents go to the provider you chose.", last_change: null },
  last: { at: new Date().toISOString(), route: "new", cost_usd: 0.1, calls: 3, seconds: 20, dropped_unquoted: 0, tokens_read: 100, relations: 4, conflicts: 1, documents: 2 },
};
const REREADING: RereadingStatus = {
  on: true, per_run: 4, per_day: 20, available: true, why_not: null,
  disclosure: "Re-reading sends notes about the project.", today: 2, running: false, now: { code: "ok", note: "Nothing to re-read." },
  agreed: true, agreement: { version: "r1", text: "Agree to re-reading." },
  runs: [{ id: "r1", at: "2026-01-02T09:10:00", calls: 3, made: 2, dropped: 0, failed: null, by: "app" }],
};

async function page(param: string | null, opts: { reading?: ReadingStatus | null; rereading?: RereadingStatus | null } = {}): Promise<string> {
  const { default: Settings } = await import("../src/screens/Settings.svelte");
  const { ui } = await import("../src/lib/stores/ui.svelte");
  const { seedReadingForTest } = await import("../src/components/ReadingPanel.svelte");
  const { seedRereadingForTest } = await import("../src/components/RereadingPanel.svelte");
  seedReadingForTest(opts.reading === undefined ? READING : opts.reading);
  seedRereadingForTest(opts.rereading === undefined ? REREADING : opts.rereading);
  ui.route = { screen: "settings", param } as typeof ui.route;
  return render(Settings, { props: {} }).body;
}
/** the page with every closed <details> removed: what a person sees before opening anything */
function visible(html: string): string {
  let out = html;
  // innermost first, so a closed group nested in an open one is dropped too
  for (let i = 0; i < 5; i++) out = out.replace(/<details(?![^>]*\sopen)[^>]*>(?:(?!<details)[\s\S])*?<\/details>/g, "");
  return out;
}
const text = (html: string) => html.replace(/<!--[\s\S]*?-->/g, "").replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
const nav = (html: string) => /aria-current="page"[^>]*>(?:<svg[\s\S]*?<\/svg>)?(?:<!---->)?([A-Za-z]+)<\/button>/.exec(html)?.[1];

describe("the five sections and the old addresses", () => {
  it("every old address lands on the section that holds its content", () => {
    const want: Record<string, [string, string | undefined]> = {
      memories: ["project", undefined],
      sources: ["project", undefined],
      calls: ["calls", undefined],
      models: ["advanced", "models"],
      connections: ["ai", undefined],
      account: ["advanced", "account"],
      appearance: ["appearance", undefined],
      diagnostics: ["advanced", "health"],
      advanced: ["advanced", undefined],
      about: ["advanced", "about"],
    };
    for (const [id, [section, open]] of Object.entries(want)) {
      expect(settingsTarget(id).section, id).toBe(section);
      expect(settingsTarget(id).open, id).toBe(open);
    }
    expect(settingsTarget(null).section).toBe("ai");
    expect(settingsTarget("nonsense").section).toBe("ai");
    expect(Object.keys(ADDRESSES)).toEqual(expect.arrayContaining(["ai", "project", "calls", "appearance", "advanced"]));
  });
  it("each old address renders its content: the right section, the right group open", async () => {
    const marks: Record<string, string[]> = {
      memories: ['data-testid="sec-project"', "All projects"],
      sources: ['id="set-sources"', "Watched folders"],
      calls: ["Drop a recording of a call"],
      models: ['data-testid="adv-models"'],
      connections: ['id="set-ai-apps"', 'data-testid="client-'],
      account: ['data-testid="adv-account"'],
      appearance: ['data-testid="sec-appearance"', "Reduce motion"],
      diagnostics: ['data-testid="adv-health"'],
      advanced: ['data-testid="sec-advanced"'],
      about: ['data-testid="adv-about"'],
    };
    const sectionOf: Record<string, string> = {
      memories: "Project", sources: "Project", calls: "Calls", models: "Advanced", connections: "AI",
      account: "Advanced", appearance: "Appearance", diagnostics: "Advanced", advanced: "Advanced", about: "Advanced",
    };
    for (const [id, ms] of Object.entries(marks)) {
      const html = await page(id);
      for (const m of ms.filter(Boolean)) expect(html, `${id} -> ${m}`).toContain(m);
      expect(nav(html), id).toBe(sectionOf[id]);
    }
    // the group an address names is open, the others are closed
    const d = await page("diagnostics");
    expect(d).toMatch(/<details[^>]*data-testid="adv-health"[^>]*\sopen/);
    expect(d).not.toMatch(/<details[^>]*data-testid="adv-models"[^>]*\sopen/);
    const a = await page("advanced");
    expect(a).not.toMatch(/<details[^>]*data-testid="adv-\w+"[^>]*\sopen/);
  });
  it("the nav lists the five sections in order", async () => {
    const html = await page(null);
    const labels = [...html.replace(/<!--[\s\S]*?-->/g, "").matchAll(/<\/svg>(AI|Project|Calls|Appearance|Advanced)<\/button>/g)].map((m) => m[1]);
    expect(labels).toEqual(["AI", "Project", "Calls", "Appearance", "Advanced"]);
    expect(nav(html)).toBe("AI");
  });
  it("every caller's address is one the page knows", () => {
    const files = ["screens/Ask.svelte", "screens/Overview.svelte", "screens/Calls.svelte", "components/TopBar.svelte", "components/Welcome.svelte",
      "components/Rail.svelte", "components/RecordPanel.svelte", "lib/stores/importer.svelte.ts", "lib/tutorial/steps.ts", "screens/Settings.svelte"];
    const seen = new Set<string>();
    for (const f of files) for (const m of src(`../src/${f}`).matchAll(/ui\.go\("settings", "(\w+)"|param: "(\w+)"|ui\.go\("settings", (\w+)\.id\)/g)) if (m[1] || m[2]) seen.add((m[1] ?? m[2])!);
    expect([...seen].sort()).toEqual(expect.arrayContaining(["calls", "connections", "diagnostics", "memories", "models"]));
    for (const id of seen) expect(ADDRESSES[id], id).toBeTruthy();
  });
});

describe("the AI section", () => {
  it("shows the provider choice, the three things it does, and the AI apps", async () => {
    const html = await page("ai");
    expect(html).toContain('data-testid="reading-providers"');
    expect(html).toContain('data-testid="reading-provider-claude-code"');
    expect(html).toContain('data-testid="reading-provider-codex"');
    expect(text(html)).toContain("Who receives the text: Anthropic, through your own Claude Code");
    expect(text(html)).toContain("Documents go to the provider you chose.");     // the agreement wording, as the engine sent it
    for (const id of ["reading-auto", "rereading-on", "ai-summaries-link"]) expect(html, id).toContain(id);
    expect(html).toContain("Write call summaries");
    expect(html).toContain('data-testid="client-');
    // order: choice, what it does, limits, apps
    const at = (m: string) => html.indexOf(m);
    expect(at("reading-providers")).toBeLessThan(at('data-testid="ai-does"'));
    expect(at('data-testid="ai-does"')).toBeLessThan(at('data-testid="ai-limits"'));
    expect(at('data-testid="ai-limits"')).toBeLessThan(at('id="set-ai-apps"'));
  });
  it("shows the reading switch greyed, with a reason, before an AI is chosen", async () => {
    const off: ReadingStatus = { ...READING, provider: null, settings: { ...READING.settings, engine: "off" } };
    const html = await page("ai", { reading: off });
    expect(html).toContain('data-testid="reading-auto"');
    expect(text(html)).toContain("Choose an AI above");
    expect(html).toContain('data-testid="rereading-on"');
  });
  it("shows the agreement step for re-reading, as worded, before its switch", async () => {
    const html = await page("ai", { rereading: { ...REREADING, agreed: false } });
    expect(html).toContain('data-testid="rereading-agreement"');
    expect(text(html)).toContain("Agree to re-reading.");
    expect(html).not.toContain('data-testid="rereading-on"');
  });
  it("Limits is a closed group holding the day's limit, the re-reading numbers and the run history", async () => {
    const html = await page("ai");
    const m = /<details[^>]*data-testid="ai-limits"([^>]*)>([\s\S]*?)<\/details>/.exec(html);
    expect(m).toBeTruthy();
    expect(m![1]).not.toMatch(/\sopen/);
    for (const id of ["reading-daily-calls", "reading-calls-today", "rereading-per-run", "rereading-per-day", "rereading-runs"]) expect(m![2], id).toContain(id);
  });
  it("no count of calls is shown outside Limits while it is closed", async () => {
    const html = await page("ai");
    expect(text(html)).toMatch(/\bcalls? (a|per) (run|day)\b/i);       // it IS on the page, inside Limits ...
    expect(text(html)).toContain("Calls today");
    const seen = text(visible(html));
    expect(seen).not.toMatch(/\bcalls? (a|per) (run|day)\b/i);          // ... and not outside it
    expect(seen).not.toContain("Calls today");
    expect(seen).not.toMatch(/\d+ calls?\b/i);
    expect(seen).toMatch(/Last read today \d\d:\d\d/);                  // the one quiet line
    // open on request (the "limits" address): then it is there
    const opened = text(visible(await page("limits")));
    expect(opened).toContain("Calls today");
    expect(opened).toMatch(/\bcalls? (a|per) (run|day)\b/i);
  });
  it("says Reading now while a run is going", async () => {
    const html = await page("ai", { reading: { ...READING, running: true } });
    expect(text(visible(html))).toContain("Reading now");
  });
});

describe("the other sections", () => {
  it("Project: details, kind, fiscal year, then sources, then all projects, with source authority under More", async () => {
    const html = await page("project");
    const at = (m: string) => html.indexOf(m);
    expect(at("Details of")).toBeGreaterThan(0);
    expect(at("Details of")).toBeLessThan(at('data-testid="project-sources"'));
    expect(at('data-testid="project-sources"')).toBeLessThan(at("All projects"));
    expect(at("All projects")).toBeLessThan(at("Import a project"));
    const more = /<details[^>]*data-testid="project-more"([^>]*)>([\s\S]*?)<\/details>/.exec(html);
    expect(more![1]).not.toMatch(/\sopen/);
    expect(more![2]).toContain("Source authority");
    expect(text(visible(html))).not.toContain("Source authority");
  });
  it("Calls: credits and licences are in a closed group", async () => {
    const { callsStore } = await import("../src/lib/stores/calls.svelte");
    expect(callsStore).toBeTruthy();
    const s = src("../src/components/CallTranscriptionPanel.svelte");
    expect(s).toMatch(/<details[^>]*data-testid="tx-credits">\s*<summary>Credits and licences<\/summary>[\s\S]*tx-attribution/);
    expect(s).not.toMatch(/<details[^>]*tx-credits[^>]*\sopen/);
  });
  it("Appearance: theme and motion up front, world and the palette under More", async () => {
    const html = await page("appearance");
    const more = /<details[^>]*data-testid="appearance-more"([^>]*)>([\s\S]*?)<\/details>/.exec(html);
    expect(more![1]).not.toMatch(/\sopen/);
    expect(more![2]).toContain("World");
    expect(more![2]).toContain("Entity palette");
    const seen = text(visible(html));
    expect(seen).toContain("Theme");
    expect(seen).toContain("Reduce motion");
    expect(seen).not.toContain("Entity palette");
  });
  it("Advanced: each group is closed, with a one-line description", async () => {
    const html = await page("advanced");
    const groups = [...html.matchAll(/<details[^>]*data-testid="adv-(\w+)"([^>]*)>\s*<summary[^>]*><b>([^<]+)<\/b><span[^>]*>([^<]+)<\/span>/g)];
    expect(groups.map((g) => g[1])).toEqual(["models", "command", "session", "pack", "agents", "schema", "account", "health", "readiness", "share", "output", "rebuild", "about"]);
    for (const g of groups) { expect(g[2]).not.toMatch(/\sopen/); expect(g[4].length).toBeGreaterThan(10); }
  });
  it("Advanced holds the own-command box and the old controls keep their test ids", async () => {
    const html = await page("advanced");
    // a group is built only once opened: open each by address and look for its controls
    expect(await page("models")).toContain('class="models"');
    const settings = src("../src/screens/Settings.svelte");
    for (const id of ["archive-btn", "restore-btn", "archived-group", "archive-preview", "archive-refusal", "open-schema", "advanced-schema"]) expect(settings, id).toContain(`data-testid="${id}"`);
    expect(html).toContain("Rebuild graph");
    const panel = src("../src/components/ReadingPanel.svelte");
    for (const id of ["reading-command", "reading-command-save", "reading-advanced"]) expect(panel).toContain(id);
  });
});

describe("loading rules", () => {
  it("the loads that ran for connections, diagnostics and projects run for the new sections, untracked", () => {
    const s = src("../src/screens/Settings.svelte");
    expect(s).toMatch(/untrack\(\(\) => loadSection\(sec\)\)/);
    expect(s).toMatch(/section === "ai"\) \{\s*void memory\.loadClients\(\);\s*if \(memory\.agentsStatus !== "loading"\) void memory\.loadAgents\(\);/);
    expect(s).toMatch(/section === "advanced"\) void refreshEngine\(\)/);
    expect(s).toMatch(/section === "project"\) void AR\.load\(\)/);
  });
});

describe("plain words", () => {
  it("the AI, Project, Calls and Appearance sections say none of the engine's words", async () => {
    for (const id of ["ai", "project", "calls", "appearance"]) {
      const seen = text(visible(await page(id)));
      expect(seen, id).not.toMatch(/\b(sidecar|embedder|schema)\b/i);
      expect(seen, id).not.toMatch(/\bengine\b/i);
    }
  });
});
