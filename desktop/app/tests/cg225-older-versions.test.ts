// cg225 — the Overview says when an older version holds figures its latest version does not: a
// closed line under Key documents and the pairs with a count, never a figure (invented names).
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import * as MOCK from "../src/mocks/overview";
import { olderVersionRow, olderVersionsLine, type OlderVersion } from "../src/lib/overview";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
const v = (facts: number, n = 1): OlderVersion => ({ document: `Larch plan v${n}.xlsx`, latest: `Larch plan v${n + 1}.xlsx`, facts, doc_id: `d${n}`, latest_id: `d${n + 1}` });

describe("older versions", () => {
  it("the line counts the versions and says what the page read", () => {
    expect(olderVersionsLine([v(3)])).toBe("1 older version holds figures its latest version does not: this page reads the latest only");
    expect(olderVersionsLine([v(3), v(1, 4)])).toBe("2 older versions hold figures their latest version does not: this page reads the latest only");
  });
  it("a row gives a count with its unit, grouped by thousands, and no figure of the document", () => {
    expect(olderVersionRow(v(1))).toBe("holds 1 figure that");
    expect(olderVersionRow(v(12431))).toBe("holds 12,431 figures that");
  });
  it("the page shows the line under Key documents only when there is one", () => {
    const ov = src("screens/Overview.svelte");
    expect(ov).toContain("{#if ov.left_out?.older_version_only?.length}<OlderVersions versions={ov.left_out.older_version_only} />{/if}");
    expect(ov.indexOf("<OlderVersions")).toBeGreaterThan(ov.indexOf("<KeyDocs"));
    const c = src("components/overview/OlderVersions.svelte");
    expect(c).toContain('data-testid="older-versions-line"');
    expect(c).toContain("open(v.doc_id)");
    expect(c).toContain("open(v.latest_id)");
    expect(c).not.toContain("{@html");
  });
  it("the mock engine serves one pair on the full project and none on an empty one", () => {
    const full = MOCK.scenarioOverview("full");
    expect(full.left_out?.older_version_only).toHaveLength(1);
    expect(full.left_out?.older_version_only[0]).toMatchObject({ facts: 14 });
    expect(MOCK.scenarioOverview("general").left_out?.older_version_only).toEqual([]);
  });
});
