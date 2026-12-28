// cg270 — review of the system pages: a retired or planned system's row opens its page (invented names).
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { pageForSystem, type PageRow } from "../src/lib/pages";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");

describe("the closed line of the Technology tab", () => {
  const group = src("components/overview/ClosedGroup.svelte");
  const screen = src("screens/Overview.svelte");
  it("a retired or planned system's name is a button that opens its page, never HTML", () => {
    expect(group).toMatch(/canOpen\?: \(rowId: string\) => boolean/);
    expect(group).toMatch(/onopen && canOpen\?\.\(x\.id\)/);
    expect(group).toMatch(/data-testid="open-page"/);
    expect(group).not.toMatch(/\{@html/);
  });
  it("the Technology tab passes the closed systems' pages, found by name as the in-use rows", () => {
    expect(screen).toMatch(/<ClosedGroup kind="systems" items=\{ov\.technology_closed\} canOpen=\{\(id\) => closedSystemPage\(id\) !== null\}/);
    expect(screen).toMatch(/technology_closed\?\.find\(\(x\) => x\.id === rowId\)/);
    const rows: PageRow[] = [{ id: "system:elmfield-wiki", kind: "system", title: "Elmfield Wiki", facts: 2, documents: 1, questions: 0 }];
    expect(pageForSystem("Elmfield Wiki", rows)?.id).toBe("system:elmfield-wiki");
  });
});
