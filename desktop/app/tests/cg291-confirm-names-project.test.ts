// cg291 — the native "not a call" question names the call's project when it is not the open one. The page already
// sends `project` (cg281); the shell reads that one field, cleaned like every name, and never a title.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const rs = readFileSync("../src-tauri/src/confirm.rs", "utf8");
const block = rs.split('route: "POST /api/v1/calls/not-a-call"')[1].split("Sentence {")[0];

describe("the not-a-call confirmation", () => {
  it("takes the project from the body and names it in the sentence", () => {
    expect(block).toContain('target: Target::Body("project")');
    expect(block).toContain('with_name: "Stop treating this call of the project {} as a call?"');
    expect(block).toContain('without_name: "Stop treating this call as a call?"');
  });
  it("still reads no title or label the page could choose", () => {
    expect(block).not.toMatch(/Body\("(title|label|name)"\)/);
  });
  it("the shell's own test covers the named and the unnamed sentence", () => {
    expect(rs).toContain("Stop treating this call of the project “Tidewater” as a call?");
  });
});
