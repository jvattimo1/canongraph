// cg144 — "Send to" for a panel: when the menu is enabled and why not, the saved line, the store
// against the mock engine (refusals, Open / Show in Finder go through outputs/open) and the
// menu's keyboard and UI contract.
import { beforeEach, describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { EXPORT_FORMATS, savedLine, sendToState, type PanelRun } from "../src/lib/panels";
import { setTransport, type Transport } from "../src/lib/transport";

const src = (p: string) => readFileSync(join(__dirname, "..", "src", p), "utf8");
const run = (o: Partial<PanelRun> = {}): PanelRun => ({
  name: "x", title: "X", display: { type: "table", options: { columns: [] } }, rows: [{ cells: { a: 1 }, cite: null }],
  citations: [], state: "fresh", ran_at: null, truncated: false, uncited_rows: 0, problems: [], ...o,
});

describe("sendToState", () => {
  it("is enabled for a fresh panel with rows", () => {
    expect(sendToState(run(), false)).toEqual({ enabled: true, reason: "", refresh: false });
  });
  it("is disabled, with a plain reason, while loading or with nothing open", () => {
    expect(sendToState(null, true).enabled).toBe(false);
    expect(sendToState(null, true).reason).toMatch(/loading/);
    expect(sendToState(run(), true).enabled).toBe(false);
    expect(sendToState(run(), false, true).reason).toMatch(/written/);
  });
  it("is disabled when the panel has a problem or is withheld, with no refresh offer", () => {
    const p = sendToState(run({ problems: ["the recipe failed"], rows: [] }), false);
    expect(p).toMatchObject({ enabled: false, refresh: false });
    expect(p.reason).toMatch(/cannot be drawn/);
    expect(sendToState(run({ state: "withheld", rows: [] }), false).reason).toMatch(/withheld/);
  });
  it("offers Refresh when the panel is out of date", () => {
    for (const state of ["stale", "maybe", "edited"] as const) {
      const s = sendToState(run({ state }), false);
      expect(s).toMatchObject({ enabled: false, refresh: true });
      expect(s.reason).toMatch(/out of date.*Refresh/);
    }
  });
  it("is disabled for an empty panel", () => {
    expect(sendToState(run({ rows: [] }), false).reason).toMatch(/no rows/);
  });
  it("says what it saved", () => {
    expect(savedLine({ file: "a.xlsx", rows: 3, truncated: false })).toBe("Saved a.xlsx — 3 rows.");
    expect(savedLine({ file: "a.csv", rows: 1, truncated: false })).toBe("Saved a.csv — 1 row.");
    expect(savedLine({ file: "a.csv", rows: 500, truncated: true })).toMatch(/first rows/);
    expect(EXPORT_FORMATS.map((f) => f.id)).toEqual(["xlsx", "csv"]);
  });
});

describe("the store, against the mock engine", () => {
  let P: typeof import("../src/lib/stores/panels.svelte").panelsStore;
  const seen: { path: string; body: unknown }[] = [];
  beforeEach(async () => {
    (globalThis as unknown as { window?: unknown }).window ??= globalThis;
    (globalThis as unknown as { location?: unknown }).location ??= { search: "", hash: "" };
    const { mockTransport } = await import("../src/mocks/transport");
    const t = mockTransport();
    seen.length = 0;
    const wrap: Transport = {
      ...t,
      async invoke<T>(cmd: string, args?: Record<string, unknown>) {
        if (cmd === "cg_call") seen.push({ path: String(args?.path), body: args?.body });
        return t.invoke<T>(cmd, args);
      },
    };
    setTransport(wrap);
    const mod = await import("../src/lib/stores/panels.svelte");
    P = new mod.PanelsStore();
    await P.load();
  });

  it("sends the open panel and then opens or reveals the saved file through outputs/open", async () => {
    await P.open("renewals");
    expect(await P.sendTo("renewals", "xlsx")).toBe(true);
    expect(P.sent?.file).toMatch(/\.xlsx$/);
    expect(seen.some((c) => c.path === "/api/v1/panels/renewals/export" && JSON.stringify(c.body) === '{"format":"xlsx"}')).toBe(true);
    await P.openSent(true);
    await P.openSent(false);
    const opens = seen.filter((c) => c.path === "/api/v1/outputs/open").map((c) => c.body);
    expect(opens).toEqual([{ file: P.sent!.file, reveal: true }, { file: P.sent!.file, reveal: false }]);
    expect(P.sendError).toBeNull();
  });

  it("shows the engine's refusal for a panel with a problem", async () => {
    const bad = P.panels.find((p) => p.name !== "renewals");
    await P.open("renewals");
    expect(bad).toBeTruthy();
    const { fx } = await import("../src/mocks/panels");
    const def = fx.panels.find((p) => p.name === "renewals")!;
    def.problems = ["the recipe failed [error]: boom"];
    try {
      expect(await P.sendTo("renewals", "csv")).toBe(false);
      expect(P.sent).toBeNull();
      expect(P.sendError).toMatch(/Nothing was exported/);
    } finally {
      def.problems = undefined;
    }
  });

  it("forgets the last saved file when another panel is opened", async () => {
    await P.open("renewals");
    await P.sendTo("renewals", "csv");
    expect(P.sent).not.toBeNull();
    await P.open(P.panels.find((p) => p.name !== "renewals")!.name);
    expect(P.sent).toBeNull();
  });
});

describe("the menu, as written", () => {
  const menu = src("components/panels/PanelSendTo.svelte");
  it("is a keyboard-reachable menu button with Escape, arrows and an accessible name", () => {
    expect(menu).toMatch(/aria-haspopup="menu"/);
    expect(menu).toMatch(/aria-expanded=\{open\}/);
    expect(menu).toMatch(/role="menu"/);
    expect(menu).toMatch(/role="menuitem"/);
    for (const k of ["Escape", "ArrowDown", "ArrowUp", "Home", "End"]) expect(menu).toContain(`"${k}"`);
    expect(menu).toMatch(/aria-label="Send \{title\} to a file"/);
  });
  it("disables each format with the reason shown, and offers Refresh only through sendToState", () => {
    expect(menu).toMatch(/disabled=\{!st\.enabled\}/);
    expect(menu).toMatch(/\{#if st\.refresh\}/);
  });
  it("opens files only through the outputs route and writes no HTML", () => {
    expect(menu).not.toMatch(/innerHTML|\{@html/);
    expect(menu).toContain("openSent(false)");
    expect(menu).toContain("Show in Finder");
    expect(src("lib/stores/panels.svelte.ts")).toContain("templatesApi.open");
    expect(src("screens/Panels.svelte")).toContain("<PanelSendTo");
  });
});
