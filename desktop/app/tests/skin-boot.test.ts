// The skin persists and applies before first paint: public/boot-skin.js (the classic <head> script)
// and src/lib/skin.ts agree on every input; the world is one app-wide preference, migrated once
// from the old per-memory graph prefs; and choosing a world writes it and re-skins <html>.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { WORLD_KEY, bootSkin, stampSkin, type BootSkin } from "../src/lib/skin";
import { WORLD_ORDER } from "../src/lib/worlds";

const BOOT = readFileSync(join(__dirname, "..", "public", "boot-skin.js"), "utf8");
const HTML = readFileSync(join(__dirname, "..", "index.html"), "utf8");

function runBoot(store: Record<string, string>, prefersLight: boolean, throwing = false): BootSkin {
  const dataset: Record<string, string> = {};
  const window = {
    localStorage: {
      getItem: (k: string) => {
        if (throwing) throw new Error("denied");
        return k in store ? store[k] : null;
      },
    },
    matchMedia: () => ({ matches: prefersLight }),
  };
  const document = { documentElement: { dataset } };
  new Function("window", "document", BOOT)(window, document);
  return { world: dataset.world as BootSkin["world"], theme: dataset.theme as BootSkin["theme"], reducedMotion: dataset.reducedMotion === "true" };
}

describe("boot skin (before first paint)", () => {
  it("is loaded as a same-origin classic script in <head>, before the app bundle", () => {
    const head = HTML.slice(0, HTML.indexOf("</head>"));
    expect(head).toMatch(/<script src="\.\/boot-skin\.js"><\/script>/);
    expect(HTML.indexOf("boot-skin.js")).toBeLessThan(HTML.indexOf("/src/main.ts"));
  });

  it("agrees with skin.ts on every world × theme × motion × system preference", () => {
    for (const world of [...WORLD_ORDER, "nope", undefined])
      for (const theme of ["dark", "light", "system", "junk", undefined])
        for (const reduced of ["true", "false", undefined])
          for (const light of [true, false]) {
            const store: Record<string, string> = {};
            if (world !== undefined) store["cg.world"] = world;
            if (theme !== undefined) store["cg.theme"] = theme;
            if (reduced !== undefined) store["cg.reducedMotion"] = reduced;
            const want = bootSkin((k) => (k in store ? store[k] : null), light);
            expect(runBoot(store, light)).toEqual(want);
          }
  });

  it("falls back to the default dark skin when storage is unavailable", () => {
    expect(runBoot({}, false, true)).toEqual({ world: "default", theme: "dark", reducedMotion: false });
  });

  it("stamps the attributes tokens.css keys off", () => {
    const root = { dataset: {} as Record<string, string | undefined> };
    stampSkin(root, { world: "matrix", theme: "light", reducedMotion: true });
    expect(root.dataset).toEqual({ world: "matrix", theme: "light", reducedMotion: "true" });
  });

  it("knows the same worlds as the app", () => {
    const list = /var WORLDS = (\[[^\]]*\])/.exec(BOOT)![1];
    expect(JSON.parse(list)).toEqual(WORLD_ORDER);
  });
});

describe("world persistence", () => {
  let store: Record<string, string>;
  let dataset: Record<string, string>;

  beforeEach(() => {
    vi.resetModules();
    store = {};
    dataset = {};
    vi.stubGlobal("localStorage", {
      getItem: (k: string) => (k in store ? store[k] : null),
      setItem: (k: string, v: string) => (store[k] = String(v)),
      removeItem: (k: string) => delete store[k],
    });
    vi.stubGlobal("document", { documentElement: { dataset, style: {} } });
  });

  it("migrates a project's old world once, then the app-wide world wins", async () => {
    const { resolveWorld, parsePrefs } = await import("../src/lib/stores/graphprefs.svelte");
    expect(resolveWorld(null, parsePrefs(JSON.stringify({ world: "westeros" })))).toBe("westeros");
    expect(resolveWorld("matrix", parsePrefs(JSON.stringify({ world: "westeros" })))).toBe("matrix");
    expect(resolveWorld("bogus", null)).toBe("default");
  });

  it("starts in the saved world and writes a new choice app-wide", async () => {
    store[WORLD_KEY] = "beach";
    const { graphPrefs } = await import("../src/lib/stores/graphprefs.svelte");
    expect(graphPrefs.prefs.world).toBe("beach");
    graphPrefs.set("world", "matrix");
    expect(store[WORLD_KEY]).toBe("matrix");
    expect(dataset.world).toBe("matrix");
    // the world is not written into a memory's graph prefs
    graphPrefs.set("layout", "radial");
    const per = Object.entries(store).find(([k]) => k.startsWith("cg.graph.prefs."));
    expect(per && JSON.parse(per[1])).toMatchObject({ layout: "radial" });
    expect(per && JSON.parse(per[1]).world).toBeUndefined();
  });
});
