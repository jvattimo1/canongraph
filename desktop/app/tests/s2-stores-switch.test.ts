// s2 item 3: a reply from the previous project, or from an older request, never lands over a newer one.
// Each test holds the first read on a deferred promise, switches project (as memory.switchMemory does:
// bump the read epoch, then emit MEMORY_SWITCHED), lets the NEW project answer, then releases the old reply.
import { beforeEach, describe, expect, it } from "vitest";
import { bumpEpoch, resetFlights } from "../src/lib/api";
import { bus, EVENTS } from "../src/lib/bus";
import { setTransport, type Transport } from "../src/lib/transport";
import { findingsStore } from "../src/lib/stores/findings.svelte";
import { changesStore } from "../src/lib/stores/changes.svelte";
import { library } from "../src/lib/stores/library.svelte";
import { conflictsStore } from "../src/lib/stores/conflicts.svelte";
import { templatesStore } from "../src/lib/stores/templates.svelte";
import { insightsStore } from "../src/lib/stores/insights.svelte";
import { tablesStore } from "../src/lib/stores/tables.svelte";
import { graph } from "../src/lib/stores/graph.svelte";
import { callsStore } from "../src/lib/stores/calls.svelte";
import { sorting as sortingStore } from "../src/lib/stores/sorting.svelte";

const deferred = <T,>() => { let resolve!: (v: T) => void; let reject!: (e: unknown) => void; const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; }); return { promise, resolve, reject }; };
const tick = (ms = 5) => new Promise((r) => setTimeout(r, ms));

/** a transport whose answer is chosen per call: `h(path, n)` where n counts calls to that path (from 1) */
function engine(h: (path: string, n: number, body?: unknown) => unknown | Promise<unknown>) {
  const seen = new Map<string, number>();
  const t: Transport = {
    kind: "mock", listen() {}, onDragDrop() {},
    async invoke<T>(_cmd: string, args?: Record<string, unknown>) {
      const path = String(args?.path ?? "");
      const n = (seen.get(path) ?? 0) + 1;
      seen.set(path, n);
      return (await h(path, n, args?.body)) as T;
    },
  };
  setTransport(t);
}
function switchProject(to: string) {
  bumpEpoch();
  return Promise.all(bus.emit(EVENTS.MEMORY_SWITCHED, { from: "Larch", to }));
}

beforeEach(() => { resetFlights(); });

describe("s2 findings", () => {
  it("a Larch reply that lands after the switch does not become Alder's list", async () => {
    findingsStore.reset();
    const old = deferred<unknown>();
    engine((p, n) => (!p.includes("/findings") ? {} : n === 1 ? old.promise : { items: [{ id: "a1", kind: "open_question", state: "open", title: "Alder question" }], counts: {} }));
    const first = findingsStore.load();
    await switchProject("Alder");
    await findingsStore.load();
    expect(findingsStore.items.map((i) => i.id)).toEqual(["a1"]);
    old.resolve({ items: [{ id: "l1", kind: "open_question", state: "open", title: "Larch question" }], counts: {} });
    await first;
    expect(findingsStore.items.map((i) => i.id)).toEqual(["a1"]);
  });

  it("after a switch the old list is gone at once (nothing to mark against the new project)", async () => {
    engine((p) => (p.includes("/findings") ? { items: [{ id: "l1", kind: "open_question", state: "open", title: "x" }], counts: {} } : {}));
    await findingsStore.load();
    expect(findingsStore.items.length).toBe(1);
    await switchProject("Alder");
    expect(findingsStore.items).toEqual([]);
    expect(await findingsStore.mark("l1", "done")).toBe(false);
  });
});

describe("s2 changes", () => {
  it("a poll begun on the previous project does not baseline its head into the new one", async () => {
    changesStore.reset();
    const old = deferred<unknown>();
    engine((p, n) => (!p.includes("/changes") ? {} : n === 1 ? old.promise : { head: 5, changed: false, full_refresh: false, kinds: {} }));
    const poll = (changesStore as unknown as { poll(): Promise<void> }).poll();
    await switchProject("Alder"); // reset(): head = null, a fresh poll is scheduled
    old.resolve({ head: 900, changed: true, full_refresh: true, kinds: {} });
    await poll;
    expect(changesStore.head).toBeNull();
  });
});

