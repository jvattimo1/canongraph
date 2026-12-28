// cg309 — "Change this page": the box, the waiting state with Cancel, the plain-words errors and what the
// page may send ("Larch", invented). Deliberate breaks applied and reverted: sending when Reading is off
// (the "Turn on Reading" test failed), Cancel not telling the engine (the cancel test failed).
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";

const calls: { path: string; body: unknown }[] = [];
let handler: (path: string, body: unknown) => unknown | Promise<unknown> = () => ({});
vi.mock("../src/lib/api", () => ({
  call: (path: string, body?: unknown) => {
    calls.push({ path, body });
    try {
      return Promise.resolve(handler(path, body));
    } catch (e) {
      return Promise.reject(e);
    }
  },
}));

import * as MOCK from "../src/mocks/overview";
import { changeBlocked, changeDisclosure, CHANGE_EMPTY, CHANGE_EXAMPLES, CHANGE_LABEL, CHANGE_MAX, CHANGE_NEEDS_READING, CHANGE_QUESTION } from "../src/lib/overviewChange";
import { OverviewStore } from "../src/lib/stores/overview.svelte";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
const loaded = (reading: "on" | "off") => {
  const s = new OverviewStore();
  s.data = { ...MOCK.scenarioOverview("full"), header: { ...MOCK.scenarioOverview("full").header, reading } };
  return s;
};
const sent = () => calls.filter((c) => c.path === "/api/v1/overview/change");

beforeEach(() => {
  calls.length = 0;
  handler = () => ({});
});

describe("what the box says", () => {
  it("one question, three examples, a button beside Edit page", () => {
    expect(CHANGE_QUESTION).toBe("What should this page show?");
    expect(CHANGE_EXAMPLES).toEqual(["Add a tab for carriers with a table of carriers and their products", "Put the timeline first", "Hide Locations"]);
    expect(CHANGE_LABEL).toBe("Change this page");
    const sv = src("screens/Overview.svelte");
    expect(sv.indexOf('data-testid="change-page-open"')).toBeGreaterThan(0);
    expect(sv.indexOf('data-testid="change-page-open"')).toBeLessThan(sv.indexOf('data-testid="edit-page"'));
    const box = src("components/overview/ChangePage.svelte");
    for (const t of ["change-text", "change-examples", "change-waiting", "change-error", "change-cancel", "change-send"]) expect(box).toContain(`data-testid="${t}"`);
    expect(box).not.toContain("{@html");
    expect(box).not.toContain("innerHTML");
    expect(box).toContain('role="alert"');
  });
});

describe("nothing is sent unless the page can say it may", () => {
  it("an empty or too long sentence is refused on the page, in a sentence", () => {
    expect(changeBlocked("   ", "on")).toBe(CHANGE_EMPTY);
    expect(changeBlocked("x".repeat(CHANGE_MAX + 1), "on")).toContain("Keep it to 500 characters");
    expect(changeBlocked("Hide Locations", "on")).toBeNull();
  });
  it("Turn on Reading: with Reading off the box says what to turn on and sends nothing", async () => {
    for (const reading of ["off", "sample"] as const) {
      const s = loaded("off");
      s.data = { ...s.data!, header: { ...s.data!.header, reading } };
      s.openChange();
      s.change.text = "Hide Locations";
      await s.submitChange();
      expect(s.change.error).toBe(CHANGE_NEEDS_READING);
      expect(s.change.state).toBe("idle");
      expect(sent()).toEqual([]);
    }
  });
});

