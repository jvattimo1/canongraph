// Graph 2.0 D2 FIX ROUND 1 (I1): conflicts about MENTIONS (names that are not graph nodes) are out
// of the default list and of every count; the Conflicts screen's "Also show conflicts about
// mentions" filter lists them, with its own count.
import { describe, expect, it } from "vitest";
import { conflictsPath, mentionsFilter, type ConflictListing } from "../src/lib/conflicts";

const listing = (over: Partial<ConflictListing>): ConflictListing =>
  ({ groups: [], count: 0, total: 0, by_verdict: {}, ...over }) as ConflictListing;

describe("conflicts about mentions", () => {
  it("asks for them only when the filter is on", () => {
    expect(conflictsPath({ mentions: true })).toBe("/api/v1/conflicts?mentions=1&limit=200");
    expect(conflictsPath({ mentions: false })).toBe("/api/v1/conflicts?limit=200");
  });

  it("offers the filter with its own count, and only when there is something to show", () => {
    expect(mentionsFilter(listing({ about_mentions: 0 }), false)).toBeNull();
    expect(mentionsFilter(null, false)).toBeNull();
    expect(mentionsFilter(listing({ about_mentions: 156 }), false)).toEqual({ count: 156, on: false, label: "Also show conflicts about mentions" });
    // on: stays offered (to turn it off) even when the count fell to zero
    expect(mentionsFilter(listing({ about_mentions: 0 }), true)).toEqual({ count: 0, on: true, label: "Also show conflicts about mentions" });
    // an older engine without the field: nothing to offer
    expect(mentionsFilter(listing({}), false)).toBeNull();
  });
});
