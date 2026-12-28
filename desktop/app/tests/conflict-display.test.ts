// cg34 — a conflict value is shown formatted ("$19,869") and keeps its exact figure for a tooltip;
// resolving keeps the EXACT value. Deliberate break (applied, failed, reverted): `shown` returning
// `v.value` fails the display tests; keepAction sending the display as keepValue fails the last.
import { describe, expect, it } from "vitest";
import { exactTitle, keepAction, questionActions, shown, updateSentence, type Conflict, type ConflictQuestion } from "../src/lib/conflicts";

const v = { value: "19869.0218691781", display: "$19,869", forms: ["19869.0218691781"], forms_display: ["$19,869"], sources: [], documents: 1 };

describe("conflict value display", () => {
  it("shows the engine's formatted value and falls back to the stated one", () => {
    expect(shown(v)).toBe("$19,869");
    expect(shown({ value: "Chief Business Officer" })).toBe("Chief Business Officer");
    expect(shown(null)).toBe("");
  });
  it("offers the exact figure as a tooltip only when it differs", () => {
    expect(exactTitle(v)).toBe("Exact value: 19869.0218691781");
    expect(exactTitle({ value: "12%", display: "12%" })).toBeUndefined();
    expect(exactTitle({ value: "x" })).toBeUndefined();
  });
  it("the update sentence reads formatted values", () => {
    const c = { current: 1, sides: [{ ...v, document_date: "2025-09" }, { value: "54771247.51479376", display: "$54.8M", document_date: "2026-04" }] } as unknown as Conflict;
    expect(updateSentence(c)).toBe("updated from $19,869 (2025-09) to $54.8M (2026-04)");
  });
  it("answers name the readable value in words but resolve on the exact one", () => {
    const q = { aspect: "arr", recommended: 0, values: [v, { value: "54771247.51479376", display: "$54.8M", forms: [], sources: [], documents: 1 }] } as unknown as ConflictQuestion;
    const main = questionActions(q).main[0];
    expect(main.explain).toContain("“$19,869”");
    expect(main.keepValue).toBe("19869.0218691781");
    const k = keepAction(q.values[1], q.aspect);
    expect(k.label).toBe("Keep “$54.8M”");
    expect(k.keepValue).toBe("54771247.51479376");
  });
});
