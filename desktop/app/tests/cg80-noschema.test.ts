// cg80 — the person never has to think about a schema: no "Propose schema" step, no Schema rail
// entry / shortcut / palette row (it lives in Settings → Advanced), and an automatically picked
// subject (confirmed_by "policy:…") is shown as such and never asks anything of the person.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { pickedAutomatically } from "../src/lib/subject";
import type { SubjectView } from "../src/lib/types";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");

const view = (o: Partial<SubjectView> = {}): SubjectView => ({
  state: "confirmed",
  subject: { entity_id: "e_nw", name: "Northwind Mobility" },
  forms: [],
  candidates: [],
  alternatives: [],
  weak_links: 0,
  documents: 4,
  confirmed_by: "policy:subject",
  ...o,
});

describe("no schema in the main flow", () => {
  it("the rail, shortcuts, key map and palette no longer list Schema", () => {
    expect(src("components/Rail.svelte")).not.toMatch(/screen: "schema"/);
    expect(src("lib/places.ts")).not.toMatch(/screen: "schema"/); // cg153: the rail's places
    expect(src("components/CommandPalette.svelte")).not.toMatch(/s: "schema"/);
    expect(src("components/Shortcuts.svelte")).not.toMatch(/"Schema"/);
    expect(src("App.svelte")).not.toMatch(/"schema",? ?"7"|: "schema",/);
    expect(src("App.svelte")).toMatch(/ui\.route\.screen === "schema"/);
  });
  it("Library no longer offers Propose schema; onboarding copy never asks for schema work", () => {
    expect(src("screens/Library.svelte")).not.toMatch(/Propose schema|design_corpus/);
    expect(src("components/Welcome.svelte")).not.toMatch(/schema/i);
    expect(src("lib/tutorial/steps.ts")).not.toMatch(/screen: "schema"/);
  });
  it("Settings → Advanced opens the Schema screen", () => {
    const s = src("screens/Settings.svelte");
    expect(s).toMatch(/id: "advanced"/);
    expect(s).toMatch(/section === "advanced"/);
    expect(s).toMatch(/onclick=\{\(\) => ui\.go\("schema"\)\}/);
  });
});

describe("automatically picked subject", () => {
  it("is recognised by confirmed_by, and a person's confirmation is not", () => {
    expect(pickedAutomatically(view())).toBe(true);
    expect(pickedAutomatically(view({ confirmed_by: "person" }))).toBe(false);
    expect(pickedAutomatically(view({ state: "inferred", confirmed_by: undefined }))).toBe(false);
    expect(pickedAutomatically(null)).toBe(false);
  });
  it("the Graph panel says it was picked automatically and keeps Undo", () => {
    const g = src("screens/Graph.svelte");
    expect(g).toMatch(/Picked automatically from the documents/);
    expect(g).not.toMatch(/subjectStore\.edit\(\)/);
    expect(g).toMatch(/Undo<\/button>/);
  });
});
