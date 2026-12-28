// cg50 — Calls (pure helpers): titles, durations, who was on the call, turns, the digest sentence.
import { describe, expect, it } from "vitest";
import {
  callTitle, dateText, differenceText, digestEmpty, durationText, groupTurns, isCallId, lineMatches,
  metaText, participantsText, speakerSlots, type CallLine, type DigestDifference, type CallRow, jobsForMemory, jobDestination, type TranscribeJob } from "../src/lib/calls";
import { digest, get, list } from "../src/mocks/calls";
import { KIND_ICON, KIND_TONE, headline, type ChangeSet } from "../src/lib/whatChanged";

const row = list().calls[0];
const L = (n: number, speaker: string, ts = "00:05"): CallLine => ({ n, ts, start_s: n, speaker, text: `t${n}`, locator: `${ts} · ${speaker}` });

describe("call row text", () => {
  it("title falls back to the file name, then to Call", () => {
    expect(callTitle(row)).toBe("Harbor Foods management call");
    expect(callTitle({ title: "", doc_id: "dir/2026-09-14 call.vtt" })).toBe("2026-09-14 call");
    expect(callTitle({ title: " ", doc_id: "" })).toBe("Call");
    expect(callTitle(null)).toBe("Call");
  });
  it("durations in words", () => {
    expect(durationText(2832)).toBe("47 min");
    expect(durationText(3900)).toBe("1 h 5 min");
    expect(durationText(7200)).toBe("2 h");
    expect(durationText(20)).toBe("under a minute");
    expect(durationText(null)).toBe("");
    expect(durationText(Number.NaN)).toBe("");
  });
  it("participants and meta", () => {
    expect(participantsText(row, 2)).toBe("Dana Kline, Marcus Webb and 1 more");
    expect(participantsText(row, 5)).toBe("Dana Kline, Marcus Webb, Priya Rao");
    expect(participantsText({ participants: [] })).toBe("");
    expect(metaText(row)).toBe("5 min · Teams · 3 speakers");
  });
  it("an undated call says so, never a guess", () => {
    expect(dateText(row)).toBe("14 Sep 2026");
    expect(dateText({ date: null })).toBe("Undated");
    expect(dateText({ date: "  " })).toBe("Undated");
  });
  it("knows a call from a document", () => {
    expect(isCallId(row.doc_id, [row])).toBe(true);
    expect(isCallId("CIM.pdf", [row])).toBe(false);
    expect(isCallId(null, [row])).toBe(false);
  });
});

describe("transcript turns", () => {
  it("consecutive lines of one speaker are one turn; each line keeps its minute", () => {
    const t = groupTurns([L(1, "A"), L(2, "A", "00:30"), L(3, "B"), L(4, "A")]);
    expect(t.map((x) => [x.speaker, x.lines.length])).toEqual([["A", 2], ["B", 1], ["A", 1]]);
    expect(t[0].lines[1].ts).toBe("00:30");
    expect(groupTurns([])).toEqual([]);
  });
  it("a colour slot per speaker in order of first appearance, wrapping at six", () => {
    const m = speakerSlots(["a", "b", "a", "c", "d", "e", "f", "g"].map((s, i) => L(i, s)));
    expect(m.get("a")).toBe(0);
    expect(m.get("c")).toBe(2);
    expect(m.get("g")).toBe(0);
  });
  it("find matches words and speakers, case-insensitively, and nothing for an empty box", () => {
    const l = get().lines[1];
    expect(lineMatches(l, "CHURN")).toBe(true);
    expect(lineMatches(l, "dana")).toBe(true);
    expect(lineMatches(l, "  ")).toBe(false);
    expect(lineMatches(l, "zzz")).toBe(false);
  });
});

describe("digest", () => {
  it("a difference names both sides and does not say which is right", () => {
    const d = digest().differences[0];
    expect(differenceText(d)).toBe("Said on the call by Dana Kline: churn 8.2%; Harbor Foods CIM says 5.1%. The document stands until confirmed.");
    expect(differenceText(d)).not.toMatch(/wrong|error|incorrect/i);
  });
  it("empty means no figures, decisions, actions or differences", () => {
    expect(digestEmpty(null)).toBe(true);
    expect(digestEmpty({ ...digest(), figures: [], decisions: [], action_items: [], differences: [] })).toBe(true);
    expect(digestEmpty(digest())).toBe(false);
  });
  it("every line in the mock call carries a locator that reads minute · speaker", () => {
    for (const l of get().lines) expect(l.locator).toBe(`${l.ts} · ${l.speaker}`);
  });
});

