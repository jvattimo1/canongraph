// App skins (cg24): every world is a COMPLETE token set, every skin keeps text at WCAG AA, and the
// semantic colours (trust, conflict severity, danger) stay legible and distinct in every skin.
import { describe, expect, it } from "vitest";
import { blockTokens, color, skin, skinnedWorlds } from "./tokensheet";
import { contrast, deltaE, over, type RGBA } from "../src/lib/contrast";
import { WORLD_ORDER } from "../src/lib/worlds";

const THEMED = WORLD_ORDER.filter((w) => w !== "default");
const SKINS = ["dark", "light", ...THEMED];

/** the colour tokens a skin must redefine: everything the dark block declares */
const COLOUR_TOKENS = [...blockTokens(':root[data-theme="dark"]').keys()];
/** plus the non-colour parts of a skin: faces, shape and motion */
const SHAPE_TOKENS = ["--font-sans", "--font-mono", "--font-display", "--radius-scale", "--r-chip", "--ease", "--ease-out", "--ease-spring", "--dur-1", "--dur-2", "--dur-3", "--dur-4", "--dur-5"];

describe("skin completeness", () => {
  it("has a skin block for every themed world, and none for unknown worlds", () => {
    expect(skinnedWorlds().sort()).toEqual([...THEMED].sort());
  });

  it("declares a real colour set in the dark block", () => {
    expect(COLOUR_TOKENS.length).toBeGreaterThan(60);
    for (const t of ["--bg-0", "--text-0", "--accent", "--danger", "--graph-bg", "--type-9", "--ground", "--selection-bg", "--scrollbar"]) expect(COLOUR_TOKENS).toContain(t);
  });

  it("the light variant redefines every colour token", () => {
    const light = blockTokens(':root[data-theme="light"]');
    expect(COLOUR_TOKENS.filter((t) => !light.has(t) && t !== "color-scheme")).toEqual([]);
  });

  for (const w of THEMED) {
    it(`${w} defines every token`, () => {
      const own = blockTokens(`:root[data-world="${w}"]`);
      const missing = [...COLOUR_TOKENS, ...SHAPE_TOKENS].filter((t) => !own.has(t));
      expect(missing).toEqual([]);
    });
  }
});

// ---- contrast ----------------------------------------------------------------------------------

const AA = 4.5;
const UI = 3; // WCAG 1.4.11 non-text / incidental

function surfaces(d: Map<string, string>): [string, RGBA][] {
  const bg0 = color(d, "--bg-0");
  return [
    ["bg-0", bg0],
    ["bg-1", color(d, "--bg-1")],
    ["bg-2", color(d, "--bg-2")],
    ["bg-3", color(d, "--bg-3")],
    ["ground-hi", color(d, "--ground-hi")],
    ["glass-strong", over(color(d, "--bg-glass-strong"), bg0)],
    // the rail / top bar over the brightest point of the ground
    ["chrome", over(color(d, "--chrome-bg"), color(d, "--ground-hi"))],
  ];
}

