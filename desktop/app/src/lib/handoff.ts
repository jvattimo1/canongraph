// "Build the graph from this document" — the agent handoff, ported from desktop/ui/library.js.
//
// The engine can index text by itself; turning text into entities is a judgement routed through an
// AGENT that writes over MCP; what it adds is recorded in Activity and can be undone. `GET /v1/agents` reports two
// INDEPENDENT booleans per agent — `wired` and `launchable` — and they are never collapsed: a launch
// button appears only when BOTH hold, and every other combination names its specific fix.

import type { AgentRow, ClientId, ConnectRow, DesktopOpenResult, LaunchRefusal } from "./types";
import { errorMessage } from "./errors";

export const AGENT_LABELS: Record<string, string> = {
  "claude-code": "Claude Code",
  "claude-desktop": "Claude Desktop",
  cursor: "Cursor",
  codex: "Codex",
  "codex-desktop": "Codex Desktop",
};

// ---- desktop apps (Claude Desktop, Codex Desktop) ------------------------------------------------
// Opened with a link, not a terminal. `openable` (the app is on disk) is a different fact from
// `launchable` (a terminal CLI), and from "connected" (the MCP entry is current).

/** agent id -> the connect-card client whose config it reads. Codex Desktop and the Codex CLI
 * share one config file, so they share one connection. */
const DESKTOP_CLIENT: Record<string, ClientId> = { "claude-desktop": "claude_desktop", "codex-desktop": "codex" };

export function isDesktopAgent(id: string | null | undefined): boolean {
  return typeof id === "string" && Object.prototype.hasOwnProperty.call(DESKTOP_CLIENT, id);
}

export type DesktopKind = "ready" | "needs_repair" | "not_connected" | "not_installed" | "checking";

export interface DesktopAgentState {
  kind: DesktopKind;
  text: string;
  chip: string | null;
}

/** What the picker says about a desktop app. `rows` is null until the connection state has been
 * read; no button is offered until it is known to be installed AND current. */
export function desktopAgentState(a: AgentRow, rows: ConnectRow[] | null): DesktopAgentState {
  const name = a.name || AGENT_LABELS[a.id] || a.id;
  if (a.openable !== true) {
    return { kind: "not_installed", text: `${name} is not installed on this Mac.`, chip: "not installed" };
  }
  if (!rows) return { kind: "checking", text: `Checking whether ${name} is connected…`, chip: "checking" };
  const row = rows.find((r) => r.client === DESKTOP_CLIENT[a.id]);
  const state = row ? (row.state ?? (row.wired ? "connected" : "not_connected")) : "unknown";
  if (state === "connected") {
    return { kind: "ready", text: `Installed and connected. Opens ${name} on a new chat and copies the request.`, chip: null };
  }
  if (state === "stale") {
    return { kind: "needs_repair", text: `${name}'s connection to CanonGraph is out of date — repair it in Settings so it can see this project.`, chip: "needs repair" };
  }
  if (state === "not_connected") {
    return { kind: "not_connected", text: `${name} is installed but not connected yet — connect it in Settings.`, chip: "not connected" };
  }
  return { kind: "needs_repair", text: `CanonGraph could not read ${name}'s connection — check it in Settings.`, chip: "check connection" };
}

/** The sentence after an open. Honest about the one thing nobody has verified: whether the app
 * sends the request or only fills the box. */
export function desktopOpenNotice(name: string, r: DesktopOpenResult): string {
  if (!r.prompt_in_link) {
    return r.copied
      ? "The request is copied — paste it into the new chat."
      : `Opened ${name}, but the request was too long for a link and could not be copied — copy it from the prompt below.`;
  }
  return r.copied
    ? `Opened ${name}. The request is also copied — if the chat is empty, paste it.`
    : `Opened ${name} with the request. It could not be copied as well — if the chat is empty, copy it from the prompt below.`;
}

export function configCommand(agentId: string | null | undefined): string {
  return `canongraph config --client ${agentId || "claude-code"} --write`;
}

export function agentDisplayName(id: string | null | undefined, roster: AgentRow[] = []): string | null {
  if (typeof id !== "string" || !id) return null;
  const known = roster.find((a) => a && a.id === id);
  return known?.name || AGENT_LABELS[id] || id;
}

