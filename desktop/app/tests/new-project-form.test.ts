// cg149 — the New project form: what it sends, how it reads the answer, and that the fixed-schema
// picker is tucked under Advanced with the universal default. Invented names only.
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it } from "vitest";
import { setTransport, type Transport } from "../src/lib/transport";
import { memory } from "../src/lib/stores/memory.svelte";
import {
  ABOUT_MAX, buildCreateBody, cleanLine, emptyForm, hasDetails, nameProblem, parseAlso, warningLines,
} from "../src/lib/newProject";

const form = readFileSync(new URL("../src/components/NewProjectForm.svelte", import.meta.url), "utf8");
const details = readFileSync(new URL("../src/components/ProjectDetails.svelte", import.meta.url), "utf8");
const settings = readFileSync(new URL("../src/screens/Settings.svelte", import.meta.url), "utf8");

const calls: { cmd: string; args?: Record<string, unknown> }[] = [];
function fake(h: (path: string, body?: Record<string, unknown>) => unknown): Transport {
  return {
    kind: "mock",
    async invoke<T>(cmd: string, args?: Record<string, unknown>) {
      calls.push({ cmd, args });
      const a = (args ?? {}) as { path?: string; body?: Record<string, unknown> };
      return (await h(a.path ?? "", a.body)) as T;
    },
    listen() {},
    onDragDrop() {},
  };
}
beforeEach(() => { calls.length = 0; });

describe("plain create", () => {
  it("sends only the name, with the default universal schema left to the engine", () => {
    const f = emptyForm();
    f.name = "  atlas ";
    const b = buildCreateBody(f);
    expect(b).toEqual({ name: "atlas" });
    expect(hasDetails(b)).toBe(false);
  });
  it("still validates the name before asking the engine", () => {
    expect(nameProblem("   ")).toBe("Name the project first.");
    expect(nameProblem("atlas")).toBeNull();
  });
});

describe("with details", () => {
  it("sends about, companies, links and the fiscal-year start in one body", () => {
    const f = emptyForm();
    f.name = "atlas";
    f.about = "  Buy-side diligence\non a regional logistics company ";
    f.companies = [{ name: "Harbor Foods", also: "HF, Project Kestrel, hf" }, { name: " ", also: "x" }];
    f.links = ["base"];
    f.fiscalStart = 4;
    const b = buildCreateBody(f);
    expect(b.about).toBe("Buy-side diligence on a regional logistics company");
    expect(b.companies).toEqual([{ name: "Harbor Foods", also_called: ["HF", "Project Kestrel"] }]);
    expect(b.links).toEqual(["base"]);
    expect(b.fiscal_year_start).toBe(4);
    expect(hasDetails(b)).toBe(true);
  });
  it("caps and cleans the about line", () => {
    expect(cleanLine("a\u0000b‮c" + "x".repeat(500)).length).toBeLessThanOrEqual(ABOUT_MAX);
    expect(cleanLine("a\u0000b‮c")).toBe("a b c");
    expect(parseAlso("A, ,a,B")).toEqual(["A", "B"]);
  });
  it("posts one request to the create route and reads back warnings", async () => {
    setTransport(fake((path) => {
      if (path === "/api/v1/profiles") return { created: "atlas", warnings: [{ field: "links", message: "Could not link to 'ghost': no such project." }] };
      return { active: "base", profiles: [] };
    }));
    const f = emptyForm();
    f.name = "atlas"; f.links = ["ghost"];
    const res = await memory.createProject(buildCreateBody(f));
    expect(res.error).toBeNull();
    expect(res.warnings).toEqual(["Could not link to 'ghost': no such project."]);
    const post = calls.find((c) => (c.args as { path?: string }).path === "/api/v1/profiles" && (c.args as { body?: unknown }).body);
    expect((post!.args as { body: Record<string, unknown> }).body).toEqual({ name: "atlas", links: ["ghost"] });
  });
  it("reports a refused create as an error and no warnings", async () => {
    setTransport(fake(() => { throw new Error('400: {"error":"a project named \'atlas\' already exists"}'); }));
    const f = emptyForm(); f.name = "atlas";
    const res = await memory.createProject(buildCreateBody(f));
    expect(res.error).toContain("already exists");
    expect(res.warnings).toEqual([]);
  });
  it("reads no warnings from a plain answer", () => {
    expect(warningLines({ created: "x" })).toEqual([]);
  });
});

describe("no schema choice in the form (cg151)", () => {
  it("never sends a template: new projects use the default schema", () => {
    const f = emptyForm();
    f.name = "atlas";
    expect("schema" in f).toBe(false);
    expect(Object.keys(buildCreateBody(f))).toEqual(["name"]);
  });
  it("has no fixed-schema block, schema radio group or schema loading", () => {
    expect(form).not.toContain("Advanced: use a fixed schema instead");
    expect(form).not.toContain('class="adv"');
    expect(form).not.toContain("role=\"radiogroup\"");
    expect(form).not.toContain("DEFAULT_SCHEMA");
    expect(form).not.toContain("loadTemplates");
  });
  it("the schema editor stays reachable from Settings → Advanced", () => {
    expect(settings).toContain('id: "advanced", label: "Advanced"');
  });
  it("no longer shows the schema grid or its no-description warning in Settings itself", () => {
    expect(settings).toContain("<NewProjectForm />");
    expect(settings).not.toContain("Types have no descriptions yet");
    expect(settings).not.toContain("shape-label");
  });
});

describe("the form text and access", () => {
  it("asks the questions in order, in plain words, with labels tied to inputs", () => {
    const order = ["Name", "What is this project about?", "Main companies and their other names", "Link to existing projects", "Fiscal year starts in", "Next: drop a folder on the window, or press Import."];
    let at = -1;
    for (const t of order) {
      const i = form.indexOf(t);
      expect(i, t).toBeGreaterThan(at);
      at = i;
    }
    expect(form).toContain("<label class=\"field\">");
    expect(form).toContain('role="alert"');
  });
  it("says truthfully what a link does", () => {
    expect(form).toContain("read-only");
    expect(form).toContain("says which project it came from");
  });
  it("keeps about and links editable after creation", () => {
    expect(settings).toContain("<ProjectDetails />");
    expect(details).toContain("projectCard.setAbout(");
    // cg331: linked projects are listed once, in the project panel (cg344: linking itself moved to the project map)
    expect(details).not.toContain("Linked projects");
    expect(readFileSync(new URL("../src/components/ProjectPanel.svelte", import.meta.url), "utf8")).toContain("Link projects on the map");
  });
});
