import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { engineLabel, fixSteps, pluginView, switchSteps, tilde, type PluginCheck } from "../src/lib/pluginCheck";

// The owner's Mac on the day of the bug: an old uv engine on PATH, the plugin pinned to "default",
// "Harborview" open in the app. Every other state is this with a few facts changed.
const OWNER: PluginCheck = {
  plugin: true,
  plugin_dir: "/Users/owner/.claude/plugins/cache/canongraph/canongraph/0.1.0",
  plugin_version: "0.1.0",
  config_file: "/Users/owner/.claude/plugins/cache/canongraph/canongraph/0.1.0/.mcp.json",
  command: "canongraph",
  args: ["serve", "--profile", "default"],
  path_source: "login_shell",
  resolved: "/Users/owner/.local/bin/canongraph",
  engine_state: "older",
  engine: {
    real_path: "/Users/owner/.local/share/uv/tools/canongraph/bin/canongraph",
    version: "2.1.0",
    compat_level: 0,
    schema_version: 18,
    installed_at: Date.UTC(2026, 8, 27, 12) / 1000,
    package_dir: null,
  },
  app_compat_level: 1,
  app_schema_version: 18,
  profile: "default",
  profile_source: "arg",
  active: "Harborview",
  same_memory: false,
  fix: {
    link: "/Users/owner/.local/bin/canongraph",
    backup: "/Users/owner/.local/bin/canongraph.backup-20260930-172233",
    target: "/Users/owner/Library/Application Support/CanonGraph/bin/canongraph",
  },
  fix_blocked: null,
  switch: { files: ["/Users/owner/.claude/plugins/cache/canongraph/canongraph/0.1.0/.mcp.json"], from: "default", to: "Harborview" },
  switch_blocked: null,
  undo_fix: null,
  undo_switch: [],
  checked_at: 0,
};

const APP_ENGINE: Partial<PluginCheck> = { engine_state: "app", engine: null, fix: null };
const FOLLOWS: Partial<PluginCheck> = { profile: "Harborview", profile_source: "active", same_memory: true, switch: null, args: ["serve"] };
const at = (p: Partial<PluginCheck>): PluginCheck => ({ ...OWNER, ...p });

