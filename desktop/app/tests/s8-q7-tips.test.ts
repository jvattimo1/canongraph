// s8 Q7: the tutorial stops looking for tip surfaces once every tip has been seen.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { TIPS, unseenTipIds } from "../src/lib/tutorial/steps";

describe("s8 Q7 tip watcher", () => {
  it("lists only the unseen tips, and is empty once all are seen", () => {
    const ids = Object.keys(TIPS);
    expect(unseenTipIds({})).toEqual(ids);
    expect(unseenTipIds({ [ids[0]]: true })).toEqual(ids.slice(1));
    expect(unseenTipIds(Object.fromEntries(ids.map((i) => [i, true])))).toEqual([]);
  });
  it("the component feeds the look one boolean (any tip unseen) and stops it on teardown", () => {
    const src = readFileSync("src/components/tutorial/Tutorial.svelte", "utf8");
    expect(src).toMatch(/tipsPending = \$derived\(unseenTipIds\(tutorial\.p\.tipsSeen\)\.length > 0\)/);
    expect(src).toMatch(/look\.sync\(tipsPending\)/);
  });
});
