// cg321 — Findings: the list, its filters, marks and empty state (pure helpers and the store).
import { beforeEach, describe, expect, it, vi } from "vitest";

const calls: { path: string; body?: unknown }[] = [];
let reply: (path: string, body?: unknown) => unknown = () => ({});
vi.mock("../src/lib/api", () => ({
  call: (path: string, body?: unknown) => {
    calls.push({ path, body });
    try {
      return Promise.resolve(reply(path, body));
    } catch (e) {
      return Promise.reject(e);
    }
  },
}));

import { PLACES, placeOf, placeTarget, screenTitle } from "../src/lib/places";
import { claimText, countLine, emptyText, filterItems, groupItems, metaLine, NO_FILTER, peopleOf, targetOf, withState, type Finding, type FindingsView } from "../src/lib/findings";
import { findingsStore } from "../src/lib/stores/findings.svelte";

const item = (o: Partial<Finding>): Finding => ({ id: "x", kind: "open_question", title: "t", where: [{ label: "A call (2026-03-02) 02:00", call: "c1", doc_id: "c1", ts: "02:00" }], since: "2026-03-02", people: [], state: "open", ...o });

const ITEMS: Finding[] = [
  item({ id: "a1", kind: "action_open", title: "Send the lease", owner: "Hazel Birchfield", due_date: "2026-03-03", overdue: true, people: ["Hazel Birchfield", "Rowan Fernley"], since: "2026-03-09" }),
  item({ id: "a2", kind: "action_open", title: "Water the ferns", people: ["Linden Oakhurst"], since: "2026-03-05" }),
  item({ id: "q1", kind: "open_question", title: "Is the cap acceptable?", people: ["Rowan Fernley"], since: "2026-03-02" }),
  item({ id: "q2", kind: "open_question", title: "Who signs?", state: "dismissed", since: "2026-03-01" }),
  item({ id: "r1", kind: "request_outstanding", title: "1.1 Provide the lease", where: [{ label: "Requests.xlsx, 1.1", doc_id: "dq", locator: "Sheet1 row 4", char_start: 10, char_end: 20 }] }),
  item({ id: "o1", kind: "one_source_row", title: "The product Fern kit rests on one source", where: [{ label: "CIM.pdf", doc_id: "dcim", screen: "overview", row: { table: "products", id: "p1" } }] }),
  item({ id: "s1", kind: "said_vs_documents", title: "Hazel said revenue was 2.5 million", people: ["Hazel Birchfield"] }),
  item({ id: "p1", kind: "needs_your_approval", title: "Add a tab", where: [{ label: "Overview", screen: "overview", proposal: "pr1" }] }),
];

describe("the count line", () => {
  it("counts only open items, by kind, in the engine's order", () => {
    expect(countLine(ITEMS)).toBe("7 things to look at: 2 open actions, 1 open question, 1 figure said differently, 1 outstanding request, 1 row on one source, 1 change to approve");
  });
  it("is singular and quiet when empty", () => {
    expect(countLine([item({ kind: "action_open" })])).toBe("1 thing to look at: 1 open action");
    expect(countLine([])).toBe("Nothing to look at.");
    expect(countLine([item({ state: "done" })])).toBe("Nothing to look at.");
  });
});

describe("filters and groups", () => {
  it("leaves out marked items unless asked", () => {
    expect(filterItems(ITEMS, NO_FILTER).map((i) => i.id)).not.toContain("q2");
    expect(filterItems(ITEMS, { ...NO_FILTER, marked: true }).map((i) => i.id)).toContain("q2");
  });
  it("filters by kind and by person (case folded)", () => {
    expect(filterItems(ITEMS, { ...NO_FILTER, kind: "action_open" }).map((i) => i.id)).toEqual(["a1", "a2"]);
    expect(filterItems(ITEMS, { ...NO_FILTER, person: "rowan fernley" }).map((i) => i.id)).toEqual(["a1", "q1"]);
    expect(filterItems(ITEMS, { kind: "open_question", person: "Hazel Birchfield", marked: false })).toEqual([]);
  });
  it("lists the people, most items first", () => {
    expect(peopleOf(ITEMS)).toEqual(["Hazel Birchfield", "Rowan Fernley", "Linden Oakhurst"]);
  });
  it("groups by kind with the count of open items and no empty group", () => {
    const g = groupItems(filterItems(ITEMS, { ...NO_FILTER, marked: true }));
    expect(g.map((x) => x.kind)).toEqual(["action_open", "open_question", "said_vs_documents", "request_outstanding", "one_source_row", "needs_your_approval"]);
    expect(g.find((x) => x.kind === "open_question")).toMatchObject({ open: 1, head: "Open questions" });
    expect(groupItems(filterItems(ITEMS, { ...NO_FILTER, kind: "one_source_row" })).length).toBe(1);
  });
});