describe("s2 library", () => {
  const docs = (p: string, n: number, from = 0) => Array.from({ length: n }, (_, i) => ({ doc_id: `${p}${from + i}`, source: `${p}${from + i}.md`, findings: { total: 0 } }));

  it("an older list read does not overwrite the new project's rows", async () => {
    library.invalidate();
    const old = deferred<unknown>();
    engine((p, n) => (!p.includes("/documents") ? {} : n === 1 ? old.promise : { documents: docs("alder", 2), total: 2 }));
    const first = library.load();
    await switchProject("Alder");
    await library.load();
    old.resolve({ documents: docs("larch", 3), total: 3, truncated: true, cursor: "larch-cursor" });
    await first;
    expect(library.docs.map((d) => d.doc_id)).toEqual(["alder0", "alder1"]);
    expect(library.cursor).toBeNull();
  });

  it("a page of the previous project's documents is not appended to the new project's list", async () => {
    library.invalidate();
    const old = deferred<unknown>();
    engine((p) => (!p.includes("/documents") ? {} : p.includes("cursor=") ? old.promise : { documents: docs("larch", 2), total: 5, truncated: true, cursor: "c1" }));
    await library.load();
    const more = library.loadMoreDocs();
    await tick();
    library.invalidate();
    await switchProject("Alder");
    engine((p) => (p.includes("/documents") ? { documents: docs("alder", 1), total: 1 } : {}));
    await library.load();
    old.resolve({ documents: docs("larch", 2, 2), total: 5 });
    await more;
    expect(library.docs.map((d) => d.doc_id)).toEqual(["alder0"]);
    expect(library.loadingMore).toBe(false);
  });

  it("a failed Load more is shown, not an unhandled rejection", async () => {
    library.invalidate();
    engine((p) => {
      if (!p.includes("/documents")) return {};
      if (p.includes("cursor=")) throw new Error("500: the engine could not read the next page");
      return { documents: docs("larch", 2), total: 5, truncated: true, cursor: "c1" };
    });
    await library.load();
    await library.loadMoreDocs();
    expect(library.moreError).toContain("could not read the next page");
    expect(library.loadingMore).toBe(false);
  });

  it("a refresh keeps the rows the person paged in", async () => {
    library.invalidate();
    engine((p) => {
      if (!p.includes("/documents")) return {};
      if (p.includes("cursor=c2")) return { documents: docs("larch", 100, 400), total: 500 };
      if (p.includes("cursor=c1")) return { documents: docs("larch", 200, 200), total: 500, truncated: true, cursor: "c2" };
      return { documents: docs("larch", 200), total: 500, truncated: true, cursor: "c1" };
    });
    await library.load();
    await library.loadMoreDocs();
    await library.loadMoreDocs();
    expect(library.docs.length).toBe(500);
    await library.load(); // a background refresh after an import
    expect(library.docs.length).toBe(500);
    // the paging state follows the reply; pressing Load more reads on past rows already shown, to the end
    expect(library.cursor).toBe("c1");
    await library.loadMoreDocs();
    expect(library.docs.length).toBe(500);
    expect(library.cursor).toBeNull();
    expect(library.docsTruncated).toBe(false);
  });

  it("a list that grows past one page gets its Load more back, and every document can be reached", async () => {
    library.invalidate();
    let total = 150;
    engine((p) => {
      if (!p.includes("/documents")) return {};
      if (total <= 200) return { documents: docs("alder", total), total };
      if (p.includes("cursor=c2")) return { documents: docs("alder", total - 400, 400), total };
      if (p.includes("cursor=c1")) return { documents: docs("alder", 200, 200), total, truncated: true, cursor: "c2" };
      return { documents: docs("alder", 200), total, truncated: true, cursor: "c1" };
    });
    await library.load();
    expect(library.cursor).toBeNull();
    total = 450; // an import added 300
    await library.load();
    expect(library.docsTruncated).toBe(true);
    expect(library.cursor).toBe("c1");
    await library.loadMoreDocs();
    await library.loadMoreDocs();
    expect(new Set(library.docs.map((d) => d.doc_id)).size).toBe(450);
    expect(library.docs.length).toBe(450);
    expect(library.cursor).toBeNull();
  });

  it("a background refresh reads only the first page and merges it into the paged rows", async () => {
    library.invalidate();
    let head = docs("larch", 200);
    const calls: string[] = [];
    engine((p) => {
      if (!p.includes("/documents")) return {};
      calls.push(p);
      if (p.includes("cursor=c2")) return { documents: docs("larch", 100, 400), total: 500 };
      if (p.includes("cursor=c1")) return { documents: docs("larch", 200, 200), total: 500, truncated: true, cursor: "c2" };
      return { documents: head, total: 500, truncated: true, cursor: "c1" };
    });
    await library.load();
    await library.loadMoreDocs();
    await library.loadMoreDocs();
    calls.length = 0;
    // one document changed, one is new at the head, one was removed from the head
    head = [{ ...head[0], source: "renamed.md" }, ...head.slice(2), { doc_id: "larch200x", source: "new.md", findings: { total: 3 } }];
    await library.load();
    expect(calls.length).toBe(1);
    expect(calls[0]).not.toContain("cursor=");
    expect(library.docs.length).toBe(500 - 1 + 1);
    expect(library.docs.find((d) => d.doc_id === "larch0")?.source).toBe("renamed.md");
    expect(library.docs.some((d) => d.doc_id === "larch1")).toBe(false);
    expect(library.docs.some((d) => d.doc_id === "larch200x")).toBe(true);
    expect(library.docs.some((d) => d.doc_id === "larch499")).toBe(true);
    expect(library.findings["larch200x"]).toBe(3);
    expect(library.cursor).toBe("c1");
  });

  it("a refresh landing while Load more is out does not drop the page", async () => {
    library.invalidate();
    const page = deferred<unknown>();
    engine((p) => {
      if (!p.includes("/documents")) return {};
      if (p.includes("cursor=c1")) return page.promise;
      return { documents: docs("larch", 200), total: 300, truncated: true, cursor: "c1" };
    });
    await library.load();
    const more = library.loadMoreDocs();
    await tick();
    await library.load(); // the refresh lands first
    page.resolve({ documents: docs("larch", 100, 200), total: 300 });
    await more;
    expect(library.docs.length).toBe(300);
    expect(library.cursor).toBeNull();
    expect(library.loadingMore).toBe(false);
  });
});