/** every contrast pair a skin must pass: [label, ratio, minimum] */
export function contrastReport(name: string): [string, number, number][] {
  const d = skin(name);
  const out: [string, number, number][] = [];
  const c = (t: string) => color(d, t);
  const bg1 = c("--bg-1");
  for (const [sn, s] of surfaces(d)) {
    for (const t of ["--text-0", "--text-1", "--text-2"]) out.push([`${t} on ${sn}`, contrast(c(t), s), AA]);
    out.push([`--accent on ${sn}`, contrast(c("--accent"), s), AA]);
  }
  // cg115 (review F7): --text-3 is used as TEXT in dozens of rules (hints, timestamps, counts), so it
  // meets the text minimum on the three surfaces text sits on, and the non-text minimum on a hover fill
  for (const s of ["--bg-0", "--bg-1", "--bg-2"]) out.push([`--text-3 on ${s}`, contrast(c("--text-3"), c(s)), AA]);
  out.push(["--text-3 on --bg-3", contrast(c("--text-3"), c("--bg-3")), UI]);
  // ...and stays the quieter of the two: --text-2 is still clearly brighter than --text-3
  out.push(["--text-2 over --text-3 (hierarchy)", contrast(c("--text-2"), c("--bg-2")) / contrast(c("--text-3"), c("--bg-2")), 1.1]);
  // the keyboard focus indicator (the accent, drawn as an outline / ring) is a UI component: 3:1 on every surface
  for (const [sn, s] of surfaces(d)) out.push([`focus ring (--accent) on ${sn}`, contrast(c("--accent"), s), UI]);
  out.push(["--text-on-accent on --accent", contrast(c("--text-on-accent"), c("--accent")), AA]);
  out.push(["--text-on-accent on --accent-strong", contrast(c("--text-on-accent"), c("--accent-strong")), AA]);
  out.push(["--accent on --accent-soft", contrast(c("--accent"), over(c("--accent-soft"), bg1)), AA]);
  // semantic text on the panel and on its own chip
  for (const [fg, soft] of [["--ok", "--ok-soft"], ["--warn", "--warn-soft"], ["--danger", "--danger-soft"], ["--info", "--info-soft"], ["--evidence", "--evidence-soft"], ["--conflict", "--warn-soft"]]) {
    out.push([`${fg} on bg-1`, contrast(c(fg), bg1), AA]);
    out.push([`${fg} on ${soft}`, contrast(c(fg), over(c(soft), bg1)), AA]);
  }
  out.push(["--evidence-text on --evidence-soft", contrast(c("--evidence-text"), over(c("--evidence-soft"), bg1)), AA]);
  // a danger button on hover: the ground's colour on danger
  out.push(["--bg-0 on --danger (danger hover)", contrast(c("--bg-0"), c("--danger")), AA]);
  // the selection highlight keeps text readable
  out.push(["--selection-text on --selection-bg", contrast(c("--selection-text"), over(c("--selection-bg"), c("--bg-1"))), AA]);
  // graph labels on the graph ground
  out.push(["--graph-label on --graph-bg", contrast(c("--graph-label"), c("--graph-bg")), AA]);
  out.push(["--graph-label-dim on --graph-bg", contrast(c("--graph-label-dim"), c("--graph-bg")), UI]);
  return out;
}

describe("WCAG AA contrast, every skin", () => {
  for (const name of SKINS) {
    it(`${name}`, () => {
      const fails = contrastReport(name)
        .filter(([, r, min]) => r < min)
        .map(([l, r, min]) => `${l}: ${r.toFixed(2)} < ${min}`);
      expect(fails).toEqual([]);
    });
  }
});

// ---- semantic distinctness ------------------------------------------------------------------------

const DISTINCT = 0.07; // OKLab ΔE; ≈3.5 just-noticeable steps

describe("semantic colours stay distinct, every skin", () => {
  for (const name of SKINS) {
    it(`${name}`, () => {
      const d = skin(name);
      // trust states (TrustBadge: ok / accent / info), conflict severity (warn / conflict / danger)
      const groups = [["--ok", "--accent", "--info", "--danger"], ["--warn", "--conflict", "--danger"], ["--ok", "--warn", "--danger"], ["--danger", "--accent"]];
      const close: string[] = [];
      for (const g of groups)
        for (let i = 0; i < g.length; i++)
          for (let j = i + 1; j < g.length; j++) {
            const e = deltaE(color(d, g[i]), color(d, g[j]));
            if (e < DISTINCT) close.push(`${g[i]} ~ ${g[j]}: ΔE ${e.toFixed(3)}`);
          }
      expect(close).toEqual([]);
    });
  }
});

// ---- focus indicator (cg115, review F7) --------------------------------------------------------------

import { readFileSync } from "node:fs";
import { join } from "node:path";

describe("keyboard focus is an outline in the accent, not a faint shadow", () => {
  const base = readFileSync(join(__dirname, "..", "src", "styles", "base.css"), "utf8");
  const rule = /(^|\n):focus-visible \{([^}]*)\}/.exec(base)?.[2] ?? "";
  it("the global :focus-visible rule draws an outline in the accent (survives box-shadow:none and forced colours)", () => {
    expect(rule).toMatch(/outline:\s*2px solid var\(--accent\)/);
    expect(rule).not.toMatch(/outline:\s*none/);
  });
  for (const name of SKINS) {
    it(`${name}: the focus glow's 1px ring is the solid accent, not the 40%-alpha accent-ring`, () => {
      const g = skin(name).get("--glow-focus") ?? "";
      expect(g).toContain("0 0 0 1px var(--accent)");
      expect(g).not.toContain("--accent-ring");
    });
  }
});
