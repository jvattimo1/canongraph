// The first-launch notice for the anonymous "app opened" count: shown once in a build with a real
// key, never in a build without one, its switch is the Settings switch, "Got it" is remembered by
// the shell. Invented data only.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { render } from "svelte/server";
import { setTransport, type Transport } from "../src/lib/transport";
import { LEAD, NOTICE_DONE, NOTICE_NO_DATA, SENT_SENTENCE, SWITCH_LABEL, type UsageStatus } from "../src/lib/usageCount";
import { UsageNotice, usageNotice } from "../src/lib/stores/usageNotice.svelte";
import Notice from "../src/components/UsageNotice.svelte";
import Panel from "../src/components/UsagePanel.svelte";

/** A stand-in for the shell: the state it keeps in its own support folder, plus a call log. */
function shell(start: Partial<UsageStatus> = {}) {
  const st: UsageStatus = { enabled: true, configured: true, notice_seen: false, ...start };
  const calls: string[] = [];
  const t = {
    kind: "mock",
    invoke: async (cmd: string, args?: Record<string, unknown>) => {
      calls.push(cmd);
      if (cmd === "cg_usage_set") st.enabled = !!args?.enabled;
      if (cmd === "cg_usage_notice_done") st.notice_seen = true;
      return { ...st } as never;
    },
    listen() {},
    onDragDrop() {},
  } as unknown as Transport;
  setTransport(t);
  return { st, calls };
}

describe("the first-launch usage notice", () => {
  it("is shown on a first launch of a build with a real key, with the switch on", async () => {
    shell();
    const n = new UsageNotice();
    expect(n.visible).toBe(false); // nothing before the shell has answered
    await n.load();
    expect(n.visible).toBe(true);
    expect(n.enabled).toBe(true);
  });

  it("is hidden in a build with the placeholder key", async () => {
    shell({ configured: false });
    const n = new UsageNotice();
    await n.load();
    expect(n.visible).toBe(false);
  });

  it("is hidden when the shell cannot be asked", async () => {
    setTransport({ kind: "mock", invoke: async () => { throw "no shell"; }, listen() {}, onDragDrop() {} } as unknown as Transport);
    const n = new UsageNotice();
    await n.load();
    expect(n.visible).toBe(false);
  });

  it("is shown once to an install that ran an earlier build, then never again", async () => {
    const sh = shell(); // an old state file reads as notice_seen:false
    const first = new UsageNotice();
    await first.load();
    expect(first.visible).toBe(true);
    await first.dismiss();
    expect(first.visible).toBe(false);
    expect(sh.st.notice_seen).toBe(true);
    const later = new UsageNotice(); // a later launch or update: a fresh page asks the shell again
    await later.load();
    expect(later.visible).toBe(false);
  });

  it("the switch shows the shell's state and changes it (one source of truth)", async () => {
    const sh = shell({ enabled: false });
    const n = new UsageNotice();
    await n.load();
    expect(n.enabled).toBe(false);
    await n.setEnabled(true);
    expect(n.enabled).toBe(true);
    expect(sh.st.enabled).toBe(true);
    await n.setEnabled(false);
    expect(sh.st.enabled).toBe(false);
    expect(n.visible).toBe(true); // flipping the switch does not close the notice
    expect(sh.st.notice_seen).toBe(false);
  });

  it("dismissing keeps the switch as the person left it and asks the shell to remember", async () => {
    const sh = shell();
    const n = new UsageNotice();
    await n.load();
    await n.setEnabled(false);
    await n.dismiss();
    expect(sh.st).toMatchObject({ enabled: false, notice_seen: true });
    expect(sh.calls).toEqual(["cg_usage_status", "cg_usage_set", "cg_usage_notice_done"]);
  });

  it("stays open and says so when the shell cannot record the dismissal", async () => {
    setTransport({
      kind: "mock",
      invoke: async (cmd: string) => {
        if (cmd === "cg_usage_notice_done") throw "disk is full";
        return { enabled: true, configured: true, notice_seen: false } as never;
      },
      listen() {},
      onDragDrop() {},
    } as unknown as Transport);
    const n = new UsageNotice();
    await n.load();
    await n.dismiss();
    expect(n.visible).toBe(true);
    expect(n.failure).toContain("disk is full");
  });
});