describe("sending, waiting, cancelling", () => {
  it("sends the one sentence and nothing else, then closes and asks for the page again", async () => {
    const s = loaded("on");
    handler = (path) => (path === "/api/v1/overview/change" ? { proposal: { id: "pr1", summary: "x", ops: 1 } } : MOCK.scenarioOverview("full"));
    s.openChange();
    s.change.text = "  Put the timeline   first ";
    await s.submitChange();
    expect(sent()).toEqual([{ path: "/api/v1/overview/change", body: { request: "Put the timeline first", token: expect.stringMatching(/^ch-[a-z0-9-]+$/) } }]);
    expect(s.change.open).toBe(false);
    expect(calls.some((c) => c.path === "/api/v1/overview")).toBe(true);
  });
  it("shows the waiting state while the engine works, and one more send is ignored", async () => {
    const s = loaded("on");
    let release: (v: unknown) => void = () => {};
    handler = (path) => (path === "/api/v1/overview/change" ? new Promise((r) => (release = r)) : MOCK.scenarioOverview("full"));
    s.openChange();
    s.change.text = "Hide Locations";
    const p = s.submitChange();
    expect(s.change.state).toBe("working");
    void s.submitChange();
    expect(sent().length).toBe(1);
    release({ proposal: { id: "pr1", summary: "x", ops: 1 } });
    await p;
    expect(s.change.state).toBe("idle");
  });
  it("Cancel tells the engine, drops the answer and leaves the box ready", async () => {
    const s = loaded("on");
    let release: (v: unknown) => void = () => {};
    handler = (path) => (path === "/api/v1/overview/change" ? new Promise((r) => (release = r)) : { cancelled: true });
    s.openChange();
    s.change.text = "Hide Locations";
    const p = s.submitChange();
    await s.cancelChange();
    expect(calls.some((c) => c.path === "/api/v1/overview/change/cancel")).toBe(true);
    // cg311: the Cancel names the request it is for, so it stops it even when it reaches the engine first
    const tok = (sent()[0].body as { token: string }).token;
    expect(tok).toMatch(/^ch-/);
    expect(calls.find((c) => c.path === "/api/v1/overview/change/cancel")!.body).toEqual({ token: tok });
    expect(s.change.state).toBe("idle");
    release({ proposal: { id: "pr1", summary: "x", ops: 1 } });
    await p;
    expect(s.change.open).toBe(true);                       // not closed, not reloaded: the answer was dropped
    expect(calls.filter((c) => c.path === "/api/v1/overview").length).toBe(0);
  });
  it("closing the box while waiting cancels it", async () => {
    const s = loaded("on");
    handler = (path) => (path === "/api/v1/overview/change" ? new Promise(() => {}) : { cancelled: true });
    s.openChange();
    s.change.text = "Hide Locations";
    void s.submitChange();
    s.closeChange();
    expect(calls.some((c) => c.path === "/api/v1/overview/change/cancel")).toBe(true);
    expect(s.change.open).toBe(false);
  });
  it("an engine refusal is shown in its own plain sentence and the box stays open", async () => {
    const s = loaded("on");
    handler = (path) => {
      if (path === "/api/v1/overview/change") throw new Error(`400: ${JSON.stringify({ error: "I can't do that on this page yet. I can add, rename, hide, show, move and remove tabs and blocks." })}`);
      return {};
    };
    s.openChange();
    s.change.text = "Delete the documents";
    await s.submitChange();
    expect(s.change.state).toBe("idle");
    expect(s.change.open).toBe(true);
    expect(s.change.error).toBe("I can't do that on this page yet. I can add, rename, hide, show, move and remove tabs and blocks.");
  });
});

describe("the mock engine drafts a card the page marks as drafted", () => {
  it("a drafted proposal says so", async () => {
    const sv = src("screens/Overview.svelte");
    expect(sv).toContain("Drafted from your request");
    expect(src("lib/overview.ts")).toContain("drafted?: boolean");
  });
});

describe("cg311: the box says who receives what before anything is sent", () => {
  it("one plain sentence built from the provider's label, beside the box", () => {
    expect(changeDisclosure({ id: "claude-code", label: "Claude Code" })).toBe(
      "Your sentence and what this page holds (titles, facts, document and people's names, call next steps and your timeline, hidden parts too) are sent to Claude Code. Nothing changes until you approve.",
    );
    expect(changeDisclosure({ id: "codex", label: "Codex" })).toContain("are sent to Codex.");
    expect(changeDisclosure({ id: "local", label: "The model on this Mac" })).toContain("Nothing leaves this Mac.");
    expect(changeDisclosure(undefined)).toBe(CHANGE_NEEDS_READING);
    const box = src("components/overview/ChangePage.svelte");
    const who = box.indexOf('data-testid="change-who"');
    expect(who).toBeGreaterThan(0);
    expect(who).toBeLessThan(box.indexOf('data-testid="change-send"'));
    expect(box).toContain("changeDisclosure(S.data?.header.change_to)");
  });
});

