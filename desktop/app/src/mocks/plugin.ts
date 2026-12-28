// Mock of the Rust `cg_plugin_*` commands (src-tauri/src/plugin_check.rs) for `npm run dev`.
//
//   ?plugin=older       the owner's Mac: an old uv engine on PATH, pinned to "default"   (engine + memory)
//   ?plugin=newer       a newer engine than the app
//   ?plugin=unknown     a `canongraph` the app cannot identify
//   ?plugin=missing     `canongraph` is not on the PATH at all
//   ?plugin=memory      the app's engine, but pinned to another memory
//   ?plugin=envpin      pinned through CANONGRAPH_PROFILE — Switch is blocked, with the reason
//   ?plugin=compatible  a separate engine of the same generation
//   ?plugin=ok          the app's engine, following the open memory
// Fix / Switch / Undo change the mock state the way the real commands change the machine.

import type { PluginCheck, PluginDone } from "../lib/pluginCheck";

const HOME = "/Users/demo";
const LINK = `${HOME}/.local/bin/canongraph`;
const LAUNCHER = `${HOME}/Library/Application Support/CanonGraph/bin/canongraph`;
const PLUGIN = `${HOME}/.claude/plugins/cache/canongraph/canongraph/0.1.0`;
const BACKUP = `${LINK}.backup-20260930-172233`;

const scenario = typeof location !== "undefined" ? new URLSearchParams(location.search).get("plugin") : null;

/** Whether the mock Claude Code row is plugin-connected (any `?plugin=` scenario). */
export const pluginScenario = scenario;

const S = {
  engine: (["older", "newer", "unknown", "missing", "compatible"].includes(scenario ?? "") ? scenario : "app") as PluginCheck["engine_state"],
  pinned: ["older", "memory", "envpin"].includes(scenario ?? "") ? "default" : (null as string | null),
  env: scenario === "envpin",
  fixed: false,
  switched: false,
};

export function pluginCheck(active: string): PluginCheck {
  const engine =
    S.engine === "older" ? { real_path: `${HOME}/.local/share/uv/tools/canongraph/bin/canongraph`, version: "2.1.0", compat_level: 0, schema_version: 18, installed_at: 1790509312, package_dir: null }
    : S.engine === "newer" ? { real_path: `${HOME}/src/canongraph/.venv/bin/canongraph`, version: "2.6.0.dev0", compat_level: 2, schema_version: 19, installed_at: 1790780000, package_dir: null }
    : S.engine === "unknown" ? { real_path: "/opt/homebrew/Cellar/canongraph/1.0/bin/canongraph", version: null, compat_level: null, schema_version: null, installed_at: 1780000000, package_dir: null }
    : S.engine === "compatible" ? { real_path: `${HOME}/.local/share/uv/tools/canongraph/bin/canongraph`, version: "2.1.0", compat_level: 1, schema_version: 18, installed_at: 1790700000, package_dir: null }
    : null;
  const bad = S.engine !== "app" && S.engine !== "compatible";
  const profile = S.pinned ?? active;
  const same = profile === active;
  return {
    plugin: true,
    plugin_dir: PLUGIN,
    plugin_version: "0.1.0",
    config_file: `${PLUGIN}/.mcp.json`,
    command: "canongraph",
    args: S.pinned && !S.env ? ["serve", "--profile", S.pinned] : ["serve"],
    path_source: "login_shell",
    resolved: S.engine === "missing" ? null : S.engine === "unknown" ? "/opt/homebrew/bin/canongraph" : LINK,
    engine_state: S.engine,
    engine,
    app_compat_level: 1,
    app_schema_version: 18,
    profile,
    profile_source: S.pinned ? (S.env ? "env" : "arg") : "active",
    active,
    same_memory: same,
    fix: bad ? { link: S.engine === "unknown" ? "/opt/homebrew/bin/canongraph" : LINK, backup: S.engine === "missing" ? null : BACKUP, target: LAUNCHER } : null,
    fix_blocked: null,
    switch: !same && !S.env ? { files: [`${PLUGIN}/.mcp.json`], from: profile, to: active } : null,
    switch_blocked: !same && S.env ? "the plugin sets CANONGRAPH_PROFILE in its own settings — change it there" : null,
    undo_fix: S.fixed ? BACKUP : null,
    undo_switch: S.switched ? [`${PLUGIN}/.mcp.json`] : [],
    checked_at: Math.floor(Date.now() / 1000),
  };
}

let before: PluginCheck["engine_state"] = S.engine;

export function pluginInvoke(command: string, args: Record<string, unknown> | undefined): unknown {
  const active = String(args?.active ?? "default");
  switch (command) {
    case "cg_plugin_check":
      return pluginCheck(active);
    case "cg_plugin_fix_engine": {
      if (S.engine === "app" || S.engine === "compatible") throw new Error("nothing to fix: Claude Code already runs this app's engine");
      before = S.engine;
      S.engine = "app";
      S.fixed = before !== "missing";
      return { changed: [LINK], backups: S.fixed ? [BACKUP] : [], note: "start a new Claude Code session to use it" } satisfies PluginDone;
    }
    case "cg_plugin_undo_engine":
      if (!S.fixed) throw new Error("there is no CanonGraph backup of `canongraph` to restore");
      S.engine = before;
      S.fixed = false;
      return { changed: [LINK], backups: [], note: `restored the previous \`canongraph\` from ${BACKUP}` } satisfies PluginDone;
    case "cg_plugin_switch_memory":
      if (!S.pinned || S.env) throw new Error(`Claude Code already uses “${active}”`);
      S.pinned = null;
      S.switched = true;
      return { changed: [`${PLUGIN}/.mcp.json`], backups: [`${PLUGIN}/.mcp.json.canongraph-bak`], note: `Claude Code now follows the project open in CanonGraph (“${active}”) — start a new Claude Code session to use it` } satisfies PluginDone;
    case "cg_plugin_undo_memory":
      if (!S.switched) throw new Error("there is no CanonGraph backup of the plugin's settings to restore");
      S.pinned = "default";
      S.switched = false;
      return { changed: [`${PLUGIN}/.mcp.json`], backups: [], note: "the plugin's own settings are back" } satisfies PluginDone;
  }
  throw new Error(`mock: unknown command ${command}`);
}
