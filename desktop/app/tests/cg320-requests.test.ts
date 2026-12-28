// cg320: the Requests tab of the Overview: the header line, the filters, the table, what changed since the previous
// version, and "Copy outstanding as a follow-up". Invented data (plants and trees).
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { render } from "svelte/server";
import { DEFAULT_TAB_DEFS, hasContent, type Overview } from "../src/lib/overview";
import { changeGroups, changeLine, copiedNote, docsLine, filterRows, followUpText, hasChanges, headerLine, ROWS_SHOWN, shortResponse, statusChoices, type RequestRow, type RequestsView } from "../src/lib/requests";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");

const row = (o: Partial<RequestRow> & { ref: string; status: RequestRow["status"] }): RequestRow => ({
  id: `d|t|${o.ref}`, category: "", request: `Provide the ${o.ref} papers for the Alder site`, response: "", note: "", list: "Birch request list.xlsx",
  doc_id: "birch.xlsx", sheet: "Sheet1", row: 2, char_start: 10, char_end: 20, docs: [], docs_more: 0, ...o,
});

const view = (): RequestsView => ({
  v: 1,
  lists: [{ doc_id: "birch.xlsx", name: "Birch request list.xlsx", n: 6, previous: "Birch request list v1.xlsx" }],
  rows: [
    row({ ref: "1.1", status: "outstanding", category: "Infrastructure", request: "Provide the network diagram of the Alder site" }),
    row({ ref: "1.2", status: "answered", category: "Infrastructure", response: "Hosted with two providers in the Larch region." }),
    row({ ref: "1.3", status: "received", category: "Infrastructure", docs: [{ doc_id: "p", name: "1.3_plan.md", why: "file name starts with 1.3" }], docs_more: 2 }),
    row({ ref: "A-1", status: "outstanding", category: "People", request: "Provide the employee headcount by team" }),
    row({ ref: "A-2", status: "not_applicable", category: "People" }),
    row({ ref: "", status: "outstanding", category: "", request: "Send the  signed\n letter" }),
  ],
  counts: { answered: 1, received: 1, outstanding: 3, pointed: 0, not_applicable: 1, total: 6 },
  as_of: "4 Mar 2026",
  categories: ["Infrastructure", "People"],
  changes: [{
    list: "Birch request list.xlsx", doc_id: "birch.xlsx", previous: "Birch request list v1.xlsx", previous_id: "birch1.xlsx",
    counts: { added: 1, removed: 0, newly_answered: 2, response_changed: 0, status_changed: 0 },
    rows: [
      { kind: "added", ref: "A-3", request: "Provide the bonus plan", before: null, after: null, id: "x" },
      { kind: "newly_answered", ref: "1.2", request: "List the hosting providers", before: "Outstanding", after: "Two providers.", id: "y" },
      { kind: "newly_answered", ref: "1.4", request: "Describe the harvest plan", before: "Outstanding", after: "Nightly.", id: "z" },
    ],
  }],
});

describe("the header line", () => {
  it("counts every status and says as of when the list is dated", () => {
    expect(headerLine(view())).toBe("6 requests: 1 answered, 1 document received, 3 outstanding, 1 not applicable · as of 4 Mar 2026");
  });
  it("leaves out as-of when there is no date and counts a pointer only when there is one", () => {
    const v = { ...view(), as_of: null, counts: { ...view().counts, total: 1, pointed: 1 } };
    expect(headerLine(v)).toBe("1 request: 1 answered, 1 document received, 3 outstanding, 1 not applicable, 1 points elsewhere");
  });
});

