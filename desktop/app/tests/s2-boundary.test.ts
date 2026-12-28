// s2 item 2: safety nets. A failure in one part shows a line in its place and never blanks the window;
// "Try again" reads the screen's data again first; a failure straight after a retry is not retried again.
import { describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { render } from "svelte/server";
import GuardFailed from "../src/components/GuardFailed.svelte";
import { RetryGate, retryDraw, SCREEN_RELOAD, reloadScreen, RETRY_WINDOW_MS } from "../src/lib/boundary";
import { SCREENS } from "../src/lib/stores/ui.svelte";

// The server render used by these tests does not run a boundary's failed snippet, so the failed view
// (GuardFailed, what the boundary draws) is rendered directly with an error.
describe("s2 the failed view", () => {
  const props = (gate: RetryGate, float = false) => ({ error: new Error("the Larch row could not be read"), reset: () => {}, label: "The side bar", reload: () => {}, resetKey: "Larch", float, gate }) as never;

  it("first failure: one line with the error and a Try again", () => {
    const { body } = render(GuardFailed, { props: props(new RetryGate()) });
    expect(body).toContain("The side bar could not be drawn.");
    expect(body).toContain("the Larch row could not be read");
    expect(body).toContain("Try again");
    expect(body).toContain('role="alert"');
  });

  it("the same failure straight after a retry: 'still cannot be drawn', the error line, no retry button", () => {
    const gate = new RetryGate();
    gate.retried();
    const { body } = render(GuardFailed, { props: props(gate) });
    expect(body).toContain("still cannot be drawn");
    expect(body).toContain("the Larch row could not be read");
    expect(body).not.toContain("Try again");
  });
});

describe("s2 the shell and every overlay host is behind a Guard", () => {
  const app = readFileSync(new URL("../src/App.svelte", import.meta.url), "utf8");
  for (const name of ["Rail", "TopBar", "PlaceTabs", "CommandPalette", "ImportTray", "ArchiveTray", "FolderImportDialog", "DropOverlay", "HandoffDialog", "RemoveDialog", "TableViewer", "ContextPack", "Toasts", "UpdateNotice", "Moment", "Shortcuts", "FirstBloom", "Tutorial", "SystemPanels"]) {
    it(`<${name} /> is inside a Guard`, () => {
      expect(app).toMatch(new RegExp(`<Guard .*><${name} /></Guard>`));
    });
  }
  it("FactPop, RecordPanel and SchemaSheet are inside a Guard", () => {
    expect(readFileSync(new URL("../src/screens/Overview.svelte", import.meta.url), "utf8")).toMatch(/<Guard .*><FactPop \/><\/Guard>/);
    expect(readFileSync(new URL("../src/screens/Calls.svelte", import.meta.url), "utf8")).toMatch(/<Guard .*><RecordPanel \/><\/Guard>/);
    expect(readFileSync(new URL("../src/screens/Schema.svelte", import.meta.url), "utf8")).toMatch(/<Guard .*><SchemaSheet \/><\/Guard>/);
  });
  it("no bare svelte:boundary is left that only resets", () => {
    for (const f of ["../src/App.svelte", "../src/components/overview/BlockFrame.svelte"]) {
      expect(readFileSync(new URL(f, import.meta.url), "utf8")).not.toContain("<svelte:boundary");
    }
  });
});

describe("s2 Try again reads the data again, once", () => {
  it("every screen the app draws has a reload (or is data-free)", () => {
    const dataFree = ["ask", "settings", "panels"];
    for (const s of SCREENS) if (!dataFree.includes(s)) expect(SCREEN_RELOAD[s], s).toBeTypeOf("function");
  });

  it("reloadScreen calls the screen's reload and never throws", async () => {
    const orig = SCREEN_RELOAD.findings;
    const spy = vi.fn(() => Promise.reject(new Error("still down")));
    SCREEN_RELOAD.findings = spy;
    await expect(reloadScreen("findings")).resolves.toBeUndefined();
    expect(spy).toHaveBeenCalledTimes(1);
    SCREEN_RELOAD.findings = orig;
    await expect(reloadScreen("ask")).resolves.toBeUndefined();
  });

  it("a failure right after a retry is 'still cannot', a later one may be retried again", () => {
    const g = new RetryGate();
    expect(g.recurred(1_000)).toBe(false);
    g.retried(1_000);
    expect(g.recurred(1_500)).toBe(true);
    expect(g.recurred(1_000 + RETRY_WINDOW_MS + 1)).toBe(false);
  });

  it("retryDraw reads the data first, then draws again, even if the read fails", async () => {
    const order: string[] = [];
    const gate = new RetryGate();
    await retryDraw(gate, () => { order.push("reload"); return Promise.reject(new Error("down")); }, () => { order.push(gate.recurred() ? "reset-after-note" : "reset-before-note"); });
    expect(order).toEqual(["reload", "reset-after-note"]);
  });
});

describe("s2 round 2: the floating message and the retry", () => {
  const props = (gate: RetryGate, float: boolean) => ({ error: new Error("the Larch panel could not be read"), reset: () => {}, label: "The shortcuts list", reload: () => {}, resetKey: "Larch", float, gate }) as never;

  it("a floating message has a close button; an in-place one does not", () => {
    expect(render(GuardFailed, { props: props(new RetryGate(), true) }).body).toContain('data-testid="guard-close"');
    expect(render(GuardFailed, { props: props(new RetryGate(), false) }).body).not.toContain("guard-close");
  });

  it("after a failed retry the button is held back for the window, then offered again (no dead end, no loop)", () => {
    const g = new RetryGate();
    expect(g.remaining(5_000)).toBe(0);
    g.retried(1_000);
    expect(g.remaining(1_000)).toBe(RETRY_WINDOW_MS);
    expect(g.remaining(1_000 + RETRY_WINDOW_MS + 1)).toBe(0);
    expect(g.recurred(1_000 + RETRY_WINDOW_MS + 1)).toBe(false); // a later failure is a first failure again
    const gate = new RetryGate();
    gate.retried();
    expect(render(GuardFailed, { props: props(gate, true) }).body).not.toContain("Try again"); // held back at first
  });

  it("the Guard logs the error object (its stack), not only the message", () => {
    const src = readFileSync(new URL("../src/components/Guard.svelte", import.meta.url), "utf8");
    expect(src).toMatch(/console\.error\(`\$\{label\} failed to draw`, e\)/);
  });
});
