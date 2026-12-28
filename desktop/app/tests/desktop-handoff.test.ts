// Claude Desktop / Codex Desktop hand-off: the picker's states and the store's open path, driven
// through a fake transport. Neither app is ever opened.
import { beforeEach, describe, expect, it } from "vitest";
import { setTransport, type Transport } from "../src/lib/transport";
import { desktopAgentState, desktopOpenNotice, isDesktopAgent, launchFailureText, launchRefusal } from "../src/lib/handoff";
import { library } from "../src/lib/stores/library.svelte";
import type { AgentRow, ConnectRow } from "../src/lib/types";

const calls: { cmd: string; args?: Record<string, unknown> }[] = [];
function fake(h: (cmd: string, args?: Record<string, unknown>) => unknown): Transport {
  return {
    kind: "mock",
    async invoke<T>(cmd: string, args?: Record<string, unknown>) {
      calls.push({ cmd, args });
      return (await h(cmd, args)) as T;
    },
    listen() {},
    onDragDrop() {},
  };
}

const claude: AgentRow = { id: "claude-desktop", name: "Claude Desktop", wired: true, launchable: false, openable: true, cli_path: null, config_path: "/Users/j/x.json" };
const codex: AgentRow = { id: "codex-desktop", name: "Codex Desktop", wired: true, launchable: false, openable: true, cli_path: null, config_path: "/Users/j/.codex/config.toml" };
const row = (client: ConnectRow["client"], state?: ConnectRow["state"], wired = true): ConnectRow => ({ client, wired, command: null, profile: null, config_path: "/x", command_ok: true, state });

beforeEach(() => {
  calls.length = 0;
  library.handoff = null;
  library.connectRows = null;
});

describe("desktop picker states", () => {
  it("only desktop ids are desktop agents", () => {
    expect(isDesktopAgent("claude-desktop")).toBe(true);
    expect(isDesktopAgent("codex-desktop")).toBe(true);
    expect(isDesktopAgent("codex")).toBe(false);
    expect(isDesktopAgent("toString")).toBe(false);
  });

  it("openable and connected offers the button", () => {
    expect(desktopAgentState(claude, [row("claude_desktop", "connected")]).kind).toBe("ready");
    expect(desktopAgentState(codex, [row("codex", "connected")]).kind).toBe("ready");
  });

  it("needs repair or not connected: no button, a link to the connect card", () => {
    const s = desktopAgentState(claude, [row("claude_desktop", "stale")]);
    expect(s.kind).toBe("needs_repair");
    expect(s.text).toMatch(/out of date/);
    expect(desktopAgentState(codex, [row("codex", "not_connected", false)]).kind).toBe("not_connected");
    expect(desktopAgentState(claude, [row("cursor", "connected")]).kind).toBe("needs_repair"); // no row = unknown, never "ready"
  });

  it("not installed beats everything, and an older engine without the field is not openable", () => {
    expect(desktopAgentState({ ...claude, openable: false }, [row("claude_desktop", "connected")]).kind).toBe("not_installed");
    const old: AgentRow = { id: "claude-desktop", name: "Claude Desktop", wired: true, launchable: false };
    expect(desktopAgentState(old, [row("claude_desktop", "connected")]).kind).toBe("not_installed");
  });

  it("no button while the connection is still being read", () => {
    expect(desktopAgentState(claude, null).kind).toBe("checking");
  });
});

describe("what the person is told after an open", () => {
  const ok = { agent: "claude-desktop", opened: true, copied: true, prompt_in_link: true };
  it("opened and copied", () => {
    expect(desktopOpenNotice("Claude Desktop", ok)).toBe("Opened Claude Desktop. The request is also copied — if the chat is empty, paste it.");
  });
  it("too long for a link: copied, paste it", () => {
    expect(desktopOpenNotice("Claude Desktop", { ...ok, prompt_in_link: false })).toBe("The request is copied — paste it into the new chat.");
  });
  it("never claims a copy that did not happen", () => {
    expect(desktopOpenNotice("Codex Desktop", { ...ok, copied: false })).not.toMatch(/is also copied/);
    expect(desktopOpenNotice("Codex Desktop", { ...ok, copied: false, prompt_in_link: false })).toMatch(/could not be copied/);
  });
  it("refusals read as a sentence", () => {
    const t = launchFailureText(launchRefusal({ reason: "app_unavailable", message: "Could not open the app." }), "Claude Desktop");
    expect(t).toMatch(/Copy the prompt below/);
  });
});

