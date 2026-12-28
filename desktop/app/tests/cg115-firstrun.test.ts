// cg115 (review F3/F4) — first run: one thing on the first screen, the rest one click away and never
// preselected, and the "use this from your AI tools" card shows once, after the first cited answer.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { CONNECT_CARD, CONNECT_CARD_KEY, readDismissed, showConnectCard, writeDismissed } from "../src/lib/firstRun";

const src = (p: string) => readFileSync(join(__dirname, "..", "src", p), "utf8");
const mem = () => {
  const m = new Map<string, string>();
  return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v) };
};

describe("the connect card", () => {
  const base = { answered: true, clientsKnown: true, anyWired: false, dismissed: false };
  it("shows after an answer with passages when no AI tool is connected yet", () => {
    expect(showConnectCard(base)).toBe(true);
  });
  it("shows nothing before an answer, once something is connected, after Not now, or when the clients are unknown", () => {
    expect(showConnectCard({ ...base, answered: false })).toBe(false);
    expect(showConnectCard({ ...base, anyWired: true })).toBe(false);
    expect(showConnectCard({ ...base, dismissed: true })).toBe(false);
    expect(showConnectCard({ ...base, clientsKnown: false })).toBe(false);
  });
  it("remembers Not now, and survives a browser that refuses storage", () => {
    const st = mem();
    expect(readDismissed(st)).toBe(false);
    writeDismissed(st);
    expect(st.getItem(CONNECT_CARD_KEY)).toBe("1");
    expect(readDismissed(st)).toBe(true);
    const broken = { getItem: () => { throw new Error("blocked"); }, setItem: () => { throw new Error("blocked"); } };
    expect(readDismissed(broken)).toBe(false);
    expect(() => writeDismissed(broken)).not.toThrow();
  });
  it("uses plain words and only points at Settings (it writes nothing itself)", () => {
    expect(CONNECT_CARD.body).not.toMatch(/MCP|server|config/i);
    const ask = src("screens/Ask.svelte");
    expect(ask).toMatch(/ui\.go\("settings", "connections"\)/);
    expect(ask).not.toMatch(/clientsConnect/);
  });
});

describe("the welcome screen", () => {
  const w = src("components/Welcome.svelte");
  const [first, more] = w.split('<details class="more"');
  it("shows the drop box and the sample first, and keeps the other choices under 'Other choices'", () => {
    expect(first).toContain("<SampleProject />");
    expect(first).toContain("Choose files");
    for (const later of ['class="shape"', 'class="inbox"', 'class="llm"']) {
      expect(first).not.toContain(later);
      expect(more).toContain(later);
    }
  });
  it("the folded choices are closed by default (no `open` attribute)", () => {
    expect(w).not.toMatch(/<details class="more"[^>]*\bopen\b/);
  });
  it("nothing starts by itself: the model download and the Inbox set-up only run from a click", () => {
    expect(w.match(/M\.download\(/g)?.length).toBe(1);
    expect(w).toMatch(/onclick=\{\(\) => M\.download\(rec\.id\)\}/);
    expect(w).toMatch(/onclick=\{\(\) => void setupInbox\(\)\}/);
    // no effect calls them
    const effects = [...w.matchAll(/\$effect\(\(\) => \{[\s\S]*?\n  \}\);/g)].map((m) => m[0]).join("\n");
    expect(effects).not.toMatch(/download|setupInbox|setRunning/);
  });
  it("starts on the universal default with no shape choice offered (cg151)", () => {
    expect(w).toMatch(/const DEFAULT_TEMPLATE = "universal"/);
    expect(w).not.toContain("Start from a specific shape");
    expect(w).not.toContain('role="radiogroup"');
    expect(w).not.toContain("createMemory");
  });
});