describe("the Claude Code card through the plugin", () => {
  it("no longer says a bare 'Connected' before it knows", () => {
    const v = pluginView(null, "Harborview");
    expect(v.status).toBe("Connected through the plugin");
    expect(v.lines[0].text).toMatch(/Checking which engine and project/);
    expect(pluginView(at({ plugin: false, engine_state: "none" }), "Harborview").lines[0].text).toMatch(/could not read/);
  });

  it("connected, same engine, this project → green, and names the project", () => {
    const v = pluginView(at({ ...APP_ENGINE, ...FOLLOWS }), "Harborview");
    expect(v.ok).toBe(true);
    expect(v.warn).toBe(false);
    expect(v.status).toBe("Connected through the plugin · uses Harborview");
    expect(v.lines).toEqual([{ tone: "ok", text: "It uses Harborview — and follows whichever project is open here." }]);
  });

  it("the owner's Mac: an older engine AND another project — both said, both fixable", () => {
    // DELIBERATE-BREAK (applied, failed, restored): treating `via_plugin` as "ok" (the old card)
    // made this green with no lines.
    const v = pluginView(OWNER, "Harborview");
    expect(v.ok).toBe(false);
    expect(v.warn).toBe(true);
    expect(v.status).toBe("Connected — older engine");
    expect(v.lines[0]).toMatchObject({ tone: "warn", action: "fix", label: "Use this app's engine" });
    expect(v.lines[0].text).toBe(
      "Claude Code runs an older CanonGraph engine (~/.local/bin/canongraph, version 2.1.0, installed Sep 27, 2026) — it can misread this project.",
    );
    expect(v.lines[1]).toMatchObject({ tone: "warn", action: "switch", label: "Switch it to Harborview" });
    expect(v.lines[1].text).toBe("Claude Code uses “default”, not “Harborview”.");
  });

  it("an older engine on this project → a warning with Fix, project line ok", () => {
    const v = pluginView(at(FOLLOWS), "Harborview");
    expect(v.status).toBe("Connected — older engine");
    expect(v.lines.map((l) => l.tone)).toEqual(["warn", "ok"]);
  });

  it("the app's engine on another project → 'Connected to …' with Switch", () => {
    const v = pluginView(at(APP_ENGINE), "Harborview");
    expect(v.status).toBe("Connected to “default”");
    expect(v.lines).toHaveLength(1);
    expect(v.lines[0].action).toBe("switch");
  });

  it("newer, unknown and missing engines each get their own words", () => {
    const newer = pluginView(at({ ...FOLLOWS, engine_state: "newer" }), "Harborview");
    expect(newer.status).toBe("Connected — newer engine");
    expect(newer.lines[0].text).toMatch(/newer CanonGraph engine than this app/);
    const unknown = pluginView(at({ ...FOLLOWS, engine_state: "unknown", engine: { ...OWNER.engine!, version: null, installed_at: null } }), "Harborview");
    expect(unknown.status).toBe("Connected — unknown engine");
    expect(unknown.lines[0].text).toBe("Claude Code runs a `canongraph` this app cannot identify (~/.local/bin/canongraph) — it may not be this app's engine, and it can misread this project.");
    const missing = pluginView(at({ ...FOLLOWS, engine_state: "missing", engine: null, resolved: null }), "Harborview");
    expect(missing.status).toBe("The plugin cannot start");
    expect(missing.lines[0]).toMatchObject({ action: "fix", text: "Claude Code cannot start CanonGraph: `canongraph` is not on your PATH." });
  });

  it("a compatible separate engine is information, not a warning", () => {
    const v = pluginView(at({ ...FOLLOWS, engine_state: "compatible", fix: null }), "Harborview");
    expect(v.ok).toBe(true);
    expect(v.lines[0]).toMatchObject({ tone: "info" });
    expect(v.lines[0].action).toBeUndefined();
  });

  it("a blocked repair says why instead of offering a button", () => {
    const v = pluginView(
      at({ fix: null, fix_blocked: "the app's launcher is not installed yet", switch: null, switch_blocked: "the plugin sets CANONGRAPH_PROFILE in its own settings — change it there", profile_source: "env" }),
      "Harborview",
    );
    expect(v.lines[0].action).toBeUndefined();
    expect(v.lines[0].blocked).toMatch(/launcher is not installed/);
    expect(v.lines[1].action).toBeUndefined();
    expect(v.lines[1].blocked).toMatch(/CANONGRAPH_PROFILE/);
  });

  it("offers Undo only when there is a backup of ours", () => {
    expect(pluginView(at({ ...APP_ENGINE, ...FOLLOWS }), "Harborview").undoFix).toBe(false);
    const v = pluginView(at({ ...APP_ENGINE, ...FOLLOWS, undo_fix: OWNER.fix!.backup, undo_switch: [OWNER.config_file!] }), "Harborview");
    expect(v.undoFix).toBe(true);
    expect(v.undoSwitch).toBe(true);
  });
});

describe("the confirm steps name every path", () => {
  it("Fix: the rename (kept) and the link", () => {
    expect(fixSteps(OWNER)).toEqual([
      "Rename ~/.local/bin/canongraph to ~/.local/bin/canongraph.backup-20260930-172233 (kept, never deleted)",
      "Link ~/.local/bin/canongraph to this app's engine (~/Library/Application Support/CanonGraph/bin/canongraph)",
    ]);
    expect(fixSteps(at({ fix: { ...OWNER.fix!, backup: null } }))).toHaveLength(1);
    expect(fixSteps(at({ fix: null }))).toEqual([]);
  });
  it("Switch: the file, its backup, and what follows", () => {
    const s = switchSteps(OWNER);
    expect(s[0]).toBe("Remove “--profile default” from ~/.claude/plugins/cache/canongraph/canongraph/0.1.0/.mcp.json (a copy is kept as ~/.claude/plugins/cache/canongraph/canongraph/0.1.0/.mcp.json.canongraph-bak)");
    expect(s[1]).toMatch(/follows it when you switch/);
  });
  it("paths are shortened only under /Users/<name>", () => {
    expect(tilde("/Users/someone")).toBe("~");
    expect(tilde("/opt/homebrew/bin/canongraph")).toBe("/opt/homebrew/bin/canongraph");
    expect(engineLabel(at({ engine: null }))).toBe("~/.local/bin/canongraph");
  });
});

describe("the shell really has the commands the card calls", () => {
  it("every cg_plugin_* the page invokes is registered in main.rs", () => {
    const ts = readFileSync(new URL("../src/lib/pluginCheck.ts", import.meta.url), "utf8");
    const rs = readFileSync(new URL("../../src-tauri/src/main.rs", import.meta.url), "utf8");
    const used = [...ts.matchAll(/"(cg_plugin_[a-z_]+)"/g)].map((m) => m[1]);
    expect(used.length).toBe(5);
    for (const c of used) expect(rs).toContain(`plugin_check::${c}`);
  });
});