describe("cg313: the box's own agreement, shown once", () => {
  const AG = { text: "Changing the page by asking sends the sentence you type and what this page shows to Claude Code.", version: "overview-request-2", needs_agreement: true };
  const unagreed = () => {
    const s = loaded("on");
    s.data = { ...s.data!, header: { ...s.data!.header, change_to: { id: "claude-code", label: "Claude Code" }, change_agreement: { ...AG } } };
    return s;
  };
  it("the first Send shows the disclosure with Continue and Cancel and sends nothing", async () => {
    const s = unagreed();
    s.openChange();
    s.change.text = "Hide Locations";
    await s.submitChange();
    expect(s.change.agreeing).toBe(true);
    expect(calls).toEqual([]);
    const box = src("components/overview/ChangePage.svelte");
    for (const t of ["change-agreement", "change-agreement-text", "change-continue", "change-agree-cancel"]) expect(box).toContain(`data-testid="${t}"`);
    expect(box).toContain("S.data.header.change_agreement.text");
  });
  it("Cancel under the disclosure sends and records nothing", async () => {
    const s = unagreed();
    s.openChange();
    s.change.text = "Hide Locations";
    await s.submitChange();
    s.declineChange();
    expect(s.change.agreeing).toBe(false);
    expect(s.change.text).toBe("Hide Locations");
    expect(calls).toEqual([]);
  });
  it("Continue records the version shown, then sends, and the next Send does not ask again", async () => {
    const s = unagreed();
    handler = (path) => (path === "/api/v1/overview/change" ? { proposal: { id: "pr1", summary: "x", ops: 1 } } : MOCK.scenarioOverview("full"));
    s.openChange();
    s.change.text = "Hide Locations";
    await s.submitChange();
    await s.continueChange();
    expect(calls.map((c) => c.path).slice(0, 2)).toEqual(["/api/v1/overview/change/agree", "/api/v1/overview/change"]);
    expect(calls[0].body).toEqual({ version: "overview-request-2" });
    s.data = { ...s.data!, header: { ...s.data!.header, change_agreement: { ...AG, needs_agreement: false } } };
    s.openChange();
    s.change.text = "Hide Locations";
    await s.submitChange();
    expect(s.change.agreeing).toBe(false);
    expect(sent().length).toBe(2);
  });
  it("cg314: after Continue, a refusal leaves the box with Send and Close, not the disclosure again", async () => {
    const s = unagreed();
    handler = (path) => {
      if (path === "/api/v1/overview/change") throw new Error(`400: ${JSON.stringify({ error: "Oak is not ready on this Mac, so the page cannot be changed by asking yet. Nothing was sent." })}`);
      return {};
    };
    s.openChange();
    s.change.text = "Hide Locations";
    await s.submitChange();
    await s.continueChange();
    expect(sent().length).toBe(1);
    expect(s.change.state).toBe("idle");
    expect(s.change.error).toContain("Oak is not ready");
    expect(s.change.agreeing).toBe(false);                 // the disclosure is not shown again with Continue
    expect(s.data!.header.change_agreement!.needs_agreement).toBe(false);
  });
  it("when the agreement cannot be recorded nothing is sent and the engine's sentence is shown", async () => {
    const s = unagreed();
    handler = (path) => {
      if (path.endsWith("/agree")) throw new Error(`400: ${JSON.stringify({ error: "Your agreement could not be recorded, so nothing will be sent." })}`);
      return {};
    };
    s.openChange();
    s.change.text = "Hide Locations";
    await s.submitChange();
    await s.continueChange();
    expect(sent()).toEqual([]);
    expect(s.change.error).toBe("Your agreement could not be recorded, so nothing will be sent.");
  });
});

