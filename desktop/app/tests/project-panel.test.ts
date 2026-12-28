// Settings → This project: reading sets the kind of project, the person can change it any time, and
// other memories can be linked so every question here checks them (canongraph/cards.py).
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const panel = readFileSync(new URL("../src/components/ProjectPanel.svelte", import.meta.url), "utf8");
const settings = readFileSync(new URL("../src/screens/Settings.svelte", import.meta.url), "utf8");
const api = readFileSync(new URL("../src/lib/api.ts", import.meta.url), "utf8");

describe("project panel", () => {
  it("sits in Settings → Project, under the project details", () => {
    expect(settings).toMatch(/<ProjectDetails \/>\s*<ProjectPanel \/>/);
  });
  it("lets the person set the kind, hand it back to reading, and link projects", () => {
    expect(panel).toContain("projectCard.setKind(v || null)");
    expect(panel).toContain("projectCard.setKind(null)");
    // cg344: linking moved to the project map; the panel lists what is linked and points there
    expect(panel).not.toContain("projectCard.link(");
    expect(panel).toContain("Link projects on the map");
    expect(panel).toContain("set by reading");
  });
  it("lets the person say which other projects this one may use, linked only by default", () => {
    expect(panel).toContain("projectCard.setShare(v)");
    expect(panel).toContain('pc.share ?? "linked"');
    expect(panel).toContain("keep this one separate");
    expect(api).toContain("setShare: (share: ProjectShare)");
  });
  it("talks to the card route", () => {
    expect(api).toContain('"/api/v1/reading/card"');
  });
});
