// cg31 — the "Since you were last here" incomplete line: real plurals, a relationship reads as a
// link, the entity named with its type. Deliberate break (applied, failed, reverted): nounPlural
// appending "s" unconditionally -> "opportunitys" and the first assertion fails.
import { describe, expect, it } from "vitest";
import { gapSentence, nounPlural } from "../src/lib/format";

describe("gap sentence", () => {
  it("says a missing relationship as a link, with a real plural", () => {
    const s = gapSentence(57, {
      name: "Deal 12", key: "name=deal 12", entity_type: "opportunity",
      missing: [{ kind: "relationship", attribute: "for_account", peers_with: 940, peers_total: 980 }],
    });
    expect(s).toBe("57 things look incomplete — opportunity “Deal 12” has no “for account” link (940 of 980 similar opportunities have one)");
    expect(s).not.toMatch(/opportunitys|has no for /);
  });
  it("says a missing property as the value it lacks", () => {
    expect(gapSentence(1, { name: "Dana Reyes", entity_type: "person", missing: [{ kind: "property", attribute: "role", peers_with: 1, peers_total: 3 }] }))
      .toBe("1 thing looks incomplete — person “Dana Reyes” has no role (1 of 3 similar people has one)");
  });
  it("falls back to the count alone", () => {
    expect(gapSentence(2, { name: null, key: null, entity_type: "x", missing: [] })).toBe("2 things look incomplete");
  });
  it("pluralises type words", () => {
    expect(["opportunity", "person", "process", "legal_entity", "company", "day", "box"].map(nounPlural))
      .toEqual(["opportunities", "people", "processes", "legal entities", "companies", "days", "boxes"]);
  });
});
