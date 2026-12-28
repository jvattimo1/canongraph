// cg244: the engine's own model reading is model-agnostic; the page offers the choice, shows the
// disclosure of the selected provider BEFORE it takes effect, and names the provider in its words.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { isReader, summarySource, modelWritesFor } from "../src/lib/recorder";

const read = (p: string) => readFileSync(new URL(p, import.meta.url), "utf8");
const panel = read("../src/components/ReadingPanel.svelte");
const api = read("../src/lib/api.ts");
const summary = read("../src/components/CallSummary.svelte");
const settings = read("../src/components/RecordingSettings.svelte");
const briefing = read("../src/screens/Briefing.svelte");
const allowed = readFileSync(new URL("../../src-tauri/allowed_routes.txt", import.meta.url), "utf8");

describe("the Reading panel's provider picker", () => {
  it("lists the providers with their state and who receives the text", () => {
    expect(panel).toContain('data-testid="reading-providers"');
    expect(panel).toContain("{#each st.providers ?? [] as p (p.id)}");
    for (const w of ["not installed", "not signed in", "no model loaded", "not configured"]) expect(panel).toContain(w);
    expect(panel).toContain("Who receives the text: {p.receiver}");
  });
  it("shows the disclosure of the picked provider before anything is saved, and agreeing sends its version", () => {
    const pick = panel.indexOf("S.picked = st?.provider === p.id ? null : p.id");
    expect(pick).toBeGreaterThan(0);                                   // picking changes no setting
    expect(panel.slice(pick - 200, pick + 80)).not.toContain("save(");
    expect(panel).toContain('data-testid="reading-disclosure"');
    expect(panel).toContain("agreed: disclosureVersion");
    expect(panel).toMatch(/disabled=\{busy \|\| !shown\.ready\}[^>]*onclick=\{\(\) => void agree\(disclosure\.version\)\}/);
  });
  it("says the selected provider's label, not Claude, for the engine's reading", () => {
    expect(panel).toContain("Most calls to {label} in a day");
    expect(panel).toContain("read this project with {shown.label}");
    expect(panel).not.toContain("Read this project with Claude");
  });
  it("sets the command through its own route, one argument a line, and nothing else", () => {
    expect(panel).toContain("reading.setCommand(");
    expect(api).toContain('"/api/v1/reading/command"');
    expect(allowed).toContain("POST /api/v1/reading/command");
    expect(panel).toContain('data-testid="reading-advanced"');
  });
});

describe("the other places that said Claude", () => {
  it("the call summary button, the Calls settings and the Briefing banner use the reader's label", () => {
    expect(summary).toContain("w?.disclosure");
    expect(summary).toContain("agreed: d.version");
    expect(settings).toContain("agreed: pendingDisclosure.version");
    expect(briefing).toContain('{b.header.reader ?? "Claude"} is not checking');
  });
  it("a summary written earlier keeps saying who wrote it", () => {
    expect(summarySource({ engine: "claude", model: "haiku", cost_usd: 0 })).toBe("Written by Claude (haiku)");
    expect(summarySource({ engine: "codex", model: null, cost_usd: 0, provider_label: "Codex" })).toBe("Written by Codex");
    expect(summarySource({ engine: "rules", model: null, cost_usd: 0 })).toBe("Written by plain rules, on this Mac");
  });
  it("any chosen provider, not only Claude, means a model writes", () => {
    expect(isReader("codex")).toBe(true);
    expect(isReader("rules")).toBe(false);
    const s = { writer: { provider: "codex" }, memory: { no_model: false } } as never;
    expect(modelWritesFor(s, null)).toBe(true);
  });

});
