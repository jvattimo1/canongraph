// cg308 — the summary model is two plain options; a cut summary says so; figures said are a table.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { MODEL_CHOICES, modelChoice } from "../src/lib/recorder";

const settings = readFileSync("src/components/RecordingSettings.svelte", "utf8");

describe("the summary model choice", () => {
  it("is Best (default) and Faster, and a small model reads as Faster", () => {
    expect(MODEL_CHOICES.map((m) => m.label)).toEqual(["Best (default)", "Faster"]);
    expect(modelChoice({ summary_model: "sonnet" })).toBe("best");
    expect(modelChoice({ summary_model: "haiku" })).toBe("faster");
    expect(modelChoice(null)).toBe("best");
  });
  it("is offered on the settings page without a count or a price", () => {
    expect(settings).toContain('data-testid="summary-model"');
    expect(settings).not.toMatch(/summary_budget_usd|daily_limit|toFixed/);
  });
});

import { FIGURE_COLUMNS, figureRow } from "../src/lib/calllist";
const page = readFileSync("src/components/CallSummary.svelte", "utf8");

describe("Figures said", () => {
  it("is a compact table of who, what, value, period, minute", () => {
    expect(FIGURE_COLUMNS).toEqual(["Who", "What", "Value", "Period", "Minute"]);
    expect(figureRow({ who: "Hazel Birchfield", what: "Revenue", number: "2.5 million", period: "fiscal year", minute: "00:10" }))
      .toEqual({ who: "Hazel Birchfield", what: "Revenue", value: "2.5 million", period: "fiscal year", minute: "00:10" });
    expect(figureRow({ who: "", what: "Margin", number: "18%", minute: null }).period).toBe("—");
  });
  it("sits right after the action items and shows the minute as the link to the transcript", () => {
    const at = (t: string) => page.indexOf(`data-testid="${t}"`);
    expect(at("sum-actions")).toBeGreaterThan(0);
    expect(at("sum-figures")).toBeGreaterThan(at("sum-actions"));
    expect(at("sum-figures")).toBeLessThan(at("sum-context"));
    expect(page).toContain("<h3>Figures said</h3>");
    expect(page).toMatch(/<table class="figs">/);
    expect(page).toMatch(/\{@render min\(f\.minute\)\}/);
  });
});

import { cutLine } from "../src/lib/calllist";

describe("a summary that was cut", () => {
  it("says up to which minute it covers and that the rest is being summarised", () => {
    expect(cutLine({ up_to: "2:23:48" }, true)).toBe("This summary covers the call up to 2:23:48. The rest is being summarised.");
  });
  it("says what to do when no model will write it by itself", () => {
    expect(cutLine({ up_to: "2:23:48" }, false)).toBe("This summary covers the call up to 2:23:48. Use Write it again to summarise the whole call.");
    expect(cutLine({ up_to: null }, false)).toMatch(/^This summary covers only part of the call\./);
  });
  it("is no line at all for a summary that is not cut", () => {
    expect(cutLine(null, true)).toBeNull();
    expect(cutLine(undefined, false)).toBeNull();
  });
  it("is the first line of the summary page, above everything else", () => {
    const at = (t: string) => page.indexOf(`data-testid="${t}"`);
    expect(at("summary-cut")).toBeGreaterThan(0);
    expect(at("summary-cut")).toBeLessThan(at("summary-what"));
    expect(page).toMatch(/cutLine\(v\.cut, !!w\?\.will_send/);
  });
});

describe("cg312: Documents say column", () => {
  const f = { who: "Hazel Birchfield", what: "Revenue", number: "2.5 million", period: "FY2025", minute: "00:10" };
  it("is added only when a figure carries what the documents say, marked as the documents'", async () => {
    const { DOCUMENTS_COLUMN, hasDocumentsColumn } = await import("../src/lib/calllist");
    expect(DOCUMENTS_COLUMN).toBe("Documents say");
    expect(hasDocumentsColumn([f])).toBe(false);
    expect(hasDocumentsColumn([f, { ...f, documents_say: { value: "2.4 million", document: "Larch CIM.pdf" } }])).toBe(true);
    expect(figureRow({ ...f, documents_say: { value: "2.4 million", document: "Larch CIM.pdf" } }).documents)
      .toBe("2.4 million (in Larch CIM.pdf)");
    expect("documents" in figureRow(f)).toBe(false);
  });
  it("is drawn in the table after the minute, as text", () => {
    expect(page).toMatch(/hasDocumentsColumn\(v\.figures\)/);
    expect(page).toContain('data-testid="documents-say"');
    expect(page).not.toMatch(/\{@html/);
  });
});

describe("cg312: the new wording of the summary disclosure is shown once", () => {
  const n = { provider: "claude-code", label: "Claude Code", receiver: "Anthropic", text: "t", version: "call-summary-2" };
  it("shows only while a model writes and nothing else waits on the person", async () => {
    const { showContextNotice } = await import("../src/lib/recorder");
    expect(showContextNotice({ will_send: true, choose: false, context_notice: n }, false)).toBe(true);
    expect(showContextNotice({ will_send: true, choose: false, context_notice: null }, false)).toBe(false);
    expect(showContextNotice({ will_send: true, choose: true, context_notice: n }, false)).toBe(false);
    expect(showContextNotice({ will_send: false, choose: false, context_notice: n }, false)).toBe(false);
    expect(showContextNotice({ will_send: true, choose: false, context_notice: n }, true)).toBe(false);
    expect(showContextNotice(null, false)).toBe(false);
  });
  it("offers Continue (agrees to the new version) and Use built-in instead, as text", () => {
    expect(page).toContain('data-testid="summary-context-notice"');
    expect(page).toMatch(/saveSettings\(\{ summary_writer: d\.provider, agreed: d\.version \}\)/);
    expect(page).toContain('data-testid="summary-context-continue"');
    expect(page).toContain('data-testid="summary-context-builtin"');
    expect(page).toContain("without the project's names");
  });
});