describe("the filters", () => {
  it("filter by status and by category, together", () => {
    const rows = view().rows;
    expect(filterRows(rows, "outstanding", "all").map((r) => r.ref)).toEqual(["1.1", "A-1", ""]);
    expect(filterRows(rows, "outstanding", "People").map((r) => r.ref)).toEqual(["A-1"]);
    expect(filterRows(rows, "all", "Infrastructure")).toHaveLength(3);
    expect(filterRows(rows, "all", "all")).toHaveLength(6);
  });
  it("the status choices count the rows the category leaves", () => {
    const c = statusChoices(view().rows, "People");
    expect(c.find((x) => x.key === "all")?.count).toBe(2);
    expect(c.find((x) => x.key === "outstanding")?.count).toBe(1);
    expect(c.find((x) => x.key === "received")?.count).toBe(0);
  });
});

describe("the row", () => {
  it("shows a long response in short, cut at a word", () => {
    const long = "The company hosts everything in two regions " + "and keeps nightly copies for thirty days ".repeat(6);
    const s = shortResponse(long, 60);
    expect(s.length).toBeLessThanOrEqual(60);
    expect(s.endsWith("…")).toBe(true);
    expect(shortResponse("  Short \n answer ")).toBe("Short answer");
  });
  it("names the documents and counts the rest", () => {
    expect(docsLine(view().rows[2])).toBe("1.3_plan.md and 2 more");
    expect(docsLine(view().rows[0])).toBe("");
  });
});

describe("what changed since the previous version", () => {
  it("is worded by kind with counts, and groups its rows", () => {
    const c = view().changes[0];
    expect(changeLine(c)).toBe("1 added, 2 newly answered");
    expect(changeGroups(c).map((g) => [g.kind, g.rows.length])).toEqual([["added", 1], ["newly_answered", 2]]);
    expect(hasChanges(c)).toBe(true);
    const none = { ...c, counts: { added: 0, removed: 0, newly_answered: 0, response_changed: 0, status_changed: 0 }, rows: [] };
    expect(changeLine(none)).toBe("No change");
    expect(hasChanges(none)).toBe(false);
  });
});