describe("s2 conflicts", () => {
  const listing = (n: number) => ({ issues: [], companies: [], count: n, shown: n, open: n, checked: 0, headline: `${n} open` });

  it("an issues read begun on the previous project is dropped, and its markers are forgotten at the switch", async () => {
    const old = deferred<unknown>();
    engine((p, n) => (!p.includes("/conflicts/issues") ? {} : n <= 2 ? old.promise : listing(0)));
    conflictsStore.open = { total: 4 } as never;
    conflictsStore.reliability = { "larch.md": { doc_id: "larch.md" } as never };
    const first = conflictsStore.load();
    await switchProject("Alder");
    expect(conflictsStore.open).toBeNull();
    expect(conflictsStore.reliability).toEqual({});
    old.resolve(listing(7));
    await first;
    expect(conflictsStore.issues?.open ?? 0).not.toBe(7);
  });
});

describe("s2 templates", () => {
  it("an older outputs reply does not land over a newer one, and a switch drops the old project's", async () => {
    templatesStore.start();
    templatesStore.stop();
    await tick();
    const old = deferred<unknown>();
    engine((p, n) => (!p.includes("/outputs") ? {} : n === 1 ? old.promise : { outputs: [{ file: "alder.pptx", name: "Alder" }], stale: 0 }));
    const first = templatesStore.loadOutputs();
    await switchProject("Alder");
    await tick();
    old.resolve({ outputs: [{ file: "larch.pptx", name: "Larch" }], stale: 3 });
    await first;
    expect(templatesStore.outputs.map((o) => o.file)).toEqual(["alder.pptx"]);
    expect(templatesStore.staleCount).toBe(0);
  });
});

describe("s2 insightsStore", () => {
  it("gaps and contradictions of the previous project are dropped", async () => {
    const old = deferred<unknown>();
    engine((p, n) => {
      if (!p.includes("/gaps") && !p.includes("/contradictions")) return {};
      if (n === 1) return old.promise;
      return p.includes("/gaps") ? { gaps: [{ entity_id: "a", name: "Alder" }], gaps_total: 1 } : { contradictions: [] };
    });
    const first = insightsStore.load(true);
    await switchProject("Alder");
    await insightsStore.load(true);
    old.resolve({ gaps: [{ entity_id: "l", name: "Larch" }], gaps_total: 1, contradictions: [] });
    await first;
    expect(insightsStore.gaps.map((g) => g.entity_id)).toEqual(["a"]);
  });
});

