// What Claude Code's CanonGraph plugin really runs — the Connections card's words for it.
//
// The facts come from the Rust shell (src-tauri/src/plugin_check.rs, `cg_plugin_check`): the
// plugin's MCP command, where it resolves on the user's LOGIN PATH, whether that is this app's
// engine, and which memory it serves. This module only turns those facts into the card's status
// line, its warnings and its buttons — a pure function, so every state is tested
// (tests/plugin-check.test.ts) and visible in `npm run dev` (`?plugin=older|newer|unknown|missing|
// memory|both|compatible|ok|envpin`).

import { transport } from "./transport";

export type EngineState = "app" | "compatible" | "older" | "newer" | "unknown" | "missing" | "none";

export interface PluginEngine {
  real_path: string;
  version: string | null;
  compat_level: number | null;
  schema_version: number | null;
  installed_at: number | null;
  package_dir: string | null;
}

export interface PluginCheck {
  plugin: boolean;
  plugin_dir: string | null;
  plugin_version: string | null;
  config_file: string | null;
  command: string | null;
  args: string[];
  path_source: "login_shell" | "fallback" | string;
  resolved: string | null;
  engine_state: EngineState;
  engine: PluginEngine | null;
  app_compat_level: number;
  app_schema_version: number;
  profile: string | null;
  profile_source: "arg" | "env" | "active" | "default" | null;
  active: string;
  same_memory: boolean;
  fix: { link: string; backup: string | null; target: string } | null;
  fix_blocked: string | null;
  switch: { files: string[]; from: string; to: string } | null;
  switch_blocked: string | null;
  undo_fix: string | null;
  undo_switch: string[];
  checked_at: number;
}

export interface PluginDone {
  changed: string[];
  backups: string[];
  note: string;
}

export const pluginApi = {
  check: (active: string, force = false) => transport().invoke<PluginCheck>("cg_plugin_check", { active, force }),
  fixEngine: (active: string) => transport().invoke<PluginDone>("cg_plugin_fix_engine", { active }),
  undoEngine: (active: string) => transport().invoke<PluginDone>("cg_plugin_undo_engine", { active }),
  switchMemory: (active: string) => transport().invoke<PluginDone>("cg_plugin_switch_memory", { active }),
  undoMemory: () => transport().invoke<PluginDone>("cg_plugin_undo_memory"),
};

/** `/Users/x/.local/bin/canongraph` → `~/.local/bin/canongraph`. */
export function tilde(p: string): string {
  const m = /^\/Users\/[^/]+(\/.*)?$/.exec(p);
  return m ? "~" + (m[1] ?? "") : p;
}

/** A reason from the shell ("the app's launcher is …") as a sentence. */
function sentence(s: string | null): string | null {
  if (!s) return s;
  const t = s.charAt(0).toUpperCase() + s.slice(1);
  return /[.!?]$/.test(t) ? t : t + ".";
}

function day(secs: number): string {
  return new Date(secs * 1000).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
}

/** "~/.local/bin/canongraph, 2.1.0 installed Sep 27, 2026" — the "which engine" part of the warning. */
export function engineLabel(c: PluginCheck): string {
  const where = tilde(c.resolved ?? c.engine?.real_path ?? "canongraph");
  const e = c.engine;
  const bits = [e?.version ? `version ${e.version}` : null, e?.installed_at ? `installed ${day(e.installed_at)}` : null].filter(Boolean);
  return bits.length ? `${where}, ${bits.join(", ")}` : where;
}

export interface PluginLine {
  tone: "ok" | "warn" | "info";
  text: string;
  /** a button beside the line, when there is something the app can do about it */
  action?: "fix" | "switch";
  label?: string;
  /** why the button is missing — shown instead of it */
  blocked?: string | null;
}

export interface PluginView {
  /** the header status next to "Claude Code" */
  status: string;
  /** green card (everything checks out) */
  ok: boolean;
  warn: boolean;
  lines: PluginLine[];
  undoFix: boolean;
  undoSwitch: boolean;
}