describe("Copy outstanding as a follow-up", () => {
  it("is plain text grouped by category, the reference and the request on each line", () => {
    expect(followUpText(view())).toBe([
      "Outstanding as of 4 Mar 2026",
      "",
      "Infrastructure",
      "1.1 Provide the network diagram of the Alder site",
      "",
      "People",
      "A-1 Provide the employee headcount by team",
      "",
      "Other",
      "- Send the signed letter",
    ].join("\n"));
  });
  it("uses today when the list has no date, and says when nothing is outstanding", () => {
    const v = { ...view(), as_of: null };
    expect(followUpText(v, new Date("2026-05-06T10:00:00Z")).split("\n")[0]).toBe("Outstanding as of 2026-05-06");
    const done = { ...v, rows: v.rows.filter((r) => r.status !== "outstanding") };
    expect(followUpText(done, new Date("2026-05-06T10:00:00Z"))).toBe("Outstanding as of 2026-05-06\n\nNothing is outstanding.");
  });
  it("a list with no categories has no headings", () => {
    const v = view();
    const flat = { ...v, rows: v.rows.filter((r) => r.status === "outstanding").map((r) => ({ ...r, category: "" })) };
    expect(followUpText(flat).split("\n")).toEqual(["Outstanding as of 4 Mar 2026", "", "1.1 Provide the network diagram of the Alder site", "A-1 Provide the employee headcount by team", "- Send the signed letter"]);
  });
  it("the button copies it to the clipboard, nothing is sent anywhere", () => {
    const c = src("components/overview/Requests.svelte");
    expect(c).toContain("navigator.clipboard.writeText(followUpText(view, new Date(), category))");
    expect(c).not.toMatch(/cg_call|fetch\(|api\./);
    expect(c).not.toContain("{@html");
  });
});

describe("the tab", () => {
  const ov = (requests: RequestsView | null | undefined) => ({ requests }) as unknown as Overview;
  it("is one of the app's tabs, drawn only when the project has a request list", () => {
    expect(DEFAULT_TAB_DEFS.map((t) => t.id)).toContain("requests");
    expect(hasContent("requests", ov(view()), { newSince: false, hasAnalysis: false })).toBe(true);
    expect(hasContent("requests", ov(null), { newSince: false, hasAnalysis: false })).toBe(false);
    expect(hasContent("requests", ov(undefined), { newSince: false, hasAnalysis: false })).toBe(false);
    expect(hasContent("requests", ov({ ...view(), lists: [] }), { newSince: false, hasAnalysis: false })).toBe(false);
  });
  it("the tab asks the engine's own read when it opens, and keeps what it shows when that fails", () => {
    const c = src("components/overview/Requests.svelte");
    expect(c).toContain("requestsApi.get()");
    expect(c).toContain("fresh ?? initial");
    expect(src("lib/requests.ts")).toContain('"/api/v1/requests?limit=2000"');
  });
  it("the page draws the block from the Overview's requests", () => {
    expect(src("screens/Overview.svelte")).toContain('{:else if b.key === "requests" && ov.requests}<Requests view={ov.requests} />');
  });
  it("renders the header, the rows, their status words, the notes, the documents and the changes", async () => {
    const { default: C } = await import("../src/components/overview/Requests.svelte");
    const v = view();
    v.rows[1] = { ...v.rows[1], note: "Marked open in the list, but a response is written" };
    const html = render(C, { props: { view: v } }).body;
    expect(html).toContain("6 requests: 1 answered");
    expect(html).toContain("as of 4 Mar 2026");
    expect(html).toContain("Document received");
    expect(html).toContain("Marked open in the list, but a response is written");
    expect(html).toContain("1.3_plan.md");
    expect(html).toContain("file name starts with 1.3");
    expect(html).toContain("Changed since the previous version");
    expect(html).toContain("1 added, 2 newly answered");
    expect(html).toContain("Copy outstanding as a follow-up");
    expect(html).toContain('data-testid="requests-category"');
    expect((html.match(/data-testid="request-row"/g) ?? []).length).toBe(6);
  });
  it("shows no category filter when there is only one category and no change block without a previous version", async () => {
    const { default: C } = await import("../src/components/overview/Requests.svelte");
    const v = { ...view(), categories: ["Infrastructure"], changes: [] };
    const html = render(C, { props: { view: v } }).body;
    expect(html).not.toContain('data-testid="requests-category"');
    expect(html).not.toContain("Changed since the previous version");
  });
});

// cg322 review: Copy follows the category filter and says what it copied; a long list is drawn in pages
describe("cg322: Copy follows the category filter and says what it copied", () => {
  it("copies only the chosen category's outstanding requests and says so in its heading", () => {
    const t = followUpText(view(), new Date("2026-05-06T10:00:00Z"), "People");
    expect(t.split("\n")).toEqual(["Outstanding as of 4 Mar 2026 (People only)", "", "A-1 Provide the employee headcount by team"]);
  });
  it("the note names the count and what the filter left out", () => {
    expect(copiedNote(view(), "all")).toBe("Copied 3 outstanding requests, every category. Paste it into an e-mail.");
    expect(copiedNote(view(), "People")).toBe("Copied 1 outstanding request in People only; 2 in other categories are not included. Paste it into an e-mail.");
  });
  it("the button copies what the category filter shows and its label says so", () => {
    const c = src("components/overview/Requests.svelte");
    expect(c).toContain("navigator.clipboard.writeText(followUpText(view, new Date(), category))");
    expect(c).toContain("copiedNote(view, category)");
  });
});

describe("cg322: 2,000 rows", () => {
  it("draws the first rows and offers the rest", async () => {
    const { default: C } = await import("../src/components/overview/Requests.svelte");
    const v = view();
    const many = Array.from({ length: 2000 }, (_, i) => row({ ref: `9.${i}`, status: "outstanding", request: "R".repeat(5000) }));
    const html = render(C, { props: { view: { ...v, rows: many, counts: { ...v.counts, total: 2000 } } } }).body;
    expect((html.match(/data-testid="request-row"/g) ?? []).length).toBe(ROWS_SHOWN);
    expect(html).toContain("Show all 2,000");
  });
});
