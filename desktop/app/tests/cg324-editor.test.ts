// cg324 — the editors' logic: each element, paste as plain text, a citation, Save, Cancel, Undo of the last save, the form edits.
import { describe, expect, it } from "vitest";
import { Draft } from "../src/lib/stores/draft.svelte";
import * as W from "../src/lib/workspace";
import { citeFromPassage, quoteOf } from "../src/lib/citePick";

const cite = { doc_id: "d1", quote: "revenue grew" };
describe("the written-section editor", () => {
  it("adds each element, moves and removes it", () => {
    let d = W.emptyText();
    for (const k of ["h", "p", "ul", "ol", "table"] as W.ElKind[]) d = W.addEl(d, k)!;
    expect(d.blocks.map((e) => e.t)).toEqual(["h", "p", "ul", "ol", "table"]);
    expect(W.addEl(d, "table")).toBeNull(); // one table
    d = W.moveEl(d, 1, -1);
    expect(d.blocks[0].t).toBe("p");
    d = W.removeEl(d, 0);
    expect(d.blocks.length).toBe(4);
  });
  it("a paste is plain text: no markup survives, blank lines split paragraphs", () => {
    expect(W.pastePlain("<b>Hi</b> there\r\n\r\nSecond  line")).toEqual(["Hi there", "Second line"]);
    expect(W.pastePlain("")).toEqual([]);
    expect(W.pastePlain("<scr<b>ipt>x</scr</b>ipt>").join("")).not.toMatch(/<\/?script/);
  });
  it("bold, italic and a citation apply to the selected words only", () => {
    let rs = W.reflow([], "Revenue grew in 2024");
    rs = W.toggleMark(rs, 0, 7, "b");
    expect(rs.find((r) => r.b)?.text).toBe("Revenue");
    rs = W.citeRange(rs, 8, 12, cite);
    expect(rs.filter((r) => r.cite).map((r) => r.text)).toEqual(["grew"]);
    expect(W.runsText(rs)).toBe("Revenue grew in 2024");
    rs = W.uncite(rs, rs.findIndex((r) => r.cite));
    expect(rs.some((r) => r.cite)).toBe(false);
    expect(W.runsText(rs)).toBe("Revenue grew in 2024");
  });
  it("typing keeps the marks of the words that did not change", () => {
    let rs = W.toggleMark(W.reflow([], "Hello world"), 0, 5, "b");
    rs = W.reflow(rs, "Hello brave world");
    expect(W.runsText(rs)).toBe("Hello brave world");
    expect(rs[0]).toMatchObject({ b: true });
  });
  it("tells the cap before sending", () => {
    const big: W.TextDoc = { blocks: [{ t: "p", runs: [{ text: "x".repeat(W.CAPS.chars + 1) }] }] };
    expect(W.tooLong(big)).toBeTruthy();
    expect(W.tooLong(W.emptyText())).toBeNull();
  });
  it("makes a citation from a search result: a short quote, a place", () => {
    const c = citeFromPassage({ doc_id: "d9", source: "/x/Deck.pdf", text: "First sentence. ".repeat(40), page: 4, heading_path: "A > Customers" } as never);
    expect(c.doc_id).toBe("d9");
    expect(c.locator).toBe("p. 4, Customers");
    expect(c.quote!.length).toBeLessThanOrEqual(300);
    expect(quoteOf("short")).toBe("short");
  });
});

describe("Save, Cancel and Undo", () => {
  const doc = (t: string): W.TextDoc => ({ blocks: [{ t: "p", runs: [{ text: t }] }] });
  it("Save sends the draft, Cancel puts back what was saved, Undo puts back the one before", async () => {
    const sent: unknown[] = [];
    const d = new Draft<W.TextDoc>(doc("one"), W.cleanDoc, W.tooLong);
    d.doc = doc("two");
    expect(d.dirty).toBe(true);
    d.cancel();
    expect(W.docWords(d.doc)).toContain("one");
    expect(sent.length).toBe(0);
    d.doc = doc("two");
    expect(await d.save(async (v) => void sent.push(v))).toBe(true);
    expect(sent.length).toBe(1);
    expect(d.canUndo).toBe(true);
    expect(await d.undo(async (v) => void sent.push(v))).toBe(true);
    expect(JSON.stringify(sent[1])).toContain("one");
    expect(d.canUndo).toBe(false);
  });
  it("a refusal shows as one sentence and keeps what was typed", async () => {
    const d = new Draft<W.TextDoc>(doc("one"), W.cleanDoc);
    d.doc = doc("two");
    expect(await d.save(async () => { throw new Error("That quote is not in the document."); })).toBe(false);
    expect(d.error).toContain("not in the document");
    expect(JSON.stringify(d.doc)).toContain("two");
    expect(d.canUndo).toBe(false);
  });
  it("a refusal before sending (too long) sends nothing", async () => {
    let n = 0;
    const d = new Draft<W.TextDoc>(W.emptyText(), W.cleanDoc, W.tooLong);
    d.doc = doc("x".repeat(W.CAPS.chars + 5));
    expect(await d.save(async () => void n++)).toBe(false);
    expect(n).toBe(0);
    expect(d.error).toBeTruthy();
  });
});

describe("the diagram form", () => {
  it("adds, renames, connects, moves between lanes and removes", () => {
    let d = W.blankDiagram("swimlane");
    d = W.addNode(d, "Quote", "l1")!;
    d = W.addNode(d, "Approve", "l2")!;
    const [a, b] = d.nodes!.map((n) => n.id);
    d = W.renameNode(d, a, "Quote sent");
    d = W.connect(d, a, b, "then")!;
    expect(d.edges).toEqual([{ from: a, to: b, label: "then" }]);
    d = W.moveToLane(d, a, "l2");
    expect(d.nodes![0].lane).toBe("l2");
    d = W.removeNode(d, b);
    expect(d.edges).toEqual([]);
    expect(d.nodes!.length).toBe(1);
  });
  it("places a matrix item by number, kept between 0 and 1", () => {
    let d = W.addItemTo(W.blankDiagram("matrix"), "Idea", 0.2, 0.9)!;
    d = W.placeItem(d, 0, 4, -2);
    expect(d.items![0]).toMatchObject({ x: 1, y: 0 });
  });
  it("refuses past the caps", () => {
    let d: W.Diagram | null = W.blankDiagram("flow");
    for (let i = 0; i < W.CAPS.nodes; i++) d = W.addNode(d!, `B${i}`);
    expect(W.addNode(d!, "one more")).toBeNull();
  });
  it("outlines a diagram in words", () => {
    const d = W.connect(W.addNode(W.addNode(W.blankDiagram("flow"), "Quote")!, "Invoice")!, "n1", "n2")!;
    expect(W.outline(d)).toMatch(/Quote/);
  });
});

describe("as of and who", () => {
  it("says as of a date and who wrote it", () => {
    expect(W.asOfLine("2026-12-09T10:00:00Z")).toBe("as of 9 Dec 2026");
    expect(W.asOfLine(null)).toBeNull();
    expect(W.byLine("you")).toBeNull();
    expect(W.byLine("Claude")).toMatch(/Claude/);
  });
});
