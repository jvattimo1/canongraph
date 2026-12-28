// Stores and the transport contract, driven through a fake transport.
import { beforeEach, describe, expect, it } from "vitest";
import { setTransport, type Transport } from "../src/lib/transport";
import { api, call, configureCall, proposalsPath } from "../src/lib/api";
import { createBus, EVENTS, bus } from "../src/lib/bus";
import { memoryInUseFrom, parseCallError, refusalMessage } from "../src/lib/errors";
import { classifyDrop, extractDropPaths, outcomeOf, trimFinished, type ImportItem } from "../src/lib/stores/importer.svelte";
import { parseHash, routeHash } from "../src/lib/stores/ui.svelte";
import { agentBlockedReason, agentWorkingDirectory, defaultHandoffMode, launchRefusal } from "../src/lib/handoff";

type Handler = (cmd: string, args?: Record<string, unknown>) => unknown;
const calls: { cmd: string; args?: Record<string, unknown> }[] = [];
function fake(h: Handler): Transport {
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
const busy = () => {
  throw new Error('409: {"error":"held","reason":"memory_in_use","profile":"beacon"}');
};

beforeEach(() => {
  calls.length = 0;
});

describe("transport contract (CG.call parity)", () => {
  it("sends {path} for a GET and {path, body} for a POST — no method field", async () => {
    setTransport(fake(() => ({})));
    await call("/api/v1/documents");
    await call("/api/v1/search", { query: "x" });
    expect(calls).toEqual([
      { cmd: "cg_call", args: { path: "/api/v1/documents" } },
      { cmd: "cg_call", args: { path: "/api/v1/search", body: { query: "x" } } },
    ]);
  });

  it("refuses a path outside /api/v1/ before any round trip", async () => {
    setTransport(fake(() => ({})));
    await expect(call("/mcp")).rejects.toThrow(/must start with/);
    expect(calls).toHaveLength(0);
  });

  it("raises memory-busy at the chokepoint — except while switching", async () => {
    let seen: unknown = null;
    let switching = false;
    configureCall({ onMemoryBusy: (b) => (seen = b), isSwitching: () => switching });
    setTransport(fake(busy));
    await expect(call("/api/v1/viewdata")).rejects.toThrow();
    expect(seen).toEqual({ profile: "beacon" });
    seen = null;
    switching = true;
    await expect(call("/api/v1/use_profile", { name: "x" })).rejects.toThrow();
    expect(seen).toBeNull();
  });

  it("asks for reranked search and engine-side filtering", async () => {
    setTransport(fake(() => ({ passages: [] })));
    await api.search("who", 10);
    expect(calls[0].args).toEqual({ path: "/api/v1/search", body: { query: "who", top_k: 10, rerank: true } });
    expect(proposalsPath({ status: "all", limit: 51, facets: true, docId: "a b", kind: "entity" })).toBe(
      "/api/v1/proposals?status=all&facets=1&limit=51&doc_id=a%20b&kind=entity",
    );
  });
});

describe("error envelopes", () => {
  it("parses status and body, and requires BOTH halves for memory_in_use", () => {
    expect(parseCallError(new Error('404: {"error":"no"}'))).toMatchObject({ status: 404, body: { error: "no" } });
    expect(memoryInUseFrom(new Error('409: {"reason":"memory_in_use","profile":"p"}'))).toEqual({ profile: "p" });
    expect(memoryInUseFrom(new Error('409: {"reason":"other"}'))).toBeNull();
    expect(memoryInUseFrom(new Error('500: {"reason":"memory_in_use"}'))).toBeNull();
    expect(refusalMessage("hidden_path")).toMatch(/Hidden/);
    expect(refusalMessage("new_reason")).toBeNull();
  });
});

describe("invalidation bus", () => {
  it("isolates a throwing or rejecting subscriber and returns awaitable results", async () => {
    const b = createBus();
    const got: string[] = [];
    b.on(EVENTS.GRAPH_CHANGED, () => {
      throw new Error("boom");
    });
    b.on(EVENTS.GRAPH_CHANGED, async () => {
      throw new Error("async boom");
    });
    b.on(EVENTS.GRAPH_CHANGED, () => got.push("ok"));
    const off = b.on(EVENTS.GRAPH_CHANGED, () => got.push("off"));
    off();
    await Promise.all(b.emit(EVENTS.GRAPH_CHANGED));
    expect(got).toEqual(["ok"]);
  });
});

describe("import tray outcomes", () => {
  const item = (over: Partial<ImportItem>): ImportItem => ({ id: "1", path: "/a", name: "a", status: "done", result: null, error: null, startedAt: 0, finishedAt: 0, ...over });

  it("names the four endings, never softer than the truth", () => {
    expect(outcomeOf(item({ result: { extracted: true, chunks_indexed: 12, spotted: { ran: true, proposals: 3 } } }))).toEqual({ kind: "indexed", chunks: 12, findings: 3, autoAccepted: null });
    expect(outcomeOf(item({ result: { extracted: true, chunks_indexed: 4, spotted: { ran: false, reason: "no model" } } }))).toEqual({ kind: "skipped", chunks: 4, reason: "no model" });
    expect(outcomeOf(item({ result: { extracted: true, unchanged: true } }))).toEqual({ kind: "unchanged" });
    expect(outcomeOf(item({ status: "failed", result: { extracted: false, reason: "no extractor for .png" } }))).toEqual({ kind: "not-added", reason: "no extractor for .png" });
    expect(outcomeOf(item({ status: "failed", error: "outside roots" }))).toEqual({ kind: "not-added", reason: "outside roots" });
  });

  it("reads Tauri drag-drop payload variants", () => {
    expect(classifyDrop({ type: "over", position: {} })).toBe("hover");
    expect(classifyDrop({ type: "leave" })).toBe("leave");
    expect(classifyDrop({ type: "drop", paths: ["/x"] })).toBe("drop");
    expect(classifyDrop({ type: "drop" })).toBe("drop-empty");
    expect(classifyDrop({ paths: ["/x"] })).toBe("drop");
    expect(extractDropPaths(["/a", 3, ""])).toEqual(["/a"]);
  });

  it("evicts only finished rows past the bound", () => {
    const q = [item({ id: "a" }), item({ id: "b", status: "reading" }), item({ id: "c" }), item({ id: "d" })];
    expect(trimFinished(q, 2).map((i) => i.id)).toEqual(["b", "c", "d"]);
  });
});

describe("routing", () => {
  it("round-trips hashes", () => {
    expect(parseHash("#/library/q2%20deck")).toEqual({ screen: "library", param: "q2 deck" });
    expect(parseHash("#/nope")).toEqual({ screen: "ask", param: null });
    expect(routeHash({ screen: "settings", param: "models" })).toBe("#/settings/models");
  });
});

describe("agent handoff", () => {
  it("derives the start folder from the config path, or refuses", () => {
    expect(agentWorkingDirectory({ config_path: "/Users/j/.codex/config.toml" } as never)).toBe("/Users/j");
    expect(agentWorkingDirectory({ config_path: "/Users/j/.claude.json" } as never)).toBe("/Users/j");
    expect(agentWorkingDirectory({ config_path: "relative/x" } as never)).toBeNull();
  });

  it("offers a launch only when wired AND launchable", () => {
    const base = { id: "claude-code", name: "Claude Code", cli_path: "/bin/claude", config_path: "/Users/j/.claude.json" };
    expect(agentBlockedReason({ ...base, wired: true, launchable: true })).toBeNull();
    expect(agentBlockedReason({ ...base, wired: false, launchable: true })).toMatch(/not connected yet/);
    expect(agentBlockedReason({ ...base, wired: true, launchable: false })).toMatch(/no command line/);
    expect(defaultHandoffMode(0)).toBe("design");
    expect(defaultHandoffMode(null)).toBe("extract");
    expect(launchRefusal({ reason: "unknown_agent", message: "" })).toEqual({ reason: "unknown_agent", message: "unknown_agent" });
  });
});
