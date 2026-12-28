// A call's page leads with "Key takeaways"; a built-in summary's highlights take that place, never twice.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { leadBlock, restBlock, viewEmpty, type SummaryView } from "../src/lib/calllist";

const page = readFileSync("src/components/CallSummary.svelte", "utf8");
const t = (text: string) => ({ text, minute: "00:10", speaker: null });
const view = (over: Partial<SummaryView>): SummaryView =>
  ({ doc_id: "d", kind: "claude", written_by: "w", what: { lines: [], highlights: [] }, context: [], positions: [], decisions: [], action_items: [], open_questions: [], figures: [], topics: [], attendees: [], ...over }) as SummaryView;

describe("Key takeaways", () => {
  it("comes first: after the title and any note, above what happened since and the action items", () => {
    const at = (s: string) => page.indexOf(`data-testid="${s}"`);
    const order = ["summary-what", "summary-note", "summary-partial", "sum-takeaways", "sum-since", "sum-actions", "sum-context"].map(at);
    expect(order.every((n) => n > 0)).toBe(true);
    expect(order).toEqual([...order].sort((a, b) => a - b));
  });
  it("shows the takeaways with their minutes and leaves the context where it was", () => {
    const v = view({ takeaways: [t("Beds move.")], context: [t("Planting.")] });
    expect(leadBlock(v)).toEqual({ title: "Key takeaways", items: [t("Beds move.")], highlights: false });
    expect(restBlock(v)).toEqual({ title: "Context", items: [t("Planting.")] });
  });
  it("is no block and no heading when there are none", () => {
    expect(leadBlock(view({}))).toBeNull();
    expect(leadBlock(view({ takeaways: [], context: [t("Planting.")] }))).toBeNull();
    expect(restBlock(view({}))).toBeNull();
    expect(page).toMatch(/\{#if lead\}/);
  });
  it("moves a built-in summary's highlights to the first place, never showing them twice", () => {
    const v = view({ kind: "rules", takeaways: [], what: { lines: ["T"], highlights: [t("Churn fell.")] } });
    expect(leadBlock(v)).toEqual({ title: "Highlights", items: [t("Churn fell.")], highlights: true });
    expect(restBlock(v)).toBeNull();
  });
  it("leaves an older written summary's highlights where they were", () => {
    const v = view({ what: { lines: [], highlights: [t("Overview line.")] } });
    expect(leadBlock(v)).toBeNull();
    expect(restBlock(v)).toEqual({ title: "Highlights", items: [t("Overview line.")] });
  });
  it("counts as something to show", () => {
    expect(viewEmpty(view({ takeaways: [t("Beds move.")] }))).toBe(false);
  });
});
