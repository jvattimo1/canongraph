// The context pack as a person may see it. With Conflicts switched off (lib/features.ts) the engine's
// "⚠ disputed:" lines and "contested" words (canongraph/context_pack.py) are taken out before the pack is
// shown, copied, saved or handed to an AI app. A document's own text is never altered: only the exact places
// the engine writes them are touched.

import { conflictsShown } from "./features";
import type { ContextPack } from "./types";

/** The engine writes "contested" last inside a property line's brackets. */
const CONTESTED = /(?: \(contested\)$|, contested(?=\)$))/;

/** PURE. The Markdown without them. `pack` says which properties the engine flagged: only their lines, under
 * "Key facts", lose the word; "⚠ disputed:" lines go only under "Sources", where quoted text starts with "> ". */
function withoutDisputes(markdown: string, pack: ContextPack): string {
  let section = "";
  let fact = -1;
  let flagged = false;
  const out: string[] = [];
  for (let line of markdown.split("\n")) {
    if (line.startsWith("## ")) {
      section = line;
      flagged = false;
    } else if (section === "## Sources") {
      if (line.startsWith("⚠ disputed: ")) continue;
    } else if (section === "## Key facts") {
      if (line.startsWith("- **")) {
        fact++;
        flagged = false;
      } else {
        if (line.startsWith("  - ")) {
          flagged = !!pack.facts[fact]?.properties.some((p) => p.contested && !("history" in p) && line.startsWith(`  - ${p.key}: `));
        }
        // a value may run over several lines: the word is at the end of the last one
        if (flagged && CONTESTED.test(line)) {
          line = line.replace(CONTESTED, "");
          flagged = false;
        }
      }
    }
    out.push(line);
  }
  return out.join("\n");
}

export function visibleContextPack(r: { pack: ContextPack; markdown?: string | null }): { pack: ContextPack; markdown: string } {
  const markdown = r.markdown ?? "";
  if (conflictsShown()) return { pack: r.pack, markdown };
  return {
    pack: {
      ...r.pack,
      facts: (r.pack.facts ?? []).map((f) => ({ ...f, properties: f.properties.map((p) => ({ ...p, contested: false })) })),
      sources: (r.pack.sources ?? []).map((s) => {
        const { disputed: _disputed, ...rest } = s as typeof s & { disputed?: unknown };
        return rest;
      }),
    },
    markdown: withoutDisputes(markdown, r.pack),
  };
}
