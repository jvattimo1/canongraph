// cg52 — recordings: queue wording, the transcription store against a fake engine, the mock engine.
import { beforeEach, describe, expect, it } from "vitest";
import { setTransport, type Transport } from "../src/lib/transport";
import { CallsStore } from "../src/lib/stores/calls.svelte";
import {
  bytesText, isGenericSpeaker, isRecordingName, jobActive, jobLine, jobsOrdered, labelOf,
  type TranscribeJob,
} from "../src/lib/calls";
import { CALL_TRANSCRIPTION_CREDIT } from "../src/lib/about";
import { transcription, tx, setTranscription, transcribe } from "../src/mocks/calls";

const J = (over: Partial<TranscribeJob>): TranscribeJob => ({
  id: "a", name: "deal call.m4a", state: "queued", progress: 0, stage: "", created_at: 1, ...over,
});

describe("recordings", () => {
  it("knows a recording from a transcript", () => {
    for (const n of ["a.m4a", "A.MP3", "x.wav", "c.mp4", "d.MOV", "e.webm", "f.opus"]) expect(isRecordingName(n)).toBe(true);
    for (const n of ["a.vtt", "b.docx", "call.txt", "notes.m4a.txt", "m4a"]) expect(isRecordingName(n)).toBe(false);
  });
  it("sizes in words", () => {
    expect(bytesText(521_257_416)).toBe("521 MB");
    expect(bytesText(1_200_000_000)).toBe("1.2 GB");
    expect(bytesText(0)).toBe("");
  });
  it("a job says what it is doing", () => {
    expect(jobLine(J({ state: "queued" }))).toBe("Waiting its turn");
    expect(jobLine(J({ state: "transcribing", progress: 0.42, stage: "Transcribing" }))).toBe("Transcribing · 42%");
    expect(jobLine(J({ state: "waiting_memory", stage: "Waiting for memory (3.1 GB free, 8 GB needed)" }))).toMatch(/Waiting for memory/);
    expect(jobLine(J({ state: "done", speakers: 2, audio_s: 2832 }))).toBe("Done · 2 speakers · 47 min");
    expect(jobLine(J({ state: "failed", error: "no speech was found in this recording" }))).toBe("no speech was found in this recording");
    expect(jobLine(J({ state: "failed" }))).toBe("Could not be transcribed");
    expect(jobLine(J({ state: "cancelled" }))).toBe("Cancelled");
  });
  it("running first, then waiting in order, then finished newest first", () => {
    const list = [
      J({ id: "done1", state: "done", created_at: 1 }), J({ id: "q2", state: "queued", created_at: 5 }),
      J({ id: "run", state: "transcribing", created_at: 3 }), J({ id: "q1", state: "queued", created_at: 4 }),
      J({ id: "done2", state: "failed", created_at: 9 }),
    ];
    expect(jobsOrdered(list).map((j) => j.id)).toEqual(["run", "q1", "q2", "done2", "done1"]);
    expect(jobActive(J({ state: "saving" }))).toBe(true);
    expect(jobActive(J({ state: "done" }))).toBe(false);
  });
  it("tells a made-up label from a name", () => {
    expect(isGenericSpeaker("Speaker 12")).toBe(true);
    expect(isGenericSpeaker("speaker 2")).toBe(true);
    expect(isGenericSpeaker("Dana Kline")).toBe(false);
    const audio = { speakers: [{ label: "Speaker 1", name: "Dana Kline" }, { label: "Speaker 2", name: null }] };
    expect(labelOf("Dana Kline", audio)).toBe("Speaker 1");
    expect(labelOf("Speaker 2", audio)).toBe("Speaker 2");
    expect(labelOf("Nobody", audio)).toBeNull();
  });
  it("About carries the attribution CC BY 4.0 asks for", () => {
    expect(CALL_TRANSCRIPTION_CREDIT).toContain("NVIDIA Parakeet TDT 0.6B v3");
    expect(CALL_TRANSCRIPTION_CREDIT).toContain("CC-BY-4.0");
    expect(CALL_TRANSCRIPTION_CREDIT).toContain("nvidia/parakeet-tdt-0.6b-v3");
  });
});

