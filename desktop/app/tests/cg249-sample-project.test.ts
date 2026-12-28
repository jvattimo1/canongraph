// cg249 — the sample project on the page: offered beside New project while none exists, never offered
// twice, labelled under the Overview's title, and the route it uses is listed for the proxy.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { SAMPLE_NOTE, sampleOffered } from "../src/lib/sampleProject";

const src = (p: string) => readFileSync(join(__dirname, "..", "src", p), "utf8");

describe("the sample project offer", () => {
  it("is offered while no project here is the sample, and only then", () => {
    expect(sampleOffered([])).toBe(true);
    expect(sampleOffered([{}, { sample: false }])).toBe(true);
    expect(sampleOffered([{}, { sample: true }])).toBe(false);
  });
  it("sits on the first-run screen and in Settings, Projects, beside New project", () => {
    expect(src("components/Welcome.svelte")).toContain("<SampleProject />");
    const settings = src("screens/Settings.svelte");
    expect(settings.indexOf("<NewProjectForm />")).toBeGreaterThan(0);
    expect(settings.indexOf("<SampleProject />")).toBeGreaterThan(settings.indexOf("<NewProjectForm />"));
    expect(src("components/SampleProject.svelte")).toContain("Try the sample project");
  });
});

describe("the label", () => {
  it("is the one sentence pair the brief gives, printed under the title and never as HTML", () => {
    expect(SAMPLE_NOTE).toBe(
      "A sample project with invented data. Its facts were prepared in advance; on your own projects they are read from your documents once you switch on Reading.",
    );
    const ov = src("screens/Overview.svelte");
    expect(ov).toContain('data-testid="sample-note"');
    expect(ov.indexOf('data-testid="sample-note"')).toBeGreaterThan(ov.indexOf("<h1>"));
    expect(ov.indexOf('data-testid="sample-note"')).toBeLessThan(ov.indexOf('data-testid="one-line"'));
    expect(src("components/SampleProject.svelte")).not.toContain("{@html");
  });
  it("calls only the listed sample routes", () => {
    const api = src("lib/api.ts");
    expect(api).toContain('"/api/v1/sample"');
    const list = readFileSync(join(__dirname, "..", "..", "src-tauri", "allowed_routes.txt"), "utf8");
    expect(list).toContain("GET /api/v1/sample");
    expect(list).toContain("POST /api/v1/sample");
  });
});

// cg251: the sample's Overview is titled "Sample: Linden" and says plainly that questions and AI opportunities
// are not available there (no model reads the sample), instead of offering them and giving no answer.
describe("the sample's Overview (cg251)", () => {
  const ov = src("screens/Overview.svelte");
  it("is titled Sample: Linden", () => {
    expect(ov).toContain("o?.header.sample ? SAMPLE_TITLE");
  });
  it("shows a plain line instead of a question or the AI opportunities button", () => {
    const q = ov.indexOf('b.kind === "question" && ov.header.sample');
    const qb = ov.indexOf("<QuestionBlock");
    expect(q).toBeGreaterThan(0);
    expect(q).toBeLessThan(qb);
    const ai = ov.indexOf('b.key === "ai" && ov.header.sample');
    expect(ai).toBeGreaterThan(0);
    expect(ai).toBeLessThan(ov.indexOf('data-testid="ai-cta"'));
    expect(ov.split('data-testid="sample-no-ai"').length - 1).toBe(2);
  });
});
