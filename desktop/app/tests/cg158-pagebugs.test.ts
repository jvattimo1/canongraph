// cg158 — page bugs photographed on 20 Nov. Invented names only.
// 1 no address, port, "sidecar" or /api/ path ever reaches the screen; 2 the Documents name cell clips;
// 3 the rail never cuts a label; 4 adding templates shows each file at once; 5 the status chip keeps the
// import count; 6 health sentences in everyday words.
// Deliberate break (applied, failed, reverted): removing the URL and "sidecar unreachable" handling from
// plainText → "clean every raw transport shape" and "one calm sentence … 54316this request" failed.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { errorMessage, isUnreachable, plainText, UNREACHABLE_PLAIN } from "../src/lib/errors";
import { failureOf } from "../src/lib/calm";
import { statusChip, type ChipInput } from "../src/lib/statusChip";
import { mergeProblems, plainBackend, plainHealthText, plainReady, type HealthSnapshot } from "../src/lib/health";

const root = new URL("../src/", import.meta.url).pathname;
const read = (f: string) => readFileSync(join(root, f), "utf8");
const FORBIDDEN = /127\.0\.0\.1|localhost|sidecar|https?:\/\/|\/api\/|:\d{4,5}\b/i;

const RAW = [
  "sidecar unreachable: error sending request for url (http://127.0.0.1:54316/api/v1/graph/viewdata)",
  "sidecar unreachable: error sending request",
  "sidecar unreachable: error sending request for url (http://127.0.0.1:54316this request)",
  "500: " + JSON.stringify({ error: "failed to open http://127.0.0.1:54316/api/v1/x" }),
  "CanonGraph is busy right now — it did not answer /api/v1/documents?limit=200 within 60s. It is working.",
  "error trying to connect: tcp connect error to localhost:8123",
  "the sidecar exited with status 1",
  "request to /api/v1/health/fix failed",
];

describe("1 · no address, port, sidecar or route reaches the screen", () => {
  it("errorMessage / plainText clean every raw transport shape", () => {
    for (const r of RAW) {
      expect(errorMessage(new Error(r)), r).not.toMatch(FORBIDDEN);
      expect(plainText(r), r).not.toMatch(FORBIDDEN);
    }
  });
  it("the raw transport error becomes one calm sentence (not the malformed '54316this request')", () => {
    expect(errorMessage(new Error(RAW[0]))).toBe(UNREACHABLE_PLAIN);
    expect(plainText("see http://127.0.0.1:54316/api/v1/x) now")).not.toMatch(/54316/);
  });
  it("unreachable is treated like busy for a screen: wait and retry, never an error panel", () => {
    expect(isUnreachable(new Error(RAW[0]))).toBe(true);
    expect(failureOf(new Error(RAW[0]), false)).toBe("wait");
    expect(failureOf(new Error(RAW[0]), true)).toBe("keep");
    expect(failureOf(new Error("500: {\"error\":\"bad\"}"), false)).toBe("error");
  });
  const files = (d: string): string[] =>
    readdirSync(d).flatMap((f) => {
      const p = join(d, f);
      return statSync(p).isDirectory() ? files(p) : /\.(svelte|ts)$/.test(f) ? [p] : [];
    });
  // places where `.message` is not a caught error's text (an engine finding, a refusal object, a pattern test)
  const OK_FILES = new Set(["lib/errors.ts", "lib/modelsView.ts", "lib/stores/packs.svelte.ts", "lib/stores/changes.svelte.ts", "components/ConnectAI.svelte"]);
  it("no screen, component or store prints a caught error's own text", () => {
    const bad: string[] = [];
    for (const p of files(root)) {
      const rel = p.slice(root.length);
      if (rel.startsWith("mocks/") || OK_FILES.has(rel)) continue;
      readFileSync(p, "utf8").split("\n").forEach((l, i) => {
        if (/\b(?:e|err|error)(?: as Error\)?)?\??\.message\b/.test(l) || /String\((?:e|err|error)(?: as Error\)?\?*\.message)?\)/.test(l) || /String\(\(?(?:e|err|error) as Error\)/.test(l)) bad.push(`${rel}:${i + 1} ${l.trim()}`);
      });
    }
    expect(bad).toEqual([]);
  });
  it("the shell no longer puts the request address in its message", () => {
    const rs = readFileSync(new URL("../../src-tauri/src/proxy.rs", import.meta.url), "utf8");
    expect(rs).toMatch(/without_url\(\)/);
    expect(rs).not.toMatch(/"sidecar unreachable: \{e\}"/);
  });
  it("the Ask graph pane shows the calm waiting state, not an error, while the engine is away", () => {
    const ask = read("screens/Ask.svelte");
    expect(ask.indexOf("graph.waiting")).toBeGreaterThan(-1);
    expect(ask.indexOf("graph.waiting")).toBeLessThan(ask.indexOf('graph.status === "error"'));
  });
});