describe("where an item opens", () => {
  it("opens the call at its minute, the document at its locator, the Overview row, the approval", () => {
    expect(targetOf(ITEMS[0].where[0])).toEqual({ kind: "call", id: "c1", ts: "02:00" });
    expect(targetOf(ITEMS[4].where[0])).toEqual({ kind: "document", id: "dq", start: 10, end: 20 });
    expect(targetOf(ITEMS[5].where[0])).toEqual({ kind: "screen", screen: "overview" });
    expect(targetOf(ITEMS[7].where[0])).toEqual({ kind: "screen", screen: "overview" });
    expect(targetOf({ label: "Re-reading" })).toBeNull();
    expect(targetOf(undefined)).toBeNull();
  });
  it("words the small print", () => {
    expect(metaLine(ITEMS[0])).toBe("Hazel Birchfield · due 2026-03-03 · overdue · since 2026-03-09");
  });
});

describe("the claim tag (cg364)", () => {
  it("says which AI app is on an open item, in plain words", () => {
    expect(claimText(item({ claimed_by: { app: "Alder Desk", since: "2026-03-02T10:00:00Z", you: false } }))).toBe("Alder Desk is on this");
  });
  it("says nothing without a claim, for a marked item, or for a blank app", () => {
    expect(claimText(item({}))).toBe("");
    expect(claimText(item({ claimed_by: null }))).toBe("");
    expect(claimText(item({ state: "done", claimed_by: { app: "Alder Desk", since: "2026-03-02T10:00:00Z", you: false } }))).toBe("");
    expect(claimText(item({ claimed_by: { app: "  ", since: "2026-03-02T10:00:00Z", you: true } }))).toBe("");
  });
});

describe("empty state", () => {
  const v = (items: Finding[], skipped: string[] = []): FindingsView => ({ items, skipped, counts: { open: 0, done: 0, dismissed: 0, by_kind: {} }, line: "", as_of: "" });
  it("says so in plain words, and names a source it could not read", () => {
    expect(emptyText(v([]), NO_FILTER)).toMatch(/^Nothing to look at yet\./);
    expect(emptyText(v([], ["requests"]), NO_FILTER)).toContain("Could not read: requests");
  });
  it("says when a filter hides everything, or when everything is marked", () => {
    expect(emptyText(v(ITEMS), { ...NO_FILTER, kind: "action_open" })).toBe("Nothing matches that filter.");
    expect(emptyText(v([item({ state: "done" })]), NO_FILTER)).toMatch(/^Nothing left to look at/);
  });
});

describe("the store: marks", () => {
  const view = (items: Finding[]): FindingsView => ({ items, skipped: [], counts: { open: 0, done: 0, dismissed: 0, by_kind: {} }, line: "", as_of: "" });
  beforeEach(() => {
    calls.length = 0;
    findingsStore.view = null;
    findingsStore.status = "idle";
  });
  it("loads every state in one read", async () => {
    reply = () => view(ITEMS);
    await findingsStore.load();
    expect(calls[0].path).toBe("/api/v1/findings?state=all");
    expect(findingsStore.items.length).toBe(ITEMS.length);
  });
  it("marks at once, writes one record, then reads again", async () => {
    let state: Finding[] = ITEMS;
    reply = (path, body) => {
      if (path.endsWith("/mark")) {
        const b = body as { id: string; state: Finding["state"] };
        state = withState(state, b.id, b.state);
        return { id: b.id, state: b.state };
      }
      return view(state);
    };
    await findingsStore.load();
    expect(await findingsStore.mark("q1", "dismissed")).toBe(true);
    expect(calls.filter((c) => c.path.endsWith("/mark"))).toEqual([{ path: "/api/v1/findings/mark", body: { id: "q1", state: "dismissed" } }]);
    expect(findingsStore.items.find((i) => i.id === "q1")!.state).toBe("dismissed");
    expect(await findingsStore.mark("q1", "open")).toBe(true);
    expect(findingsStore.items.find((i) => i.id === "q1")!.state).toBe("open");
  });
  it("puts the item back and says so when the write fails", async () => {
    reply = (path) => {
      if (path.endsWith("/mark")) throw new Error("That is not on the list any more.");
      return view(ITEMS);
    };
    await findingsStore.load();
    expect(await findingsStore.mark("a1", "done")).toBe(false);
    expect(findingsStore.items.find((i) => i.id === "a1")!.state).toBe("open");
    expect(findingsStore.error).toBe("That is not on the list any more.");
  });
});

describe("the place", () => {
  it("opens on the list; Links and History stay as tabs after it", () => {
    const f = PLACES.find((p) => p.id === "findings")!;
    expect(f.tabs.map((t) => t.screen)).toEqual(["findings", "graph", "activity"]);
    expect(placeTarget(f, {})).toBe("findings");
    expect(placeOf("findings")!.id).toBe("findings");
    expect(screenTitle("findings")).toBe("Findings");
    expect(screenTitle("graph")).toBe("Findings › Links");
  });
});
