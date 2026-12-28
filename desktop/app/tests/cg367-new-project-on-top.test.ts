// cg367: the New project form sat under every other panel of Settings > Project; the person who owns
// the app had to scroll to find it. It opens at the top of the page, from a button there, from the
// project menu and from the project map.
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");

describe("cg367 New project is at the top", () => {
  const settings = src("screens/Settings.svelte");
  it("the button sits in the page's title row and the form opens above every panel", () => {
    const title = settings.indexOf("<h1>Project</h1>");
    const button = settings.indexOf('data-testid="new-project"');
    const form = settings.indexOf("<NewProjectForm />");
    expect(title).toBeGreaterThan(0);
    expect(button).toBeGreaterThan(title);
    expect(form).toBeGreaterThan(button);
    for (const below of ["<ProjectDetails />", "<ProjectPanel />", "<h2>All projects</h2>", "<h2>Import a project</h2>"]) {
      expect(settings.indexOf(below)).toBeGreaterThan(form);
    }
    expect(settings.match(/<NewProjectForm \/>/g)?.length).toBe(1);
    expect(settings).toContain("{#if ui.newProject}");
  });
  it("the project menu and the map open the form itself, not just the page", () => {
    expect(src("components/TopBar.svelte")).toContain("ui.startNewProject()");
    // cg370: the map has its own short form (name, kind, link), so a project is made without leaving it
    expect(src("screens/Projects.svelte")).toContain('data-testid="map-new-project"');
  });
  it("startNewProject opens the form and goes to the page", async () => {
    const { ui } = await import("../src/lib/stores/ui.svelte");
    ui.newProject = false;
    ui.startNewProject();
    expect(ui.newProject).toBe(true);
    expect(ui.route.screen).toBe("settings");
  });
});
