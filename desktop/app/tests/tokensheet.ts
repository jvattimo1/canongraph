// Reads src/styles/tokens.css the way the cascade does, per skin, so tests can reason about the
// real token values: the dark base, the light variant, and every world laid over the dark base.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { parseCss, type RGBA } from "../src/lib/contrast";

const CSS = readFileSync(join(__dirname, "..", "src", "styles", "tokens.css"), "utf8");

type Decls = Map<string, string>;

function strip(css: string): string {
  let s = css.replace(/\/\*[\s\S]*?\*\//g, "");
  s = s.replace(/@font-face\s*\{[^}]*\}/g, "");
  // drop @media blocks (one level of nesting)
  s = s.replace(/@media[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}/g, "");
  return s;
}

function blocks(css: string): { sel: string; decls: Decls }[] {
  const out: { sel: string; decls: Decls }[] = [];
  const re = /([^{}]+)\{([^{}]*)\}/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(strip(css)))) {
    const decls: Decls = new Map();
    for (const part of m[2].split(";")) {
      const i = part.indexOf(":");
      if (i < 0) continue;
      const k = part.slice(0, i).trim();
      if (k.startsWith("--")) decls.set(k, part.slice(i + 1).trim().replace(/\s+/g, " "));
    }
    out.push({ sel: m[1].trim().replace(/\s+/g, " "), decls });
  }
  return out;
}

const BLOCKS = blocks(CSS);

const isBase = (sel: string) => sel.split(",").some((x) => x.trim() === ":root");

/** tokens declared in the block(s) matching exactly this selector */
export function blockTokens(selector: string): Decls {
  const d: Decls = new Map();
  for (const b of BLOCKS) if (b.sel.split(",").some((x) => x.trim() === selector)) for (const [k, v] of b.decls) d.set(k, v);
  return d;
}

/** the world ids with a skin block (`:root[data-world="…"]`) */
export function skinnedWorlds(): string[] {
  const ids = new Set<string>();
  for (const b of BLOCKS) for (const m of b.sel.matchAll(/\[data-world="([a-z]+)"\]/g)) ids.add(m[1]);
  return [...ids];
}

/** every custom property in effect for a skin: "dark" | "light" | a world id */
export function skin(name: string): Decls {
  const d: Decls = new Map();
  for (const b of BLOCKS) {
    const sels = b.sel.split(",").map((x) => x.trim());
    const hit =
      isBase(b.sel) ||
      (name === "light" && sels.includes(':root[data-theme="light"]')) ||
      sels.includes(`:root[data-world="${name}"]`);
    if (hit) for (const [k, v] of b.decls) d.set(k, v);
  }
  return d;
}

/** a token's value with every var() resolved */
export function resolve(d: Decls, value: string, depth = 0): string {
  if (depth > 12) throw new Error(`var() cycle in ${value}`);
  const v = value.replace(/var\((--[\w-]+)(?:\s*,\s*([^()]*))?\)/g, (_all, name: string, fb?: string) => {
    const hit = d.get(name);
    if (hit !== undefined) return resolve(d, hit, depth + 1);
    if (fb !== undefined) return fb;
    throw new Error(`unresolved ${name}`);
  });
  return v;
}

export function color(d: Decls, token: string): RGBA {
  const raw = d.get(token);
  if (raw === undefined) throw new Error(`missing ${token}`);
  const c = parseCss(resolve(d, raw));
  if (!c) throw new Error(`${token} is not a colour: ${resolve(d, raw)}`);
  return c;
}
