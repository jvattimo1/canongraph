// u1 — the page side of the content-free usage log (engine: canongraph/usage_log.py).
// One event per screen change, from ONE place; none on a refresh or a parameter change; a failure is
// ignored; only a fixed `kind` is ever sent; the person actions and the two marks are wired where the
// action happens and nowhere that polls.
// Deliberate breaks (applied, failed, reverted): deleting `this.countScreen(screen)` from ui.go failed
// "one event per screen change"; moving `usageEvent("import_started")` above `if (!added) return;`
// failed "named once in the importer"; calling usageEvent inside `pollOnce` failed "no polling".
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { beforeEach, describe, expect, it } from "vitest";
import { setTransport, type Transport } from "../src/lib/transport";
import { SCREENS, ui } from "../src/lib/stores/ui.svelte";
import { SCREEN_EVENTS, USAGE_LOG_NOTICE, usageEvent } from "../src/lib/usageEvent";

const ROOT = join(__dirname, "..");
const src = (p: string) => readFileSync(join(ROOT, "src", p), "utf8");

type Sent = { cmd: string; args: Record<string, unknown> | undefined };
let sent: Sent[] = [];

function install(h?: (s: Sent) => unknown): void {
  const t: Transport = {
    kind: "mock",
    invoke: (async (cmd: string, args?: Record<string, unknown>) => {
      const s = { cmd, args };
      sent.push(s);
      return h ? h(s) : { ok: true };
    }) as Transport["invoke"],
    listen() {},
    onDragDrop() {},
  };
  setTransport(t);
}
const kinds = () => sent.filter((s) => (s.args as { path?: string })?.path === "/api/v1/usage_event").map((s) => (s.args as { body: { kind: string } }).body.kind);

beforeEach(() => {
  sent = [];
  install();
});

