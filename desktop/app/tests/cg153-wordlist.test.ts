// cg153 — one word per thing on screen. Reads the screen text of every .svelte file (text nodes,
// `title`, `aria-label`, `placeholder`; see ./screenText.ts) and fails when a banned developer word
// appears outside the allow-list (Settings → Advanced, the Schema screen, diagnostics).
// The words a person should see: project, documents, facts, links, conflicts, AI app.
// Deliberate break (applied, failed, reverted): putting "Find a node" back as the Graph search's
// aria-label → "screens/Graph.svelte … nodes" failed.
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { screenText } from "./screenText";

const root = new URL("../src/", import.meta.url).pathname;
const svelteFiles = (d: string): string[] =>
  readdirSync(d).flatMap((f) => {
    const p = join(d, f);
    return statSync(p).isDirectory() ? svelteFiles(p) : p.endsWith(".svelte") ? [p] : [];
  });

/** Developer words that must not reach an everyday screen. (Each had well under 40 hits.) */
export const BANNED: [string, RegExp][] = [
  ["MCP", /\bMCP\b/],
  ["GGUF", /\bgguf\b/i],
  ["sha256", /\bsha-?256\b/i],
  ["edges", /\bedges?\b/i],
  ["nodes", /\bnodes?\b/i],
  ["topology", /\btopolog(y|ies|ical)\b/i],
  ["profile", /\bprofiles?\b/i],
];

/** Whole files that are expert places: the Schema screen and its sheets, and diagnostics. */
const ALLOW_FILES = new Set(["screens/Schema.svelte", "components/SchemaSheet.svelte", "components/PackGallery.svelte", "components/HealthPanel.svelte"]);
/** Settings sections that are expert places: their `{:else if section === "…"}` branch. */
const ALLOW_SETTINGS_SECTIONS = ["else"]; // "else" = the Advanced branch (cg307: the closing bare {:else})

/** PURE. Line ranges [from, to] of the named sections' branches in Settings.svelte. The chain's
 * closing bare `{:else}` (same indent as its `{#if section === …}`) is named "else": in Settings it
 * is Diagnostics. */
export function sectionRanges(src: string, sections: string[]): [number, number][] {
  const lines = src.split("\n");
  const starts: { line: number; id: string }[] = [];
  let indent: string | null = null;
  let end = lines.length;
  lines.forEach((l, i) => {
    const m = /^(\s*)\{(?:#if|:else if) section === "(\w+)"\}/.exec(l);
    if (m && (indent === null || m[1] === indent)) {
      indent = m[1];
      starts.push({ line: i + 1, id: m[2] });
    } else if (indent !== null && l.startsWith(indent + "{:else}") && end === lines.length) starts.push({ line: i + 1, id: "else" });
    else if (indent !== null && l.startsWith(indent + "{/if}") && end === lines.length) end = i + 1;
  });
  const ranges: [number, number][] = [];
  starts.forEach((s, k) => {
    if (sections.includes(s.id)) ranges.push([s.line, (starts[k + 1]?.line ?? end) - 1]);
  });
  return ranges;
}

function hits(): string[] {
  const out: string[] = [];
  for (const f of svelteFiles(root)) {
    const rel = f.replace(root, "");
    if (ALLOW_FILES.has(rel)) continue;
    const src = readFileSync(f, "utf8");
    const allowed = rel === "screens/Settings.svelte" ? sectionRanges(src, ALLOW_SETTINGS_SECTIONS) : [];
    for (const s of screenText(src)) {
      if (allowed.some(([a, b]) => s.line >= a && s.line <= b)) continue;
      for (const [word, re] of BANNED) if (re.test(s.text)) out.push(`${rel}:${s.line} [${s.where}] ${word}: ${s.text.slice(0, 100)}`);
    }
  }
  return out;
}

describe("the screen-text reader", () => {
  it("reads text, titles, labels and placeholders, and skips code", () => {
    const src = `<script>const t = "nodes in code";</script>
<button title="Open {x ? 'the edges' : ''}" onclick={() => go("nodes")} aria-label={busy ? "Saving" : "Save"}>Find a node</button>
<!-- a comment about MCP -->
{#if mode === "topology"}<input placeholder="Search profiles" />{/if}
<p>{plural(n, "item")} · {count}</p>
<style>.nodes { color: red; }</style>`;
    const got = screenText(src).map((s) => `${s.where}:${s.text}`);
    expect(got).toContain("title:Open the edges");
    expect(got).toContain("aria-label:Saving Save");
    expect(got).toContain("text:Find a node");
    expect(got).toContain("placeholder:Search profiles");
    expect(got).toContain("text:item ·");
    expect(got.join("|")).not.toMatch(/nodes in code|MCP|topology|color/);
    expect(got.join("|")).not.toMatch(/text:.*nodes"/);
  });
  it("finds the Settings sections it allows", () => {
    const src = ['  {#if section === "memories"}', "a", '  {:else if section === "advanced"}', "    {#if x}b", "    {:else}c{/if}", '  {:else if section === "about"}', "d", "  {:else}", "diag", "  {/if}", "after"].join("\n");
    expect(sectionRanges(src, ["advanced"])).toEqual([[3, 5]]);
    expect(sectionRanges(src, ["about"])).toEqual([[6, 7]]);
    expect(sectionRanges(src, ["else"])).toEqual([[8, 9]]);
  });
  it("the real Settings file still has an Advanced branch, the closing {:else}", () => {
    const src = readFileSync(join(root, "screens/Settings.svelte"), "utf8");
    const [[a, b]] = sectionRanges(src, ["else"]);
    expect(src.split("\n").slice(a - 1, b).join("\n")).toContain("<h1>Advanced</h1>");
  });
});

describe("one word per thing on everyday screens", () => {
  it("no banned developer word outside Settings → Advanced, Schema and diagnostics", () => {
    expect(hits()).toEqual([]);
  });
});
