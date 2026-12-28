// cg80 review round 2: the core move is told with a one-click restore (I7); an automatic-merge
// entry lists its merges (I5). Fictional names.
import { describe, expect, it } from "vitest";
import { schemaFeedItem, schemaUndoWhat, feedItem } from "../src/lib/autopilot";

describe("cg80 review", () => {
  it("shows a move onto the core with what stopped being tagged, and restore", () => {
    const a = { change_id: 7, kind: "core_moved", summary: "x", reason: "cg80 (quiet:task,place; added:contract)", at: null, undoable: true, quieted: ["task", "place"] };
    const it0 = schemaFeedItem(a);
    expect(it0.title).toMatch(/Simplified/);
    expect(it0.parts[0]).toMatch(/tasks/i);
    expect(it0.parts[0]).toMatch(/nothing was deleted/);
    expect(it0.undo?.available).toBe(true);
    expect(it0.tone).toBe("warn");
    expect(schemaUndoWhat(a)).toMatch(/again/);
  });

  it("keeps an identity entry's merges on the feed item", () => {
    const e = { group_id: "identity:9", kind: "identity", title: "Folded 2 names", counts: {}, at: null, first_event_id: 1, last_event_id: 3, event_ids: [1, 2, 3], undo: { available: true, event_ids: [], proposal_ids: [] }, merges: [{ event_id: 1, entity_type: "organization", loser: "Ondrava Inc.", winner: "Ondrava Incorporated" }] };
    const it0 = feedItem(e);
    expect(it0.entry?.merges?.[0].event_id).toBe(1);
  });
});