describe("screen events", () => {
  it("one event per screen change", () => {
    ui.go("library");
    ui.go("calls");
    ui.go("graph");
    expect(kinds()).toEqual(["screen_library", "screen_calls", "screen_graph"]);
  });

  it("none on a refresh, a repeat, or a change of parameter on the same screen", () => {
    ui.go("settings");
    sent = [];
    ui.go("settings");
    ui.go("settings", "memories");
    ui.go("settings", "memories", true);
    expect(kinds()).toEqual([]);
    ui.go("ask");
    expect(kinds()).toEqual(["screen_ask"]);
  });

  it("every screen has its own kind", () => {
    ui.go("findings");
    sent = [];
    for (const s of SCREENS) {
      ui.go(s === "findings" ? "ask" : "findings");
      sent = [];
      ui.go(s);
      const k = kinds();
      // some screens redirect into a place's tab: what is counted is the screen the page really shows
      expect(k).toHaveLength(1);
      expect(k[0]).toBe(`screen_${ui.route.screen}`);
    }
  });

  it("the page's screen list, the page's kinds and the engine's list are the same", () => {
    expect([...SCREEN_EVENTS].sort()).toEqual([...SCREENS].sort());
    const py = readFileSync(join(ROOT, "..", "..", "canongraph", "usage_log.py"), "utf8");
    const block = py.match(/SCREEN_KINDS = tuple\("screen_" \+ s for s in \(([\s\S]*?)\)\)/)![1];
    expect([...block.matchAll(/"([a-z]+)"/g)].map((m) => m[1]).sort()).toEqual([...SCREENS].sort());
  });

  it("sends the kind and nothing else, straight through the transport (no read-cache bump)", () => {
    usageEvent("screen_ask");
    expect(sent).toEqual([{ cmd: "cg_call", args: { path: "/api/v1/usage_event", body: { kind: "screen_ask" } } }]);
  });

  it("is counted from the one place that changes the route, in both of its doors", () => {
    const s = src("lib/stores/ui.svelte.ts");
    expect(s.match(/usageEvent\(/g)).toHaveLength(1);
    expect(s).toMatch(/this\.route = r;[\s\S]*?this\.countScreen\(screen\)/);
    expect(s).toMatch(/this\.route = next;[\s\S]*?this\.countScreen\(next\.screen\)/);
  });
});

describe("a failure is ignored", () => {
  it("a rejected call, a throwing call and no transport at all show nothing", async () => {
    install(() => Promise.reject(new Error("engine down")));
    expect(() => ui.go("templates")).not.toThrow();
    expect(() => usageEvent("mark_wrong")).not.toThrow();
    setTransport({
      kind: "mock",
      invoke: (() => {
        throw new Error("sync boom");
      }) as Transport["invoke"],
      listen() {},
      onDragDrop() {},
    });
    expect(() => usageEvent("mark_useful")).not.toThrow();
    expect(() => ui.go("projects")).not.toThrow();
    await new Promise((r) => setTimeout(r, 5)); // an unhandled rejection would fail the run here
    expect(ui.route.screen).toBe("projects");
  });
});

describe("the actions are wired where the action happens, and not where the page polls", () => {
  const count = (p: string) => (src(p).match(/usageEvent\("/g) ?? []).length;

  it("named once in the importer, after the empty-queue guard", () => {
    const s = src("lib/stores/importer.svelte.ts");
    expect(count("lib/stores/importer.svelte.ts")).toBe(1);
    expect(s).toMatch(/if \(!added\) return;\n\s+usageEvent\("import_started"\);/);
  });

  it("recording started after the engine accepted it; finished when the shell reports the stop", () => {
    const s = src("lib/stores/recorder.svelte.ts");
    expect(s).toMatch(/await recApi\.start\([\s\S]*?\}\);\n\s+usageEvent\("recording_started"\)/);
    expect(s).toMatch(/private async onStopped\(m: SessionManifest\) \{\n\s+usageEvent\("recording_finished"\)/);
    expect(count("lib/stores/recorder.svelte.ts")).toBe(2);
  });

  it("panel opened and output built come from the person's click, not from a refresh", () => {
    const s = src("lib/stores/panels.svelte.ts");
    expect(s).toMatch(/async open\(name: string\) \{\n\s+this\.selected = name;\n\s+usageEvent\("panel_opened"\)/);
    expect(s).toMatch(/await panelsApi\.exportTo\(name, format\);\n\s+usageEvent\("output_built"\)/);
    expect(count("lib/stores/panels.svelte.ts")).toBe(2);
  });

  it("conflict opened is arriving at a conflict; a click on a source is its own kind", () => {
    expect(src("screens/Conflicts.svelte")).toMatch(/function openSource\([^)]*\) \{\n\s+usageEvent\("source_opened"\)/);
    expect(src("screens/Conflicts.svelte")).not.toContain("conflict_opened");
    expect(src("lib/stores/conflicts.svelte.ts")).toMatch(/showForDocument\(docId: string\) \{\n\s+usageEvent\("conflict_opened"\)/);
    expect(src("screens/Ask.svelte")).toMatch(/usageEvent\("conflict_opened"\); ui\.go\("conflicts"\)/);
  });

  it("no polling, refresh, tick or load function sends one", () => {
    for (const f of ["lib/stores/importer.svelte.ts", "lib/stores/recorder.svelte.ts", "lib/stores/panels.svelte.ts", "lib/stores/ui.svelte.ts"]) {
      const s = src(f);
      for (const fn of ["pollOnce", "tick", "pollLive", "refresh", "load", "reload", "refreshOn"]) {
        const m = s.match(new RegExp(`(?:async )?(?:private )?${fn}(?: =)?\\s*(?:\\([^)]*\\))?\\s*(?::[^{=]+)?(?:=>)?\\s*\\{`));
        if (!m) continue;
        const start = m.index! + m[0].length;
        const body = s.slice(start, start + 1500).split(/\n  (?:async |private |\w+\()/)[0];
        expect(body, `${f} ${fn}`).not.toContain("usageEvent(");
      }
    }
  });
});


describe("the marks", () => {
  const s = src("screens/Ask.svelte");
  const store = src("lib/stores/ask.svelte.ts");

  it("two quiet controls on a result, each sending only its verdict, once per result", () => {
    expect(s).toContain('data-testid="mark-useful"');
    expect(s).toContain('data-testid="mark-wrong"');
    expect(s).toMatch(/usageEvent\(v === "useful" \? "mark_useful" : "mark_wrong"\)/);
    expect(s).toMatch(/if \(ask\.marked\) return;\n\s+ask\.marked = v;/);
    expect(s.match(/usageEvent\(/g)).toHaveLength(2); // the mark, and the "Resolve it" link
  });

  it("the verdict lives in the store: it survives leaving and coming back, and a new answer can be marked again", () => {
    expect(s).not.toMatch(/let marked = \$state/);
    expect(store).toMatch(/marked = \$state</);
    expect(store).toMatch(/const my = \+\+this\.gen;\n\s+this\.status = "loading";\n\s+this\.marked = null;/);
    expect(store).toMatch(/clear\(\) \{\n\s+this\.gen\+\+;\n\s+this\.marked = null;/);
  });

  it("the control the person used keeps focus (never swapped out) and the change is announced", () => {
    const i = s.indexOf('data-testid="marks"');
    const block = s.slice(i - 80, i + 1800);
    expect(block).toContain("aria-pressed");
    expect(block).toContain('aria-live="polite"');
    expect(block).not.toContain("{#if markedNow}");
  });

  it("has no note field", () => {
    const i = s.indexOf('data-testid="marks"');
    expect(s.slice(i, i + 1500)).not.toMatch(/<input|<textarea/);
  });

  it("shows only for a loaded result", () => {
    const i = s.indexOf('data-testid="marks"');
    expect(s.slice(i - 400, i)).toContain("{#if ask.lastQuery}");
    expect(s.slice(i - 900, i)).toContain('ask.status === "loaded"');
  });
});

describe("the plain line and the switch", () => {
  it("says everything that is recorded, what is never held, and offers the switch", () => {
    for (const part of [
      "which screens and tools were used", "how long they took", "whether they failed", "rough size of the reply",
      "a number that stands for the project", "never holds what you asked or which files", "turn it off here",
    ]) expect(USAGE_LOG_NOTICE).toContain(part);
    expect(USAGE_LOG_NOTICE).not.toContain("CG_USAGE_LOG"); // not something a person can set for an app
    const about = src("components/AboutPanel.svelte");
    expect(about).toContain("{USAGE_LOG_NOTICE}");
    expect(about).toContain('data-testid="about-usage-switch"');
    expect(about).toMatch(/usageSwitch\.set\(on\)/);
  });

  it("the switch reads and sets the one route, with only the flag", async () => {
    install((s) => ((s.args as { body?: unknown }).body === undefined ? { enabled: true, environment_off: false } : { enabled: false, environment_off: false }));
    const { usageSwitch } = await import("../src/lib/usageEvent");
    expect(await usageSwitch.get()).toEqual({ enabled: true, environment_off: false });
    expect(await usageSwitch.set(false)).toMatchObject({ enabled: false });
    expect(sent.map((x) => x.args)).toEqual([{ path: "/api/v1/usage_log" }, { path: "/api/v1/usage_log", body: { enabled: false } }]);
  });
});