describe("2 · the Documents name cell clips", () => {
  const lib = read("screens/Library.svelte");
  const css = (sel: string) => new RegExp(sel.replace(/[.]/g, "\\.") + "\\s*\\{([^}]*)\\}").exec(lib)?.[1] ?? "";
  it("the path is one clipped line with its full text in the title", () => {
    expect(lib).toMatch(/class="mono path" title=\{d\.doc_id\}/);
    expect(css(".n2 .path")).toMatch(/text-overflow:\s*ellipsis/);
    expect(css(".n2 .path")).toMatch(/overflow:\s*hidden/);
  });
  it("the second line and the button wrap or clip inside the cell", () => {
    expect(css(".n2")).toMatch(/flex-wrap:\s*wrap/);
    expect(css(".n2")).toMatch(/overflow:\s*hidden/);
    expect(css(".doc-open")).toMatch(/overflow:\s*hidden/);
    expect(css(".doc-open")).toMatch(/min-width:\s*0/);
  });
});

describe("3 · the rail never cuts a label", () => {
  it("is wide enough and does not ellipsise", () => {
    const rail = read("components/Rail.svelte");
    const tokens = read("styles/tokens.css");
    expect(Number(/--rail-w:\s*(\d+)px/.exec(tokens)?.[1])).toBeGreaterThanOrEqual(84);
    const name = /\.name\s*\{([^}]*)\}/.exec(rail)?.[1] ?? "";
    expect(name).not.toMatch(/text-overflow/);
    expect(name).not.toMatch(/overflow:\s*hidden/);
  });
});