/** The folder the agent starts in, recovered from its config path (the webview cannot ask the OS
 * for home: the capability grants `listen` and nothing else). null = not launchable. */
export function agentWorkingDirectory(agent: AgentRow | null | undefined): string | null {
  const cfg = typeof agent?.config_path === "string" ? agent.config_path : "";
  if (!cfg.startsWith("/")) return null;
  const parts = cfg.split("/");
  parts.pop();
  while (parts.length > 1 && parts[parts.length - 1].indexOf(".") === 0) parts.pop();
  if (parts.length < 2) return null;
  for (let i = 1; i < parts.length; i++) {
    const seg = parts[i];
    if (!seg || seg === "." || seg === "..") return null;
  }
  return parts.join("/");
}

export function agentBlockedReason(a: AgentRow | null | undefined): string | null {
  const x = a ?? ({} as AgentRow);
  const name = x.name || x.id || "This agent";
  const launchable = x.launchable === true;
  const wired = x.wired === true;
  if (!launchable && !wired) {
    return `${name} is not set up on this Mac. Install it, then connect it above.`;
  }
  if (!launchable) {
    return `${name} is connected, but has no command line that accepts a prompt — open it yourself and paste the prompt.`;
  }
  if (!wired) {
    return `${name} is installed but not connected yet — Connect it above.`;
  }
  if (!x.cli_path) return `${name} reports it can be started, but the engine did not say where it is.`;
  if (!agentWorkingDirectory(x)) return `${name} is ready, but CanonGraph could not work out a folder to start it in.`;
  return null;
}

export function agentChipLabel(a: AgentRow | null | undefined): string {
  if (a?.launchable !== true && a?.wired !== true) return "not installed";
  if (a?.launchable !== true) return "no command line";
  if (a?.wired !== true) return "not connected";
  return "cannot start";
}

/** `cg_launch_agent` rejects with a STRUCTURED `{reason, message}`, not cg_call's string envelope. */
export function launchRefusal(e: unknown): { reason: string | null; message: string } {
  if (e && typeof e === "object" && typeof (e as LaunchRefusal).reason === "string") {
    const r = e as LaunchRefusal;
    return { reason: r.reason, message: typeof r.message === "string" && r.message ? r.message : r.reason };
  }
  return { reason: null, message: errorMessage(e) };
}

export function launchFailureText(r: { reason: string | null; message: string }, agentName?: string | null): string {
  const who = agentName || "that agent";
  switch (r.reason) {
    case "unsupported_platform":
      return `CanonGraph can only open an agent in a terminal on macOS. Copy the prompt below into ${who} yourself.`;
    case "program_not_found":
    case "program_not_a_file":
    case "program_not_executable":
    case "program_is_not_the_agent":
      return `CanonGraph could not start ${who} from where it was found — ${r.message} Reinstalling usually fixes that; meanwhile, copy the prompt below.`;
    case "unknown_agent":
      return `CanonGraph does not know how to start ${who}. Copy the prompt below instead.`;
    case "app_unavailable":
      return `${r.message} Copy the prompt below into ${who} yourself.`;
    case "prompt_starts_with_slash":
    case "unusable_prompt":
    case "prompt_too_large":
    case "empty_prompt":
      return `${r.message} Copy the prompt below into ${who} yourself.`;
    case "terminal_unavailable":
      return `${r.message} CanonGraph opens Terminal to hand the prompt over.`;
    default:
      return r.message || `CanonGraph could not start ${who}.`;
  }
}

/** `design` is the right first move when a memory holds documents but no entities. An UNKNOWN
 * count is not zero — a memory we could not read is not an empty one. */
export function defaultHandoffMode(entities: number | null | undefined): "design" | "extract" {
  return entities === 0 ? "design" : "extract";
}

export type HandoffMode = "extract" | "design" | "design_corpus";

export const HANDOFF_MODES: { id: HandoffMode; label: string; note: string }[] = [
  {
    id: "extract",
    label: "Extract facts",
    note: "Propose items and relationships that fit the shape this project already has.",
  },
  {
    id: "design",
    label: "Design the shape",
    note: "Read the material and propose what this project should TRACK — the right first move when a project is new.",
  },
];
