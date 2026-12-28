// cg161 — the mock briefings and the engine's output share ONE schema
// (tests/fixtures/briefing.schema.json at the repo root; the engine side is
// tests/test_cg161_briefing.py, which checks `build` output with jsonschema). A field the engine
// adds or drops that the mocks do not (or the reverse) fails one of the two.
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { SCENARIOS, scenarioBriefing } from "../src/mocks/briefing";
import { foldCaughtUp } from "../src/lib/briefing";

type Schema = Record<string, any>;
const SCHEMA: Schema = JSON.parse(readFileSync(join(__dirname, "..", "..", "..", "tests", "fixtures", "briefing.schema.json"), "utf8"));

/** The subset of JSON Schema the shared file uses: type, enum, required, properties,
 * additionalProperties: false, items, $ref into $defs. Returns the problems found. */
function check(v: unknown, s: Schema = SCHEMA, path = "$"): string[] {
  if (s.$ref) return check(v, SCHEMA.$defs[String(s.$ref).replace("#/$defs/", "")], path);
  const out: string[] = [];
  if (s.enum && !s.enum.includes(v as never)) return [`${path}: ${JSON.stringify(v)} not in ${JSON.stringify(s.enum)}`];
  if (s.type) {
    const types: string[] = Array.isArray(s.type) ? s.type : [s.type];
    const t = v === null ? "null" : Array.isArray(v) ? "array" : Number.isInteger(v) ? "integer" : typeof v;
    const ok = types.some((x) => x === t || (x === "number" && (t === "integer" || t === "number")));
    if (!ok) return [`${path}: ${t} is not ${types.join("|")}`];
    if (t === "null") return [];
  }
  if (v && typeof v === "object" && !Array.isArray(v)) {
    const o = v as Record<string, unknown>;
    for (const k of s.required ?? []) if (!(k in o)) out.push(`${path}.${k}: missing`);
    for (const [k, x] of Object.entries(o)) {
      const sub = s.properties?.[k];
      if (!sub) {
        if (s.additionalProperties === false) out.push(`${path}.${k}: not in the schema`);
        continue;
      }
      out.push(...check(x, sub, `${path}.${k}`));
    }
  }
  if (Array.isArray(v) && s.items) v.forEach((x, i) => out.push(...check(x, s.items, `${path}[${i}]`)));
  return out;
}

describe("cg161 the shared briefing schema", () => {
  it("every mock scenario validates", () => {
    for (const sc of SCENARIOS) expect(check(scenarioBriefing(sc)), sc).toEqual([]);
  });

  it("the caught-up fold validates", () => {
    expect(check(foldCaughtUp(scenarioBriefing("new"), new Date(2026, 10, 30, 12)))).toEqual([]);
  });

  it("the checker catches a wrong shape", () => {
    const b = scenarioBriefing("new") as any;
    expect(check({ ...b, extra: 1 }).length).toBeGreaterThan(0);
    expect(check({ ...b, header: { ...b.header, state: "busy" } }).length).toBeGreaterThan(0);
    expect(check({ ...b, disagrees: [{ ...b.disagrees[0], sides: [{ value: 1 }] }] }).length).toBeGreaterThan(0);
  });
});
