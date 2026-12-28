import { describe, expect, it } from "vitest";
import {
  engineTime,
  evidencePhrase,
  feedItem,
  groupDoc,
  historyLine,
  periodLabel,
  scopeLabel,
  schemaFeedItem,
  typePlural,
  undoWhat,
} from "../src/lib/autopilot";
import type { ActivityEntry } from "../src/lib/types";

describe("engineTime", () => {
  it("reads the engine's space-separated UTC stamp as UTC", () => {
    expect(engineTime("2026-09-26 14:33:59")).toBe("2026-09-26T14:33:59Z");
    expect(new Date(engineTime("2026-09-26 14:33:59")!).getUTCHours()).toBe(14);
  });
  it("leaves an ISO stamp with a zone alone", () => {
    expect(engineTime("2026-09-26T14:33:59+02:00")).toBe("2026-09-26T14:33:59+02:00");
    expect(engineTime(null)).toBeNull();
  });
});

describe("type names", () => {
  it("names relationships as links and pluralises unknown types", () => {
    expect(typePlural("works_at", "relationship")).toBe("“works at” links");
    expect(typePlural("api_endpoint")).toBe("Api endpoints");
    expect(typePlural("company")).toBe("Companies");
  });
});

const entry = (over: Partial<ActivityEntry>): ActivityEntry => ({
  group_id: "x:Board Minutes - Q2 2026.md:21", kind: "extract",
  title: "Added 17 tentative facts from Board Minutes - Q2 2026.md · 6 need you",
  counts: { findings: 23, auto_accepted: 17, auto: 0, tentative: 17, need_review: 6, reopened: 0 },
  at: "2026-09-26 14:33:50", first_event_id: 21, last_event_id: 60, event_ids: [21, 60],
  undo: { available: true, event_ids: [22, 23], proposal_ids: ["p1", "p2"] }, ...over,
});

describe("activity entries", () => {
  it("splits the engine title into a head and chips", () => {
    const f = feedItem(entry({}));
    expect(f.title).toBe("Added 17 tentative facts from Board Minutes - Q2 2026.md");
    expect(f.parts).toEqual(["6 need you"]);
    expect(f.needYou).toBe(6);
    expect(f.docId).toBe("Board Minutes - Q2 2026.md");
    expect(f.at).toBe("2026-09-26T14:33:50Z");
  });
  it("drops a '0 need you' chip", () => {
    expect(feedItem(entry({ title: "Added 5 tentative facts from a.csv · 0 need you" })).parts).toEqual([]);
  });
  it("says exactly what an undo reverts", () => {
    expect(undoWhat(entry({}))).toBe("Removes the 17 facts this pass added from Board Minutes - Q2 2026.md and their citations. The document itself stays.");
  });
  it("keeps colons inside a document id", () => {
    expect(groupDoc("x:notes: v2.md:14")).toBe("notes: v2.md");
    expect(groupDoc("review:4")).toBeNull();
  });
  it("describes a pack activation by its evidence", () => {
    const f = schemaFeedItem({ change_id: 3, kind: "pack_enable", summary: "pack:enable:deals", reason: "pack:enable:deals — 3 types, 2 relations (deal ×6, risk ×16)", at: "2026-09-25 10:00:00", undoable: true });
    expect(f.title).toBe("Turned on the Projects & finance pack");
    expect(f.parts).toEqual(["Found 6 projects and 16 risks"]);
    expect(evidencePhrase("api_endpoint ×14")).toBe("found 14 api endpoints");
  });
  it("names each promoted property, so parts stay distinct (each_key_duplicate)", () => {
    // DELIBERATE-BREAK (applied, failed, restored): the old unnamed "Seen on …" part made these
    // four parts identical, which crashed Activity's keyed each on the real engine.
    const f = schemaFeedItem({ change_id: 9, kind: "property_promoted", summary: "",
      reason: "property:organization.arr_usd,organization.segment — recurring undeclared properties organization.arr_usd on 6 entities / 1 documents; organization.segment on 6 entities / 1 documents",
      at: "2026-09-27 10:00:00", undoable: true });
    expect(new Set(f.parts).size).toBe(f.parts.length);
    expect(f.parts).toEqual(["arr usd: seen on 6 organizations across 1 document",
      "segment: seen on 6 organizations across 1 document"]);
  });
});

