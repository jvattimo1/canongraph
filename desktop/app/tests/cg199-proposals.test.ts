// cg199 — the approval card for what an AI app proposes to the Overview ("Larch", invented): the words
// per type, the old and the new text of a note one above the other, and the "no longer applies" state.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import * as MOCK from "../src/mocks/overview";
import { LONG_TEXT, proposalCard, type Proposal } from "../src/lib/overview";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
const base = { id: "pr1", by: "Claude Code", at: null, summary: "why" } as const;
const P = (p: Partial<Proposal> & Pick<Proposal, "op">): Proposal => ({ ...base, ...p });

describe("the approval card says what will change, in plain words", () => {
  it("a new tab names its title and the number of blocks", () => {
    expect(proposalCard(P({ op: { type: "add_tab", title: "IT costs", blocks: [{ kind: "note", text: "a" }, { kind: "question", question: "q" }] } })).headline).toBe("Add a tab “IT costs” with 2 blocks");
    expect(proposalCard(P({ op: { type: "add_tab", title: "IT costs", blocks: [{ kind: "note", text: "a" }] } })).headline).toBe("Add a tab “IT costs” with 1 block");
    expect(proposalCard(P({ op: { type: "add_tab", title: "IT costs" } })).headline).toBe("Add a tab “IT costs”");
  });
  it("a note goes to a named tab, cut at 140 characters", () => {
    const long = "Larch ".repeat(40);
    const h = proposalCard(P({ tab_title: "Financials", op: { type: "add_block", tab_id: "financials", block: { kind: "note", text: long } } })).headline;
    expect(h.startsWith("Add a note to Financials: Larch Larch")).toBe(true);
    expect(h.endsWith("…")).toBe(true);
    expect(h.length).toBe("Add a note to Financials: ".length + 141);
  });
  it("a question and a panel block", () => {
    expect(proposalCard(P({ tab_title: "At a glance", op: { type: "add_block", tab_id: "glance", block: { kind: "question", question: "Who signs?" } } })).headline).toBe("Add a question to At a glance: Who signs?");
    expect(proposalCard(P({ tab_title: "Financials", op: { type: "add_block", tab_id: "financials", block: { kind: "panel", panel: "larch-renewals" } } })).headline).toBe("Add the panel “larch-renewals” to Financials");
  });
  it("a rename names the old and the new title", () => {
    expect(proposalCard(P({ tab_title: "Customers and products", op: { type: "rename_tab", tab_id: "customers", title: "Customers" } })).headline).toBe("Rename the tab “Customers and products” to “Customers”");
  });
  it("a date reads like the timeline does", () => {
    expect(proposalCard(P({ op: { type: "add_date", date: "2027-03-31", label: "Closing" } })).headline).toBe("Add 31 Mar 2027 “Closing” to your timeline");
    expect(proposalCard(P({ op: { type: "add_date", date: "2027-03", label: "Closing" } })).headline).toBe("Add Mar 2027 “Closing” to your timeline");
    expect(proposalCard(P({ op: { type: "add_date", date: "2027", label: "Closing" } })).headline).toBe("Add 2027 “Closing” to your timeline");
  });
  it("a note edit carries the old and the new text, one above the other", () => {
    const c = proposalCard(P({ note_title: "Lease", current_text: "ends 2027", op: { type: "edit_note", block_id: "n1", text: "ends 2029" } }));
    expect(c).toEqual({ headline: "Replace the text of the note “Lease”", before: "ends 2027", after: "ends 2029", gone: false });
  });
  it("a proposal whose target has gone says so and offers Dismiss only", () => {
    const gone = P({ applies: false, tab_title: null, op: { type: "add_block", tab_id: "removed", block: { kind: "note", text: "x" } } });
    expect(proposalCard(gone).gone).toBe(true);
    expect(proposalCard({ ...gone, applies: true }).gone).toBe(false);
    const sv = src("screens/Overview.svelte");
    expect(sv).toContain("This no longer applies");
    expect(sv).toMatch(/\{#if !c\.gone\}<button[\s\S]*?>Approve<\/button>\{\/if\}/);
    expect(sv).toContain('c.gone ? "Dismiss" : "Decline"');
  });
  it("a long text is collapsed on the card and every word is set as text", () => {
    const sv = src("screens/Overview.svelte");
    expect(LONG_TEXT).toBeGreaterThan(140);
    expect(sv).toContain("<details");
    expect(sv).not.toContain("{@html");
    expect(sv).not.toContain("innerHTML");
  });
  it("the mock's proposal scenario holds every type and one that no longer applies", () => {
    const m = src("mocks/overview.ts");
    for (const t of ["add_block", "rename_tab", "add_tab", "add_date", "edit_note"]) expect(m).toContain(`type: "${t}"`);
    expect(m.match(/applies: false/g)?.length).toBe(1);
    expect(MOCK.SCENARIOS).toContain("proposal");
  });

  it("cg202: every word the approval writes is on the card, and the AI's summary is marked as its own", () => {
    const tab = proposalCard(P({ op: { type: "add_tab", title: "IT costs", blocks: [{ kind: "note", title: "Scope", text: "Larch runs two ERPs" }, { kind: "question", question: "Which ERP?" }, { kind: "panel", panel: "larch-renewals" }] } }));
    expect(tab.lines).toEqual([{ k: "Note 1 “Scope”", t: "Larch runs two ERPs" }, { k: "Question 2", t: "Which ERP?" }, { k: "Panel 3", t: "larch-renewals" }]);
    const long = "Larch ".repeat(40).trim();
    const note = proposalCard(P({ tab_title: "Financials", op: { type: "add_block", tab_id: "financials", block: { kind: "note", title: "Check", text: long } } }));
    expect(note.lines).toEqual([{ k: "Note “Check”", t: long }]);
    expect(proposalCard(P({ op: { type: "add_date", date: "2027-03-31", label: "Closing", note: "Signing day" } })).lines).toEqual([{ k: "Note", t: "Signing day" }]);
    const sv = src("screens/Overview.svelte");
    expect(sv).toContain("c.lines ?? []");
    expect(sv).toMatch(/data-testid="proposal-why"><span class="faint">In \{p\.by\}'s words/);
  });
});

// cg309 — the card for a proposal that carries several ops, or one of the newer ops
describe("cg309: the card lists every op in plain words, in order", () => {
  const steps = [{ text: "Hide the tab “Locations”" }, { text: "Move “Timeline” to the top of At a glance" }];
  it("several ops: one line, then each op in the order they are applied", () => {
    const c = proposalCard(P({ op: { type: "hide_tab", tab_id: "locations" }, ops: [{ type: "hide_tab", tab_id: "locations" }, { type: "move_block", block_id: "b:timeline", to: 0 }], steps }));
    expect(c.headline).toBe("Change the page: 2 changes, applied in this order");
    expect(c.steps?.map((s) => s.text)).toEqual(steps.map((s) => s.text));
    expect(c.gone).toBe(false);
  });
  it("one newer op reads as its own words", () => {
    expect(proposalCard(P({ op: { type: "hide_tab", tab_id: "locations" }, steps: [steps[0]] })).headline).toBe("Hide the tab “Locations”");
  });
  it("one older op keeps the old card", () => {
    const c = proposalCard(P({ tab_title: "At a glance", op: { type: "rename_tab", tab_id: "glance", title: "Start" }, ops: [{ type: "rename_tab", tab_id: "glance", title: "Start" }], steps: [{ text: "x" }] }));
    expect(c.headline).toBe("Rename the tab “At a glance” to “Start”");
    expect(c.steps).toBeUndefined();
  });
  it("one that no longer applies still offers Dismiss only", () => {
    expect(proposalCard(P({ applies: false, op: { type: "hide_tab", tab_id: "x" }, ops: [{ type: "hide_tab", tab_id: "x" }, { type: "show_tab", tab_id: "x" }], steps })).gone).toBe(true);
  });
  it("the page lists the steps as text and marks a drafted card", () => {
    const sv = src("screens/Overview.svelte");
    expect(sv).toContain('data-testid="proposal-steps"');
    expect(sv).toContain("Drafted from your request");
    expect(sv).not.toContain("{@html");
  });
});
