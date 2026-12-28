// p1 - "Remove" on a kind word (Projects) asks once before it removes anything.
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

describe("Remove a kind word", () => {
  it("clicking opens the question and removes nothing", () => {
    const { ask, remove } = make();
    ask.open("Sorrel", "Remove word", opener, "Sorrel");
    expect(ask.state).toEqual({ what: "Sorrel", verb: "Remove word", key: "Sorrel" });
    expect(remove).not.toHaveBeenCalled();
  });
  it("confirm removes once, by id, even when clicked twice, then returns focus", async () => {
    const { ask, remove, restore } = make();
    ask.open("Sorrel", "Remove word", opener, "Sorrel");
    await Promise.all([ask.confirm(), ask.confirm()]);
    expect(remove).toHaveBeenCalledTimes(1);
    expect(remove).toHaveBeenCalledWith("Sorrel", "Sorrel");
    expect(ask.state).toBeNull();
    expect(restore).toHaveBeenCalledWith(opener);
  });
  it("Cancel removes nothing and returns focus", () => {
    const { ask, remove, restore } = make();
    ask.open("Sorrel", "Remove word", opener, "Sorrel");
    ask.cancel();
    expect(remove).not.toHaveBeenCalled();
    expect(ask.state).toBeNull();
    expect(restore).toHaveBeenCalledWith(opener);
  });
  it("Escape removes nothing and returns focus; other keys do nothing", () => {
    const { ask, remove, restore } = make();
    ask.open("Sorrel", "Remove word", opener, "Sorrel");
    expect(ask.onKey("a")).toBe(false);
    expect(ask.state).not.toBeNull();
    expect(ask.onKey("Escape")).toBe(true);
    expect(remove).not.toHaveBeenCalled();
    expect(restore).toHaveBeenCalledWith(opener);
  });
  it("names the word in plain words, with the verb on the button and Cancel first", () => {
    const { body } = render(RemoveAskBar, { props: { question: RemoveAsk.question("word", "Sorrel"), verb: "Remove word", onconfirm() {}, oncancel() {}, testid: "remove-kind-ask" } });
    expect(body).toContain("Remove the word \u201CSorrel\u201D?");
    expect(body).toContain('role="alertdialog"');
    expect(body.indexOf(">Cancel<")).toBeLessThan(body.indexOf(">Remove word<"));
  });
  it("the bar focuses Cancel on open and Escape cancels", () => {
    const s = src("components/RemoveAskBar.svelte");
    expect(s).toMatch(/onMount\(\(\) => cancelBtn\?\.focus\(\)\)/);
    expect(s).toMatch(/e\.key === "Escape"[\s\S]*oncancel\(\)/);
  });
  it("the Projects button only opens the question; the engine call is reached only through confirm", () => {
    const s = src("screens/Projects.svelte");
    expect(s).toMatch(/data-testid="remove-kind"[^\n]*onclick=\{\(e\) => kindAsk\.open\(k, "Remove word", e\.currentTarget\)\}/);
    expect(s).not.toMatch(/onclick=\{\(\) => void M\.removeKind/);
    expect(s).toMatch(/remove: \(word\) => M\.removeKind\(word\)/);
  });
});
