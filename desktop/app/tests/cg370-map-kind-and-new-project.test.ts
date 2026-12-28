// cg370: on the project map, choosing "Add a kind…" opened its field in a strip at the top of the page
// while the list went on reading "Add a kind…": nothing seemed to happen. And a project could not be
// made from the map, so it could not be named, given a kind and linked in one step.
// These read the screen's source (the screen is only drawn on the server in tests: no clicks).
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";

const s = readFileSync(new URL("../src/screens/Projects.svelte", import.meta.url), "utf8");

describe("cg370 a new kind is typed where it was asked for", () => {
  it("the field is drawn under the side panel's list and under the row's list, nowhere else", () => {
    const side = s.indexOf('data-testid="side-kind"');
    const sideField = s.indexOf('{#if adder?.where === "side" && adder.name === sel.name}{@render kindAdder()}{/if}');
    expect(side).toBeGreaterThan(0);
    expect(sideField).toBeGreaterThan(side);
    expect(sideField - side).toBeLessThan(600);
    expect(s).toContain('{#if adder?.where === "list" && adder.name === p.name}{@render kindAdder()}{/if}');
    expect(s.match(/\{@render kindAdder\(\)\}/g)?.length).toBe(2);
    expect(s).not.toContain("New kind for {adder.name}\n");
  });
  it("the list goes back to the project's kind and the field takes the cursor", () => {
    expect(s).toContain('if (el) el.value = p.kind ?? "";');
    expect(s).toMatch(/data-testid="kind-new"/);
    expect(s).toMatch(/aria-label="New kind for \{adder\.name\}" use:focusOnMount/);
  });
});

describe("cg370 a project is made from the map", () => {
  it("the form asks for a name, a kind and a link, and offers one-way first", () => {
    for (const id of ["map-maker", "maker-name", "maker-kind", "maker-link", "maker-direction"]) expect(s).toContain(`data-testid="${id}"`);
    expect(s.indexOf('<option value="reads">')).toBeLessThan(s.indexOf('<option value="both">Both read each other'));
    expect(s).toContain('direction: "reads"');
  });
  it("creates, then sets the kind, then links the NEW project to the chosen one, and says what did not save", () => {
    const body = s.slice(s.indexOf("async function saveMaker()"), s.indexOf("{#snippet kindAdder()}"));
    const order = ["memory.createProject({ name })", "await M.load()", "M.setFacts(name, { kind: m.kind })", "M.link(name, m.linkTo, true, m.direction)"];
    let at = -1;
    for (const step of order) {
      const i = body.indexOf(step);
      expect(i, step).toBeGreaterThan(at);
      at = i;
    }
    expect(body).toContain("could not be saved");
    expect(body).not.toContain("switchMemory");          // making a project does not leave the one that is open
  });
  it("a walled project is never offered as the link", () => {
    expect(s).toContain("{#each all.filter((o) => !isWalled(o)) as o (o.name)}");
  });
});