describe("cg313: a slow answer is a wait, polled every 2 seconds, not a failure", () => {
  const poll = () => calls.filter((c) => c.path.startsWith("/api/v1/overview/change?token="));
  const waiting = { token: "t", state: "waiting" };
  const settle = async () => { for (let i = 0; i < 5; i++) await Promise.resolve(); };

  it("sends once, asks every 2 seconds while waiting, then shows the drafted card", async () => {
    vi.useFakeTimers();
    try {
      const s = loaded("on");
      let n = 0;
      handler = (path) => {
        if (path === "/api/v1/overview/change") return waiting;
        if (path.startsWith("/api/v1/overview/change?token=")) return ++n < 3 ? waiting : { token: "t", state: "done", proposal: { id: "pr1", summary: "x", ops: 1 } };
        return MOCK.scenarioOverview("full");
      };
      s.openChange();
      s.change.text = "Hide Locations";
      const p = s.submitChange();
      await settle();
      expect(s.change.state).toBe("working");
      expect(poll().length).toBe(0);
      await vi.advanceTimersByTimeAsync(1999);
      expect(poll().length).toBe(0);
      await vi.advanceTimersByTimeAsync(1);
      expect(poll().length).toBe(1);
      await vi.advanceTimersByTimeAsync(2000);
      expect(poll().length).toBe(2);
      expect(s.change.state).toBe("working");
      await vi.advanceTimersByTimeAsync(2000);
      await p;
      expect(sent().length).toBe(1);
      expect(poll().length).toBe(3);
      expect((poll()[0].path)).toMatch(/\?token=ch-/);
      expect(s.change.open).toBe(false);
      expect(calls.some((c) => c.path === "/api/v1/overview")).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it("Cancel stops the asking and tells the engine which request", async () => {
    vi.useFakeTimers();
    try {
      const s = loaded("on");
      handler = (path) => (path === "/api/v1/overview/change" || path.startsWith("/api/v1/overview/change?") ? waiting : { cancelled: true });
      s.openChange();
      s.change.text = "Hide Locations";
      const p = s.submitChange();
      await vi.advanceTimersByTimeAsync(2000);
      expect(poll().length).toBe(1);
      await s.cancelChange();
      await vi.advanceTimersByTimeAsync(10000);
      await p;
      expect(poll().length).toBe(1);                         // no more asking after Cancel
      const tok = (sent()[0].body as { token: string }).token;
      expect(calls.find((c) => c.path === "/api/v1/overview/change/cancel")!.body).toEqual({ token: tok });
      expect(s.change.state).toBe("idle");
      expect(s.change.open).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it("leaving the page stops the asking and cancels the request", async () => {
    vi.useFakeTimers();
    try {
      const s = loaded("on");
      handler = (path) => (path === "/api/v1/overview/change" || path.startsWith("/api/v1/overview/change?") ? waiting : { cancelled: true });
      s.openChange();
      s.change.text = "Hide Locations";
      const p = s.submitChange();
      await vi.advanceTimersByTimeAsync(2000);
      s.stop();
      await vi.advanceTimersByTimeAsync(10000);
      await p;
      expect(poll().length).toBe(1);
      expect(calls.some((c) => c.path === "/api/v1/overview/change/cancel")).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it("the engine's one-sentence refusal on a poll is shown, and the box stays open", async () => {
    vi.useFakeTimers();
    try {
      const s = loaded("on");
      handler = (path) => (path === "/api/v1/overview/change" ? waiting : { token: "t", state: "refused", error: "I can't do that on this page yet." });
      s.openChange();
      s.change.text = "Delete the documents";
      const p = s.submitChange();
      await vi.advanceTimersByTimeAsync(2000);
      await p;
      expect(s.change.error).toBe("I can't do that on this page yet.");
      expect(s.change.state).toBe("idle");
      expect(s.change.open).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it("an unknown token stops the asking with the engine's sentence; a single failed poll does not", async () => {
    vi.useFakeTimers();
    try {
      const s = loaded("on");
      let n = 0;
      handler = (path) => {
        if (path === "/api/v1/overview/change") return waiting;
        if (path === "/api/v1/overview") return MOCK.scenarioOverview("full");
        if (++n === 1) throw new Error("network down");
        return { token: "t", state: "done", proposal: { id: "pr1", summary: "x", ops: 1 } };
      };
      s.openChange();
      s.change.text = "Hide Locations";
      const p = s.submitChange();
      await vi.advanceTimersByTimeAsync(4000);
      await p;
      expect(s.change.open).toBe(false);                      // one failed poll was ridden out
      const s2 = loaded("on");
      handler = (path) => {
        if (path === "/api/v1/overview/change") return waiting;
        throw new Error(`404: ${JSON.stringify({ error: "This request is not known (it may have finished a while ago). Nothing was changed." })}`);
      };
      s2.openChange();
      s2.change.text = "Hide Locations";
      const p2 = s2.submitChange();
      await vi.advanceTimersByTimeAsync(2000);
      await p2;
      expect(s2.change.error).toBe("This request is not known (it may have finished a while ago). Nothing was changed.");
    } finally {
      vi.useRealTimers();
    }
  });
});