/** The card for a plugin-connected Claude Code. `check` null = not checked yet (or the shell could
 * not answer) — then it says only what the engine's status already knows. */
export function pluginView(check: PluginCheck | null, active: string): PluginView {
  if (!check || !check.plugin || check.engine_state === "none") {
    return {
      status: "Connected through the plugin",
      ok: true,
      warn: false,
      lines: [{ tone: "info", text: check ? "The plugin is registered, but this app could not read which command it runs." : "Checking which engine and project it uses…" }],
      undoFix: false,
      undoSwitch: false,
    };
  }
  const lines: PluginLine[] = [];
  const s = check.engine_state;
  const engineBad = s === "older" || s === "newer" || s === "unknown" || s === "missing";
  if (s === "older") {
    lines.push({ tone: "warn", text: `Claude Code runs an older CanonGraph engine (${engineLabel(check)}) — it can misread this project.` });
  } else if (s === "newer") {
    lines.push({ tone: "warn", text: `Claude Code runs a newer CanonGraph engine than this app (${engineLabel(check)}) — it can change this project in ways this app cannot read.` });
  } else if (s === "unknown") {
    lines.push({ tone: "warn", text: `Claude Code runs a \`canongraph\` this app cannot identify (${engineLabel(check)}) — it may not be this app's engine, and it can misread this project.` });
  } else if (s === "missing") {
    lines.push({ tone: "warn", text: `Claude Code cannot start CanonGraph: \`${check.command ?? "canongraph"}\` is not on your PATH.` });
  } else if (s === "compatible") {
    lines.push({ tone: "info", text: `It runs a separate engine (${engineLabel(check)}) of the same generation as this app's.` });
  }
  if (engineBad) {
    const last = lines[lines.length - 1];
    if (check.fix) {
      last.action = "fix";
      last.label = "Use this app's engine";
    } else last.blocked = sentence(check.fix_blocked);
  }

  const prof = check.profile ?? "default";
  const memoryBad = !check.same_memory;
  if (memoryBad) {
    lines.push({
      tone: "warn",
      text: `Claude Code uses “${prof}”, not “${active}”.`,
      ...(check.switch ? { action: "switch" as const, label: `Switch it to ${active}` } : { blocked: sentence(check.switch_blocked) }),
    });
  } else {
    const follows = check.profile_source === "active" || check.profile_source === "default";
    lines.push({ tone: "ok", text: `It uses ${active}${follows ? " — and follows whichever project is open here" : ""}.` });
  }

  const status = engineBad
    ? s === "missing" ? "The plugin cannot start" : s === "newer" ? "Connected — newer engine" : s === "unknown" ? "Connected — unknown engine" : "Connected — older engine"
    : memoryBad ? `Connected to “${prof}”` : `Connected through the plugin · uses ${active}`;
  return {
    status,
    ok: !engineBad && !memoryBad,
    warn: engineBad || memoryBad,
    lines,
    undoFix: !!check.undo_fix,
    undoSwitch: check.undo_switch.length > 0,
  };
}

/** What Fix will do, for the confirm step — every path, nothing hidden. */
export function fixSteps(c: PluginCheck): string[] {
  if (!c.fix) return [];
  const steps: string[] = [];
  if (c.fix.backup) steps.push(`Rename ${tilde(c.fix.link)} to ${tilde(c.fix.backup)} (kept, never deleted)`);
  steps.push(`Link ${tilde(c.fix.link)} to this app's engine (${tilde(c.fix.target)})`);
  return steps;
}

/** What Switch will do, for the confirm step. */
export function switchSteps(c: PluginCheck): string[] {
  if (!c.switch) return [];
  return [
    ...c.switch.files.map((f) => `Remove “--profile ${c.switch!.from}” from ${tilde(f)} (a copy is kept as ${tilde(f)}.canongraph-bak)`),
    `Claude Code then uses the project open here (${c.switch.to}) — and follows it when you switch`,
  ];
}
