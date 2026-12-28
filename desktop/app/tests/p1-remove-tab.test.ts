// p1 - "Remove this tab" (Overview) asks once before it removes anything.
import { readFileSync } from "node:fs";
import { describe, expect, it, vi } from "vitest";
import { render } from "svelte/server";
import { RemoveAsk } from "../src/lib/removeAsk.svelte";
import RemoveAskBar from "../src/components/RemoveAskBar.svelte";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
const opener = { isConnected: true } as unknown as HTMLElement;

function make() {
  const remove = vi.fn();
  const restore = vi.fn();
  const ask = new RemoveAsk({ remove, restoreFocus: restore });
  return { ask, remove, restore };
}

describe("Remove this tab", () => {
  it("clicking opens the question and removes nothing", () => {
    const { ask, remove } = make();
    ask.open("Larch notes", "Remove tab", opener, "tab-1");
    expect(ask.state).toEqual({ what: "Larch notes", verb: "Remove tab", key: "tab-1" });
    expect(remove).not.toHaveBeenCalled();
  });
  it("confirm removes once, by id, even when clicked twice, then returns focus", async () => {
    const { ask, remove, restore } = make();
    ask.open("Larch notes", "Remove tab", opener, "tab-1");
    await Promise.all([ask.confirm(), ask.confirm()]);
    expect(remove).toHaveBeenCalledTimes(1);
    expect(remove).toHaveBeenCalledWith("tab-1", "Larch notes");
    expect(ask.state).toBeNull();
    expect(restore).toHaveBeenCalledWith(opener);
  });
  it("Cancel removes nothing and returns focus", () => {
    const { ask, remove, restore } = make();
    ask.open("Larch notes", "Remove tab", opener, "tab-1");
    ask.cancel();
    expect(remove).not.toHaveBeenCalled();
    expect(ask.state).toBeNull();
    expect(restore).toHaveBeenCalledWith(opener);
  });
  it("Escape removes nothing and returns focus; other keys do nothing", () => {
    const { ask, remove, restore } = make();
    ask.open("Larch notes", "Remove tab", opener, "tab-1");
    expect(ask.onKey("a")).toBe(false);
    expect(ask.state).not.toBeNull();
    expect(ask.onKey("Escape")).toBe(true);
    expect(remove).not.toHaveBeenCalled();
    expect(restore).toHaveBeenCalledWith(opener);
  });
  it("names the tab in plain words, with the verb on the button and Cancel first", () => {
    const { body } = render(RemoveAskBar, { props: { question: RemoveAsk.question("tab", "Larch notes"), verb: "Remove tab", onconfirm() {}, oncancel() {}, testid: "remove-tab-ask" } });
    expect(body).toContain("Remove the tab \u201CLarch notes\u201D?");
    expect(body).toContain('role="alertdialog"');
    expect(body.indexOf(">Cancel<")).toBeLessThan(body.indexOf(">Remove tab<"));
  });
  it("the bar focuses Cancel on open and Escape cancels", () => {
    const s = src("components/RemoveAskBar.svelte");
    expect(s).toMatch(/onMount\(\(\) => cancelBtn\?\.focus\(\)\)/);
    expect(s).toMatch(/e\.key === "Escape"[\s\S]*oncancel\(\)/);
  });
  it("the Overview button only opens the question; the store removal is reached only through confirm", () => {
    const s = src("screens/Overview.svelte");
    expect(s).toMatch(/data-testid="remove-tab" onclick=\{\(e\) => tabAsk\.open\(tab\.title, "Remove tab"/);
    expect(s).not.toMatch(/onclick=\{\(\) => S\.removeTab/);
    expect(s).toMatch(/remove: \(id\) => S\.removeTab\(id\)/);
  });
});
