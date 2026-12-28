// cg360 - a watched folder that moved: the three offers on the page (one place, several, none), the
// click that reconnects, the commands, the mock, and the plain wording.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { render } from "svelte/server";
import MovedFolder from "../src/components/MovedFolder.svelte";
import { setTransport, type Transport } from "../src/lib/transport";
import { activitySentence, movedOffer, needsConfirm, watch, watchHealth, type MovedCandidate, type WatchView } from "../src/lib/watch";
import { watchInvoke } from "../src/mocks/watch";

const HOME = "/Users/alex";
const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
const place = (p: string): MovedCandidate => ({ path: `${HOME}/${p}`, matched: 12, sampled: 12 });
const noop = () => {};
const html = (candidates: MovedCandidate[] | null, extra: Record<string, unknown> = {}) =>
  render(MovedFolder, { props: { candidates, home: HOME, onreconnect: noop, onpick: noop, onagain: noop, onforce: noop, oncancel: noop, ...extra } }).body;
const buttons = (h: string) => [...h.matchAll(/<button[^>]*>([^<]*)<\/button>/g)].map((m) => m[1].trim());

describe("what the page says about a folder that moved", () => {
  it("one place: says where, with home as ~, and offers Reconnect and a quieter Choose folder", () => {
    const h = html([place("Library/CloudStorage/Drive-Larch/Rowan/Inputs")]);
    expect(h).toContain("This folder moved. Found it at ~/Library/CloudStorage/Drive-Larch/Rowan/Inputs");
    expect(h).toContain("12 of 12 files found there");
    expect(buttons(h)).toEqual(["Reconnect", "Look again", "Choose folder…"]);
    expect(h).toContain("linkish");
  });

  it("several places: says how many and gives each its own Reconnect", () => {
    const h = html([place("Drive-Larch/Rowan"), place("Drive-Sorrel/Rowan")]);
    expect(h).toContain("This folder moved. Found it in 2 places");
    expect(h).toContain("~/Drive-Larch/Rowan");
    expect(h).toContain("~/Drive-Sorrel/Rowan");
    expect(buttons(h)).toEqual(["Reconnect", "Reconnect", "Look again", "Choose folder…"]);
    // only the strongest (the first) is the primary button
    expect(h.match(/btn--primary/g)).toHaveLength(1);
    expect(h.match(/12 of 12 files found there/g)).toHaveLength(2);
  });

  it("none: says moved or deleted and offers only Choose folder", () => {
    const h = html([]);
    expect(h).toContain("This folder moved or was deleted.");
    expect(buttons(h)).toEqual(["Choose folder…", "Look again"]);
  });

  it("says nothing while it is still looking, and disables the buttons while a reconnect runs", () => {
    expect(html(null)).not.toContain("moved");
    expect(html([place("A/B")], { busy: true })).toMatch(/<button[^>]*disabled[^>]*>Reconnect/);
  });

  it("shows an error in the row in the person's words, as text", () => {
    const h = html([place("A/B")], { error: "that folder <b>overlaps</b> one" });
    expect(h).toContain("role=\"alert\"");
    expect(h).toContain("&lt;b>overlaps&lt;/b>");
    expect(h).not.toContain("<b>overlaps");
  });

  it("uses no technical words on screen", () => {
    for (const c of [[], [place("A/B")], [place("A/B"), place("C/D")]]) {
      const text = movedOffer(c, HOME).sentence;
      expect(text).not.toMatch(/root|candidate|missing_root/i);
    }
    const panel = src("components/MovedFolder.svelte");
    expect(panel).not.toMatch(/innerHTML|\{@html/);
  });
});

describe("a thin match, a failed search, and looking again", () => {
  it("shows how many files were found next to each place", () => {
    const h = html([{ path: `${HOME}/A/B`, matched: 30, sampled: 50 }]);
    expect(h).toContain("30 of 50 files found there");
  });

  it("a folder picked by hand below the bar asks first, in plain words, with Reconnect anyway and Cancel", () => {
    const h = html([], { confirm: { needs_confirm: true, path: `${HOME}/A`, matched: 2, sampled: 12 } });
    expect(h).toContain("Only 2 of 12 of this folder's files are in the folder you chose. Reconnect anyway?");
    expect(buttons(h)).toEqual(["Reconnect anyway", "Cancel"]);
  });

  it("a search that failed says so and offers Look again, instead of looking like nothing was found", () => {
    const h = html([], { searchError: "the shell is busy" });
    expect(h).toContain("could not look for this folder just now: the shell is busy");
    expect(h).not.toContain("moved or was deleted");
    expect(buttons(h)).toEqual(["Look again", "Choose folder…"]);
  });

  it("Look again, Reconnect anyway and Cancel are wired in the panel", () => {
    const panel = src("components/SourcesPanel.svelte");
    expect(panel).toContain("onagain={() => search(w.id)}");
    expect(panel).toContain("onforce={() => reconnect(w.id, confirmAsk[w.id].path, true)}");
    expect(panel).toContain("oncancel={() => delete confirmAsk[w.id]}");
    expect(panel).toContain("searchError[id] = errorMessage(e)");
  });

  it("the commands carry force, and the mock asks before taking a thin folder", async () => {
    const calls: [string, Record<string, unknown> | undefined][] = [];
    setTransport({
      kind: "mock",
      invoke: async <T>(cmd: string, args?: Record<string, unknown>) => { calls.push([cmd, args]); return undefined as T; },
      listen: () => {},
      onDragDrop: () => {},
    });
    await watch.reconnect("w1", "/x/Lookalike", true);
    expect(calls).toEqual([["cg_watch_reconnect", { id: "w1", path: "/x/Lookalike", force: true }]]);
    const emit = () => {};
    const ask = watchInvoke("cg_watch_reconnect", { id: "w-archive", path: "/x/Lookalike" }, "Beacon", emit);
    expect(needsConfirm(ask as never)).toBe(true);
  });
});

describe("the click", () => {
  it("each Reconnect hands ITS path to the page; Choose folder hands none", () => {
    const comp = src("components/MovedFolder.svelte");
    expect(comp).toContain("onclick={() => onreconnect(offer.places[0].path)}");
    expect(comp).toContain("onclick={() => onreconnect(p.path)}");
    expect(comp).toContain("onclick={onpick}");
    const panel = src("components/SourcesPanel.svelte");
    expect(panel).toContain("onreconnect={(p) => reconnect(w.id, p)} onpick={() => reconnect(w.id, null)}");
    expect(panel).toContain("watch.reconnectPick(id) : await watch.reconnect(id, path, force)");
    expect(panel).toContain("movedError[id] = errorMessage(e)");
    // candidates are looked up once per missing folder (and again on "Look again")
    expect(panel).toContain("if (asked.has(id)) continue;");
  });

  it("sends the argument names Tauri expects", async () => {
    const calls: [string, Record<string, unknown> | undefined][] = [];
    const t: Transport = {
      kind: "mock",
      invoke: async <T>(cmd: string, args?: Record<string, unknown>) => { calls.push([cmd, args]); return undefined as T; },
      listen: () => {},
      onDragDrop: () => {},
    };
    setTransport(t);
    await watch.candidates("w1");
    await watch.reconnect("w1", `${HOME}/A/B`);
    await watch.reconnectPick("w1");
    expect(calls).toEqual([
      ["cg_watch_candidates", { id: "w1" }],
      ["cg_watch_reconnect", { id: "w1", path: `${HOME}/A/B`, force: false }],
      ["cg_watch_reconnect_pick", { id: "w1" }],
    ]);
  });

  it("the mock: a missing folder gets a place, reconnecting keeps the watch and leaves the missing state", () => {
    const emit = () => {};
    const found = watchInvoke("cg_watch_candidates", { id: "w-archive" }, "Beacon", emit) as MovedCandidate[];
    expect(found).toHaveLength(1);
    const v = watchInvoke("cg_watch_reconnect", { id: "w-archive", path: found[0].path }, "Beacon", emit) as WatchView;
    expect(v.id).toBe("w-archive");
    expect(v.path).toBe(found[0].path);
    expect(v.previous_paths).toHaveLength(1);
    expect(v.status.state).toBe("watching");
    expect(watchInvoke("cg_watch_candidates", { id: "w-archive" }, "Beacon", emit)).toEqual([]);
    expect(() => watchInvoke("cg_watch_reconnect", { id: "w-archive", path: "/x" }, "Beacon", emit)).toThrow(/still where it was/);
  });
});

describe("wording", () => {
  it("the missing-folder advice points at reconnecting, not adding again", () => {
    const v = { id: "w", path: `${HOME}/X`, memory: "m", kind: "folder", paused: false, added_at_ms: 0, max_files: 1, max_file_mb: 1, over_cap_ok: false,
      status: { state: "missing_root", tracked: 0, missing: 0, waiting_download: 0, pending: 0, found: 0, too_large: [], last_activity_ms: null } } as WatchView;
    const h = watchHealth(v);
    expect(h.fix).toContain("reconnect it in Settings › Project");
    expect(h.fix).not.toContain("watch the new location");
    expect(src("lib/health.ts")).toContain("reconnect it in Settings › Project");
  });
  it("the activity line for a reconnect", () => {
    expect(activitySentence({ at_ms: 0, watch_id: "w", memory: "m", kind: "reconnected", path: `${HOME}/Drive-Larch/Rowan`, detail: "from /x" }))
      .toBe("Rowan — reconnected after the folder moved");
  });
});
