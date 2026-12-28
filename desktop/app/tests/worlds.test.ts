import { describe, expect, it } from "vitest";
import { WORLDS, WORLD_ORDER } from "../src/lib/worlds";
import { clusterLayout, radialLayout, timelineLayout, ease, type ModeNode } from "../src/lib/graph/modes";
import { parsePrefs } from "../src/lib/stores/graphprefs.svelte";

const nodes: ModeNode[] = Array.from({ length: 40 }, (_, i) => ({ id: `n${i}`, type: ["person", "organization", "risk"][i % 3], degree: 40 - i, community: i % 4, learned: i % 5 }));

describe("worlds", () => {
  it("has the four worlds of the original viewer plus Default", () => {
    expect(WORLD_ORDER).toEqual(["default", "forerunner", "matrix", "westeros", "beach"]);
    expect(WORLDS.matrix.search).toBe("grep memory…");
    expect(WORLDS.westeros.nodeStyle).toBe("metallic");
  });
});

describe("layout modes", () => {
  const within = (p: Map<string, [number, number]>) => [...p.values()].every(([x, y]) => isFinite(x) && isFinite(y));
  it("places every node", () => {
    for (const f of [clusterLayout, radialLayout, timelineLayout]) {
      const p = f(nodes);
      expect(p.size).toBe(nodes.length);
      expect(within(p)).toBe(true);
    }
  });
  it("keeps timeline columns in learned order", () => {
    const p = timelineLayout(nodes);
    const x = (id: string) => p.get(id)![0];
    expect(x("n0")).toBeLessThan(x("n4")); // learned 0 < learned 4
    expect(p.axis?.length).toBe(5);
  });
  it("keeps a community together in Clusters", () => {
    const p = clusterLayout(nodes);
    const d = (a: string, b: string) => Math.hypot(p.get(a)![0] - p.get(b)![0], p.get(a)![1] - p.get(b)![1]);
    expect(d("n0", "n4")).toBeLessThan(d("n0", "n1") * 3); // same community (0) close
  });
  it("eases", () => {
    expect(ease(0)).toBe(0);
    expect(ease(1)).toBe(1);
  });
});

describe("graph prefs", () => {
  it("fills unknowns with defaults and rejects bad values", () => {
    expect(parsePrefs(null).world).toBe("default");
    const p = parsePrefs(JSON.stringify({ world: "matrix", layout: "radial", labels: "nope", freeze: true }));
    expect(p).toMatchObject({ world: "matrix", layout: "radial", labels: "auto", freeze: true });
    expect(parsePrefs("{broken").layout).toBe("force");
  });
});