describe("4 · adding templates shows every file at once", () => {
  beforeEach(() => vi.resetModules());
  async function boot(onAdd: (path: string) => Promise<unknown>) {
    const { setTransport } = await import("../src/lib/transport");
    const names: string[] = [];
    setTransport({
      kind: "mock", listen() {}, onDragDrop() {},
      invoke: (async (_c: string, a?: Record<string, unknown>) => {
        const p = String(a?.path);
        const body = a?.body as Record<string, unknown> | undefined;
        if (p === "/api/v1/doc-templates" && body) {
          const r = (await onAdd(String(body.path))) as { added: { name: string; kind: string } };
          names.push(r.added.name);
          return r;
        }
        if (p === "/api/v1/doc-templates") return { templates: names.map((n) => ({ name: n, kind: "docx", ext: ".docx", description: "", tags: [], bytes: 1, added_at: "2026-11-01T00:00:00Z", sample: false })), count: names.length, accepts: [".docx", ".pptx"], samples: { names: [], installed: [] } };
        throw new Error(`404: {"error":"no route ${p}"}`);
      }) as never,
    });
    return (await import("../src/lib/stores/templates.svelte")).templatesStore;
  }
  it("every chosen file is a row the moment it is chosen; the list refreshes as each finishes", async () => {
    const gates: (() => void)[] = [];
    const T = await boot((path) => new Promise((res, rej) => gates.push(() => (/Bad/.test(path) ? rej(new Error('400: {"error":"template \\"Bad\\" is damaged"}')) : res({ added: { name: path.split("/").pop()!.replace(/\.\w+$/, ""), kind: "docx" } })))));
    await T.load();
    const done = T.addPaths(["/Users/demo/Decks/Alder pack.docx", "/Users/demo/Decks/Bad file.docx", "/Users/demo/Decks/Maple pack.pptx", "/Users/demo/Decks/Fees.zip"]);
    // at once: three waiting, one already refused, none finished
    expect(T.queue.map((i) => i.state)).toEqual(["failed", "adding", "adding", "adding"]);
    expect(T.queue[0].reason).toMatch(/cannot use a \.zip file as a template/i);
    expect(T.addingNames.length).toBe(3);
    await vi.waitFor(() => expect(gates.length).toBe(1)); // one engine call at a time
    gates[0]();
    await vi.waitFor(() => expect(T.queue.find((i) => i.name === "Alder pack")?.state).toBe("added"));
    expect(T.templates.map((t) => t.name)).toContain("Alder pack"); // refreshed before the next finishes
    await vi.waitFor(() => expect(gates.length).toBe(2));
    gates[1]();
    await vi.waitFor(() => expect(T.queue.find((i) => i.name === "Bad file.docx")?.state).toBe("failed"));
    expect(T.queue.find((i) => i.name === "Bad file.docx")?.reason).toMatch(/damaged/);
    await vi.waitFor(() => expect(gates.length).toBe(3));
    gates[2]();
    await done;
    expect(T.queue.map((i) => i.state)).toEqual(["failed", "added", "failed", "added"]);
  });
  it("an add that never gets an answer ends as a failure the person can retry, and the next file still runs", async () => {
    let calls = 0;
    const T = await boot((path) => {
      calls++;
      if (/Lost/.test(path)) return new Promise(() => {});                 // the reply never comes
      return Promise.resolve({ added: { name: "Maple pack", kind: "pptx" } });
    });
    T.addWaitMs = 30;
    await T.load();
    const done = T.addPaths(["/Users/demo/Decks/Lost model.docx", "/Users/demo/Decks/Maple pack.pptx"]);
    expect(T.queue.map((i) => i.state)).toEqual(["adding", "adding"]);
    await done;
    expect(T.queue.find((i) => i.name === "Lost model.docx")?.state).toBe("failed");
    expect(T.queue.find((i) => i.name === "Lost model.docx")?.reason).toMatch(/did not answer.*not added/i);
    expect(T.queue.find((i) => i.name === "Maple pack")?.state).toBe("added");
    expect(calls).toBe(2);
  });
  it("Try again re-runs only that file", async () => {
    let n = 0;
    const T = await boot(async (path) => {
      if (n++ === 0) throw new Error('503: {"error":"engine_busy"}');
      return { added: { name: path.split("/").pop()!.replace(/\.\w+$/, ""), kind: "docx" } };
    });
    await T.load();
    await T.addPaths(["/Users/demo/Decks/Alder pack.docx"]);
    expect(T.queue[0].state).toBe("failed");
    expect(T.queue[0].reason).not.toMatch(FORBIDDEN);
    await T.retryAdd(T.queue[0].id);
    expect(T.queue[0].state).toBe("added");
  });
  it("the page has no dimmed button and no 'No templates yet' while rows are showing", () => {
    const t = read("screens/Templates.svelte");
    expect(t).not.toMatch(/disabled=\{T\.adding/);
    expect(t).toMatch(/none = \$derived\(T\.status === "loaded" && !T\.templates\.length && !T\.queue\.length\)/);
    expect(t).toMatch(/Could not add: /);
  });
});

describe("5 · the status chip keeps the import count", () => {
  const base = (o: Partial<ChipInput> = {}): ChipInput => ({
    engineStopped: false, engineReachable: true, memoryInUse: false, engineBusy: false, health: "ok", healthProblems: 0,
    llm: { text: "off", tone: "off" }, stages: null, queue: { running: 0, done: 0, total: 0, extracting: 0 }, ...o,
  });
  const stages = { searchable: { done: 667, total: 803 }, extracted: { done: 0, total: 667 } };
  it("Working: 667 of 803 files · 4 to look at", () => {
    const c = statusChip(base({ stages, health: "warn", healthProblems: 4, healthProblem: "A watched folder is not being watched" }));
    expect(`${c.text} · ${c.reason}`).toBe("Working: 667 of 803 files · 4 to look at");
    expect(c.kind).toBe("attention");
    expect(c.target).toBe("diagnostics");
    expect(c.lines.join("\n")).toContain("Importing: 667 of 803 files");
  });
  it("without an import it is still Needs attention with the first problem", () => {
    expect(statusChip(base({ health: "warn", healthProblems: 2, healthProblem: "Low disk" }))).toMatchObject({ text: "Needs attention", reason: "Low disk" });
  });
  it("a stopped or unreachable engine still wins over the progress", () => {
    expect(statusChip(base({ stages, engineStopped: true })).text).toBe("Needs attention");
  });
});

describe("6 · health sentences in everyday words", () => {
  it("rewrites the engine's developer wording", () => {
    expect(plainHealthText("136 file(s) waiting; the oldest for 27.2 h.")).toBe("136 files waiting; the oldest has been waiting 27 hours.");
    expect(plainHealthText("1 file(s) waiting; the oldest for 1 min.")).toBe("1 file waiting; the oldest has been waiting 1 minute.");
    expect(plainHealthText("762 document(s) waiting; the oldest for 27.2 h.")).toBe("762 documents waiting; the oldest has been waiting 27 hours.");
    expect(plainHealthText("The database's journal is not being emptied")).not.toMatch(/journal/);
    const d = plainHealthText("Its write-ahead journal is 2.1 GB. Compacting checkpoints it.");
    expect(d).not.toMatch(/write-ahead|journal|checkpoint/i);
    expect(d).toContain("2.1 GB");
  });
  it("applies to the problems the panel and the chip read", () => {
    const snap: HealthSnapshot = { status: "warn", signals: [], problems: [{ key: "backlog", level: "warn", title: "Extraction is far behind", detail: "762 document(s) waiting; the oldest for 27.2 h.", fix: "pause_extraction" }] };
    expect(mergeProblems(snap)[0].detail).toBe("762 documents waiting; the oldest has been waiting 27 hours.");
  });
  it("Diagnostics says 'Runs' and 'Ready to use' in words", () => {
    expect(plainBackend("embedded")).toBe("Inside CanonGraph, on this Mac");
    expect(plainReady(false, true)).toMatch(/Not yet/);
    expect(plainReady(true, true)).toBe("Yes");
    expect(plainReady(null, false)).toBe("—");
  });
});

describe("health report readiness (cg156)", () => {
  it("treats a body without counts as not ready", async () => {
    const { reportReady } = await import("../src/lib/health");
    expect(reportReady(null)).toBe(false);
    expect(reportReady({ status: "starting" } as never)).toBe(false);
    expect(reportReady({ nodes: 0, edges: 0 })).toBe(true);
  });
});

describe("a file the template library does not take says its type and what to do", () => {
  it("names the type; older Excel files say how to convert; macro-enabled workbooks are taken", async () => {
    const { refusedTypeText, splitTemplatePaths, TEMPLATE_EXTS } = await import("../src/lib/templates");
    expect(refusedTypeText("/Users/demo/Larch model.xlsb")).toMatch(/older Excel file \(\.xlsb\).*save it as \.xlsx or \.xlsm/i);
    expect(refusedTypeText("/Users/demo/Larch pack.pdf")).toMatch(/PDF cannot be a template/);
    expect(refusedTypeText("/Users/demo/notes.zip")).toMatch(/cannot use a \.zip file/);
    expect(TEMPLATE_EXTS).toContain(".xlsm");
    expect(splitTemplatePaths(["/Users/demo/Larch carve-out model.xlsm", "/Users/demo/Larch.xltm"]).take.length).toBe(2);
  });
});