// ── the store, driven through a fake engine ──────────────────────────────────────────────────
type Req = { path: string; body?: unknown };
const seen: Req[] = [];
function engine(): Transport {
  return {
    kind: "mock",
    async invoke<T>(_cmd: string, args?: Record<string, unknown>) {
      const path = String(args?.path);
      const body = args?.body;
      seen.push({ path, body });
      if (path === "/api/v1/calls/transcription") return (body ? setTranscription(body as never) : transcription()) as T;
      if (path === "/api/v1/calls/transcription/remove") { tx.installed = false; tx.enabled = false; return transcription() as T; }
      if (path === "/api/v1/calls/transcribe") return transcribe((body as { paths: string[] }).paths) as T;
      if (path === "/api/v1/calls/transcribe/job") { tx.jobs = []; return { cleared: 1 } as T; }
      if (path.startsWith("/api/v1/calls/speakers"))
        return { doc_id: "x", label: "Speaker 1", name: "Dana Kline", match: null, speakers: [{ label: "Speaker 1", name: "Dana Kline", turns: 1, seconds: 1, match: null, entity_id: null }] } as T;
      if (path.startsWith("/api/v1/calls/get")) return { doc_id: "x", title: "t", participants: [], lines: [], turns_total: 0, more: 0 } as T;
      if (path.startsWith("/api/v1/calls/digest")) return { doc_id: "x", figures: [], decisions: [], action_items: [], differences: [], agree: 0, figures_total: 0, counts: { figures: 0, decisions: 0, action_items: 0, differences: 0 } } as T;
      if (path.startsWith("/api/v1/calls")) return { calls: [], total: 0 } as T;
      throw new Error("404: not found");
    },
    listen() {},
    onDragDrop() {},
  };
}

describe("transcription store", () => {
  beforeEach(() => {
    seen.length = 0;
    tx.enabled = false; tx.installed = false; tx.keep_audio = false; tx.dl = 0; tx.jobs = [];
    setTransport(engine());
  });

  it("starts off, then enabling downloads and turns it on", async () => {
    const s = new CallsStore();
    await s.loadTx();
    expect(s.tx?.enabled).toBe(false);
    expect(s.tx?.download_bytes).toBeGreaterThan(5e8);
    await s.setEnabled(true);
    expect(s.tx?.enabled).toBe(true);
    expect(seen.some((r) => r.path === "/api/v1/calls/transcription" && (r.body as { enabled?: boolean })?.enabled === true)).toBe(true);
  });

  it("queues recordings and shows them as jobs", async () => {
    const s = new CallsStore();
    await s.setEnabled(true);
    await s.transcribe(["/Users/x/Harbor call.m4a"]);
    expect(s.jobs.map((j) => j.name)).toEqual(["Harbor call.m4a"]);
    expect(s.busyJobs).toBe(1);
    await s.clearJobs();
    expect(s.jobs).toEqual([]);
  });

  it("naming a speaker posts the label and the name, then re-reads the call", async () => {
    const s = new CallsStore();
    s.selected = "x";
    expect(await s.nameSpeaker("Speaker 1", "Dana Kline")).toBe(true);
    const post = seen.find((r) => r.path === "/api/v1/calls/speakers" && r.body);
    expect(post?.body).toEqual({ id: "x", label: "Speaker 1", name: "Dana Kline" });
    expect(seen.some((r) => r.path.startsWith("/api/v1/calls/get"))).toBe(true);
    expect(s.naming).toBeNull();
  });

  it("keeps a failure's words for the screen", async () => {
    setTransport({ ...engine(), async invoke() { throw new Error("400: no speaker 'Speaker 9' in this call"); } });
    const s = new CallsStore();
    s.selected = "x";
    expect(await s.nameSpeaker("Speaker 9", "X")).toBe(false);
    expect(s.nameError).toMatch(/no speaker/);
  });
});