describe("time scopes and histories", () => {
  it("formats periods", () => {
    expect(periodLabel("2026-07")).toBe("Jul 2026");
    expect(periodLabel("2026-Q2")).toBe("Q2 2026");
    expect(scopeLabel({ valid_from: "2026-07", text: "since July" })).toBe("since Jul 2026");
    expect(scopeLabel({ as_of: "2022", text: "in 2022" })).toBe("as of 2022");
  });
  it("renders a role change as one line", () => {
    expect(historyLine([
      { value: "Chief Financial Officer", current: false, trust: "confirmed", time_scope: { as_of: "2026-Q2" }, doc_ids: [] },
      { value: "Chief Operating Officer", current: true, trust: "auto", time_scope: { valid_from: "2026-07" }, doc_ids: [] },
    ])).toBe("CFO → COO since Jul 2026");
  });
});

import { policyTitle, splitTitle } from "../src/lib/autopilot";
describe("engine titles", () => {
  it("never splits inside parentheses", () => {
    expect(splitTitle("Added 18 facts from a.md (1 auto · 17 tentative) · 1 needs you")).toEqual(["Added 18 facts from a.md (1 auto · 17 tentative)", "1 needs you"]);
  });
  it("rewrites a promotion in plain words", () => {
    const e = { title: "person entitys now accept automatically — measured precision lower bound 0.9123 over 32 spot-checks", kind: "policy" } as ActivityEntry;
    expect(policyTitle(e)).toEqual({ title: "People now add on their own", parts: ["At least 91% right, measured over 32 checks"] });
  });
});



describe("undo entries keep the engine's wording", () => {
  it("shows 'Undid: …' verbatim as the head", () => {
    const f = feedItem({ group_id: "undo:9", kind: "undo", title: "Undid: Added 2 facts from Tech DD.md · 2 findings back in review", counts: { proposals: 2 }, at: null, first_event_id: 9, last_event_id: 9, event_ids: [9], undo: { available: false, event_ids: [], proposal_ids: [] } });
    expect(f.title).toBe("Undid: Added 2 facts from Tech DD.md");
    expect(f.parts).toEqual(["2 findings back in review"]);
  });
});

import { parseTableChunk } from "../src/lib/tablechunk";
describe("table chunks", () => {
  it("turns a flattened CSV passage back into rows", () => {
    const t = parseTableChunk("customer | segment | arr_usd\ncustomer: Meridian Freight | segment: Enterprise | arr_usd: 1240000\ncustomer: Tidewater Logistics | segment: Enterprise | arr_usd: 860000");
    expect(t).toEqual({ columns: ["customer", "segment", "arr_usd"], rows: [["Meridian Freight", "Enterprise", "1240000"], ["Tidewater Logistics", "Enterprise", "860000"]], partial: false });
  });
  it("leaves prose alone", () => {
    expect(parseTableChunk("Daniel Ferreira is the CFO. He joined in 2022.")).toBeNull();
    expect(parseTableChunk("Revenue | grew\nThe board met.")).toBeNull();
  });
});

describe("empty passes", () => {
  it("says a pass that added nothing is a read", () => {
    const f = feedItem({ group_id: "x:a.md:3", kind: "extract", title: "Added 0 facts from a.md · 7 need you", counts: { need_review: 7 }, at: null, first_event_id: 1, last_event_id: 3, event_ids: [], undo: { available: false, event_ids: [], proposal_ids: [] } });
    expect(f.title).toBe("Read a.md — nothing added on its own yet");
  });
});