describe("s2 tables.show", () => {
  it("two quick opens: the older reply never shows table A's rows under table B's title", async () => {
    const slow = deferred<unknown>();
    const mk = (name: string) => ({ sql_name: name, table_id: name, doc_id: "d", source: "", title: name, sheet: null, page: null, columns: ["x"], row_count: 1, truncated: false });
    engine((p, n, body) => {
      if (p.endsWith("/tables")) return { tables: [mk("larch_a"), mk("larch_b")] };
      const sql = String((body as { sql?: string } | undefined)?.sql ?? p);
      if (sql.includes("larch_a")) return slow.promise;
      return { columns: ["x"], rows: [{ values: ["from B"] }], row_count: 1 };
    });
    tablesStore.close();
    await tablesStore.load();
    const a = tablesStore.show("larch_a");
    await tick();
    await tablesStore.show("larch_b");
    slow.resolve({ columns: ["x"], rows: [{ values: ["from A"] }], row_count: 1 });
    await a;
    expect(tablesStore.open?.sql_name).toBe("larch_b");
    expect(JSON.stringify(tablesStore.result)).toContain("from B");
    expect(JSON.stringify(tablesStore.result)).not.toContain("from A");
  });

  it("one failed read does not blank the catalogue", async () => {
    const mk = (name: string) => ({ sql_name: name, table_id: name, doc_id: "d", source: "", title: name, sheet: null, page: null, columns: [], row_count: 1, truncated: false });
    engine((_p, n) => { if (n === 1) return { tables: [mk("larch_a")] }; throw new Error("500: timeout"); });
    tablesStore.close();
    tablesStore.list = [];
    tablesStore.status = "idle";
    await tablesStore.load();
    expect(tablesStore.list.length).toBe(1);
    resetFlights();
    await tablesStore.load();
    expect(tablesStore.list.length).toBe(1);
  });
});

describe("s2 graph.loadMore", () => {
  it("does not throw when a project switch lands mid-flight, and adds nothing to the new data", async () => {
    const old = deferred<unknown>();
    engine(() => old.promise);
    graph.setData({ graph: { nodes: [{ id: "l1", type: "x", label: "Larch" }], edges: [], truncated: true, counts: { by_type: {} } } } as never);
    const more = graph.loadMore();
    await tick();
    graph.invalidate(); // the switch: data = null
    old.resolve({ graph: { nodes: [{ id: "l2", type: "x", label: "Larch 2" }], edges: [] } });
    await expect(more).resolves.toBeUndefined();
    expect(graph.data).toBeNull();
    expect(graph.loadingMore).toBe(false);
  });
});

describe("s2 calls", () => {
  it("a calls list from the previous project does not land after the switch, and the switch forgets the open call", async () => {
    const old = deferred<unknown>();
    engine((p, n) => {
      if (p.includes("/calls/recheck")) return { moved: [], line: null };
      if (p.startsWith("/api/v1/calls?")) return n === 1 ? old.promise : { calls: [{ id: "alder-call" }], total: 1 };
      return {};
    });
    callsStore.start();
    await tick();
    callsStore.selected = "larch-call";
    await switchProject("Alder");
    await tick(20);
    old.resolve({ calls: [{ id: "larch-call" }], total: 1 });
    await tick(20);
    expect((callsStore.calls as unknown as { id: string }[]).map((c) => c.id)).toEqual(["alder-call"]);
    expect(callsStore.selected).toBeNull();
  });
});

describe("s2 sorting", () => {
  it("an older jobs reply does not land over a newer one", async () => {
    const old = deferred<unknown>();
    engine((p, n) => (!p.includes("/calls/jobs") ? {} : n === 1 ? old.promise : { jobs: [{ id: "new", state: "to_sort" }] }));
    const first = sortingStore.load();
    resetFlights(); bumpEpoch();
    await sortingStore.load();
    old.resolve({ jobs: [{ id: "old", state: "to_sort" }] });
    await first;
    expect(sortingStore.rows.map((r) => r.id)).toEqual(["new"]);
  });
});

describe("s2 round 2 graph.loadMore flag", () => {
  it("a load-more from before a switch does not clear the flag of a new one", async () => {
    const a = deferred<unknown>();
    const b = deferred<unknown>();
    let calls = 0;
    engine(() => (++calls === 1 ? a.promise : b.promise));
    const trunc = { graph: { nodes: [{ id: "l1", type: "x", label: "Larch" }], edges: [], truncated: true, counts: { by_type: {} } } } as never;
    graph.setData(trunc);
    const first = graph.loadMore();
    await tick();
    graph.invalidate(); // the switch
    graph.setData({ graph: { nodes: [{ id: "a1", type: "x", label: "Alder" }, { id: "a2", type: "x", label: "Alder 2" }], edges: [], truncated: true, counts: { by_type: {} } } } as never); // the new project's data (a different page to ask for)
    const second = graph.loadMore();
    await tick();
    a.resolve({ graph: { nodes: [], edges: [] } });
    await first;
    expect(graph.loadingMore).toBe(true); // the new one is still out
    b.resolve({ graph: { nodes: [], edges: [] } });
    await second;
    expect(graph.loadingMore).toBe(false);
  });
});
