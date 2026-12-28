import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { APP_VERSION } from "../src/lib/about";
import { FEEDBACK_EMAIL, FEEDBACK_PAGE, feedbackUrl } from "../src/lib/feedback";

const site = JSON.parse(readFileSync(new URL("../../../site/site.config.json", import.meta.url), "utf8"));

describe("send feedback", () => {
  it("opens the website's page with the version and nothing else", () => {
    const u = new URL(feedbackUrl());
    expect(u.protocol).toBe("https:");
    expect([...u.searchParams.entries()]).toEqual([["v", APP_VERSION]]);
  });
  it("the page exists, on the site this repository publishes, with the same address", () => {
    expect(FEEDBACK_PAGE).toBe(`https://${site.domain}/feedback/`);
    expect(readFileSync(new URL("../../../site/src/pages/feedback.astro", import.meta.url), "utf8")).toContain("mailto:");
    expect(site.feedbackEmail).toBe(FEEDBACK_EMAIL);
  });
  it("the Help menu has it, and shows the address when no browser opens", () => {
    const help = readFileSync(new URL("../src/components/tutorial/RailHelp.svelte", import.meta.url), "utf8");
    expect(help).toContain("Send feedback");
    expect(help).toContain("{FEEDBACK_EMAIL}");
  });
});