describe("what changed knows the call kinds", () => {
  it("each call line kind has an icon and a tone", () => {
    for (const k of ["call", "call_difference", "call_decision", "call_action"] as const) {
      expect(KIND_ICON[k]).toBeTruthy();
      expect(KIND_TONE[k]).toBeTruthy();
    }
  });
  it("the headline counts differences from a call", () => {
    const cs: ChangeSet = { import_id: "i", first_event_id: 1, more: 0, conflicts_checked: true,
      documents: [{ doc_id: "c.vtt", name: "c" }], counts: { call_differences: 2 }, lines: [] };
    expect(headline(cs)).toBe("c: 2 differences from a call");
  });
});

// ── cg81: checked links, periods, suggestions ─────────────────────────────────────────────────────
import { confText as confText81, differenceText as differenceText81, periodNoteText } from "../src/lib/calls";

describe("cg81 call quality text", () => {
  it("says a call figure was said, and that the document stands", () => {
    const t = differenceText81({
      measure: "churn", label: "churn",
      call: { value: 8.2, text: "8.2%", speaker: "Dana Kline", ts: "00:21", locator: "", quote: "", period: "FY25" },
      document: { doc_id: "d", document: "Harbor CIM", text: "5.1%", period: "no period stated" },
    });
    expect(t).toContain("Said on the call by Dana Kline");
    expect(t).toContain("(FY25)");
    expect(t).not.toContain("no period stated");
    expect(t).toContain("The document stands until confirmed");
  });
  it("shows both periods of a pair that was not compared", () => {
    const t = periodNoteText({
      label: "cloud cost", why: "different periods",
      call: { text: "50%", ts: "00:10", speaker: "Dana Kline", locator: "", period: "over several years" },
      document: { doc_id: "d", document: "Cost review", text: "12%", period: "FY24" },
    });
    expect(t).toContain("over several years");
    expect(t).toContain("FY24");
    expect(t).toContain("not a conflict");
  });
  it("shows a confidence as a percentage", () => {
    expect(confText81(0.854)).toBe("85%");
    expect(confText81(2)).toBe("100%");
  });
});

describe("recordings queue belongs to a project", () => {
  const job = (id: string, state: TranscribeJob["state"], profile: string | null): TranscribeJob =>
    ({ id, name: id, state, progress: 0, stage: "", created_at: 1, profile });

  it("keeps a finished recording in its own project only", () => {
    const jobs = [job("here", "done", "Harbor"), job("there", "done", "Delta"),
      job("failed-there", "failed", "Delta"), job("stopped-there", "cancelled", "Delta")];
    expect(jobsForMemory(jobs, "Harbor").map((j) => j.id)).toEqual(["here"]);
    expect(jobsForMemory(jobs, "Delta").map((j) => j.id)).toEqual(["there", "failed-there", "stopped-there"]);
  });

  it("keeps running work visible everywhere, because the queue is shared by the whole Mac", () => {
    for (const s of ["queued", "waiting_memory", "transcribing", "saving"] as const)
      expect(jobsForMemory([job("run", s, "Delta")], "Harbor").map((j) => j.id)).toEqual(["run"]);
  });

  it("does not hide a job it cannot place", () => {
    expect(jobsForMemory([job("old", "done", null)], "Harbor")).toHaveLength(1);
    expect(jobsForMemory([job("x", "done", "Delta")], null)).toHaveLength(1);
  });

  it("names the destination only when it is another project", () => {
    expect(jobDestination(job("a", "transcribing", "Delta"), "Harbor")).toBe("Going to Delta");
    expect(jobDestination(job("b", "transcribing", "Harbor"), "Harbor")).toBeNull();
    expect(jobDestination(job("c", "transcribing", null), "Harbor")).toBeNull();
    expect(jobDestination(job("d", "transcribing", "Delta"), null)).toBeNull();
  });
});

describe("a figure that may be misheard", () => {
  const diff = (may_be_misheard?: boolean) => ({
    measure: "ebitda", label: "EBITDA", may_be_misheard,
    call: { value: 61e6, text: "$61 million", speaker: "Dana", ts: "01:00", locator: "", quote: "" },
    document: { doc_id: "a", document: "CIM", text: "$6.1 million" },
  }) as DigestDifference;

  it("says to check the recording only when the pair looks like a slip", () => {
    expect(differenceText(diff(true))).toContain("transcription slip");
    expect(differenceText(diff(false))).not.toContain("transcription slip");
  });
});