describe("when the shell cannot save", () => {
  const SAVE_FAILED = "CanonGraph could not save this choice on your Mac. Nothing was sent. Please try again.";
  /** the way the real command fails: it answers, with an Err sentence, the folder cannot be written */
  function refusing(cmds: string[]) {
    setTransport({
      kind: "mock",
      invoke: async (cmd: string) => {
        if (cmds.includes(cmd)) throw SAVE_FAILED;
        return { enabled: true, configured: true, notice_seen: false } as never;
      },
      listen() {},
      onDragDrop() {},
    } as unknown as Transport);
  }

  it("keeps the card open and shows the plain sentence when 'Got it' cannot be saved", async () => {
    refusing(["cg_usage_notice_done"]);
    const n = new UsageNotice();
    await n.load();
    await n.dismiss();
    expect(n.visible).toBe(true);
    expect(n.seen).toBe(false);
    expect(n.failure).toBe(SAVE_FAILED);
    expect(n.busy).toBe(false); // the button is usable again
  });

  it("keeps the saved switch state when a change is refused, and clears the message on the next try", async () => {
    refusing(["cg_usage_set"]);
    const n = new UsageNotice();
    await n.load();
    await n.setEnabled(false);
    expect(n.enabled).toBe(true);
    expect(n.failure).toBe(SAVE_FAILED);
    shell({ enabled: true });
    await n.setEnabled(false);
    expect(n.failure).toBeNull();
    expect(n.enabled).toBe(false);
  });

  it("both switches put the box back to the saved state after a refusal", () => {
    for (const f of ["UsageNotice", "UsagePanel"]) {
      const src = readFileSync(new URL(`../src/components/${f}.svelte`, import.meta.url), "utf8");
      expect(src).toMatch(/await n\.setEnabled\(el\.checked\);\s*el\.checked = n\.enabled;/);
    }
  });
});

describe("Settings and the notice share one switch", () => {
  const checkedIn = (html: string, testid: string) => new RegExp(`<input[^>]*data-testid="${testid}"[^>]*>`).exec(html)?.[0].includes("checked");

  it("a change made through the shared store shows in both places, and nowhere else is a copy kept", async () => {
    shell({ enabled: true });
    await usageNotice.load();
    usageNotice.seen = false;
    const both = () => ({ panel: render(Panel, { props: {} }).body, card: render(Notice, { props: {} }).body });
    let h = both();
    expect(checkedIn(h.panel, "usage-switch")).toBe(true);
    expect(checkedIn(h.card, "usage-notice-switch")).toBe(true);
    await usageNotice.setEnabled(false); // turned off in Settings
    h = both();
    expect(checkedIn(h.panel, "usage-switch")).toBe(false);
    expect(checkedIn(h.card, "usage-notice-switch")).toBe(false);
    for (const f of ["UsageNotice", "UsagePanel"]) {
      const src = readFileSync(new URL(`../src/components/${f}.svelte`, import.meta.url), "utf8");
      expect(src).toContain("stores/usageNotice.svelte");
      expect(src).not.toMatch(/usage\.(set|status)\(/); // neither keeps its own copy or talks to the shell directly
    }
  });
});

describe("the notice markup", () => {
  const html = () => {
    usageNotice.loaded = true;
    usageNotice.configured = true;
    usageNotice.seen = false;
    usageNotice.enabled = true;
    return render(Notice, { props: {} }).body;
  };

  it("reuses the one wording, says no documents or names are sent and that it can be switched off", () => {
    const h = html().replace(/&amp;/g, "&");
    expect(h).toContain(SENT_SENTENCE);
    expect(h).toContain(LEAD);
    expect(h).toContain(NOTICE_NO_DATA);
    expect(h).toMatch(/switch it off/i);
    expect(h).toContain(NOTICE_DONE);
  });

  it("is reachable by keyboard and labelled: a real checkbox with a text label, a real button, no modal", () => {
    const h = html();
    expect(h).toMatch(/<label[^>]*>\s*<input type="checkbox"[^>]*data-testid="usage-notice-switch"[^>]*>\s*<span>/);
    expect(h).toContain(SWITCH_LABEL.slice(0, 20));
    expect(h).toMatch(/<button type="button"[^>]*data-testid="usage-notice-done"/);
    expect(h).toMatch(/<section[^>]*aria-labelledby="un-title"/);
    expect(h).toContain('aria-labelledby="un-title"');
    expect(h).not.toMatch(/role="dialog"|aria-modal|tabindex="-?\d/);
    expect(/<input[^>]*data-testid="usage-notice-switch"[^>]*>/.exec(h)?.[0]).toMatch(/\bchecked\b/); // reflects the on state
    expect(h).toContain('role="status"'); // announced to screen readers
  });

  it("renders nothing when the build has no key or the notice was closed", () => {
    usageNotice.loaded = true;
    usageNotice.configured = false;
    usageNotice.seen = false;
    expect(render(Notice, { props: {} }).body).not.toContain("usage-notice");
    usageNotice.configured = true;
    usageNotice.seen = true;
    expect(render(Notice, { props: {} }).body).not.toContain("usage-notice");
  });

  it("does not repeat the wording as a second copy in the component source", () => {
    const src = readFileSync(new URL("../src/components/UsageNotice.svelte", import.meta.url), "utf8");
    expect(src).not.toContain("app version");
    expect(src).not.toContain("CPU type");
  });
});