describe("the store's open path", () => {
  function setup(result: unknown, rows = [row("claude_desktop", "connected")]) {
    setTransport(fake((cmd) => {
      if (cmd === "cg_call") return {};
      if (cmd === "cg_open_desktop_agent") {
        if (result instanceof Error) throw result;
        return result;
      }
    }));
    library.handoff = { docId: "d1", mode: "extract", autoMode: "extract", purpose: "", status: "ready", error: null, launched: null, notice: null, recordError: null, prompt: null, promptFor: null, promptStatus: "idle" };
    library.connectRows = rows;
  }

  it("passes the agent id and the engine's prompt only — never a URL", async () => {
    setTransport(fake((cmd, args) => {
      if (cmd === "cg_call" && String(args?.path).startsWith("/api/v1/extraction_prompt")) return { prompt: "Read the doc." };
      if (cmd === "cg_open_desktop_agent") return { agent: "claude-desktop", opened: true, copied: true, prompt_in_link: true };
    }));
    library.handoff = { docId: "d1", mode: "extract", autoMode: "extract", purpose: "", status: "ready", error: null, launched: null, notice: null, recordError: null, prompt: null, promptFor: null, promptStatus: "idle" };
    library.connectRows = [row("claude_desktop", "connected")];
    await library.openDesktop(claude);
    const open = calls.find((c) => c.cmd === "cg_open_desktop_agent")!;
    expect(open.args).toEqual({ agent: "claude-desktop", prompt: "Read the doc." });
    expect(library.handoff?.status).toBe("launched");
    expect(library.handoff?.notice).toMatch(/also copied/);
    // not recorded as "asked": nobody verified the apps send it
    expect(calls.some((c) => String(c.args?.path).includes("request_extraction"))).toBe(false);
  });

  it("too-long path: copied, app opened without it, says paste", async () => {
    setup({ agent: "claude-desktop", opened: true, copied: true, prompt_in_link: false });
    setTransport(fake((cmd, args) => {
      if (cmd === "cg_call") return { prompt: "x".repeat(20000) };
      return { agent: "claude-desktop", opened: true, copied: true, prompt_in_link: false };
    }));
    await library.openDesktop(claude);
    expect(library.handoff?.notice).toBe("The request is copied — paste it into the new chat.");
    expect(library.handoff?.prompt).toBeNull(); // copied, so the page need not repeat it
  });

  it("a failed copy hands the prompt over on screen", async () => {
    setTransport(fake((cmd) => (cmd === "cg_call" ? { prompt: "P" } : { agent: "claude-desktop", opened: true, copied: false, prompt_in_link: false })));
    library.handoff = { docId: "d1", mode: "extract", autoMode: "extract", purpose: "", status: "ready", error: null, launched: null, notice: null, recordError: null, prompt: null, promptFor: null, promptStatus: "idle" };
    library.connectRows = [row("claude_desktop", "connected")];
    await library.openDesktop(claude);
    expect(library.handoff?.prompt).toBe("P");
  });

  it("a refusal shows the prompt and a sentence, and the status returns to ready", async () => {
    setTransport(fake((cmd) => {
      if (cmd === "cg_call") return { prompt: "P" };
      throw { reason: "app_unavailable", message: "Could not open the app (exit 1)." };
    }));
    library.handoff = { docId: "d1", mode: "extract", autoMode: "extract", purpose: "", status: "ready", error: null, launched: null, notice: null, recordError: null, prompt: null, promptFor: null, promptStatus: "idle" };
    library.connectRows = [row("claude_desktop", "connected")];
    await library.openDesktop(claude);
    expect(library.handoff?.status).toBe("ready");
    expect(library.handoff?.error).toMatch(/Could not open the app/);
    expect(library.handoff?.prompt).toBe("P");
  });

  it("does nothing when the app needs repair", async () => {
    setup({}, [row("claude_desktop", "stale")]);
    await library.openDesktop(claude);
    expect(calls).toEqual([]);
  });
});
