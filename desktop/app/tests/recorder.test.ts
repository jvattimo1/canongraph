// calls2b — live recording: the pure helpers, the recorder store against a fake shell + engine,
// and the mock recorder the browser preview draws.
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it } from "vitest";
import { setTransport, type Transport } from "../src/lib/transport";
import { RecorderStore } from "../src/lib/stores/recorder.svelte";
import {
  CONSENT_POINTS, LAYOUTS, modelWritesFor, cannotRecord, clockText, defaultTitle, layoutLabel, liveLine, liveTurns, localDate, meterBars,
  notesOrdered, ownerDue, parseAttendees, pendingLine, summaryEmpty, silenceWarning, summarySource, trackHint,
  type LiveTranscript, type RecSettings, type RecStatus, type TrackStatus,
} from "../src/lib/recorder";
import * as MOCK from "../src/mocks/recorder";

const SETTINGS: RecSettings = {
  enabled: true, consent_ack_at: 1789394585, user_name: "Priya Rao", live_transcript: true, shortcut: true, calendar: false, mic_offer: true,
  summary_model: "haiku", summary_budget_usd: 0.5, keep_audio: false,
  transcription: { enabled: true, installed: true }, claude: { ready: false, why: "not signed in" },
  writer: { choice: null, provider: null, source: "none", label: "Built-in (no model)", agreed: [], builtin_label: "Built-in (no model)" },
  unfiled: { no_model: false, daily_limit: 40 },
  memory: { instructions: "", layout: "management", no_model: false }, layouts: [],
};
const T = (over: Partial<TrackStatus> = {}): TrackStatus => ({
  running: true, level: 0.5, heard: true, device: "MacBook Pro Microphone", error: null, seconds: 30, chunks: 2, dropped_blocks: 0, ...over,
});

describe("recording helpers", () => {
  it("clock and meter", () => {
    expect(clockText(0)).toBe("00:00");
    expect(clockText(754.9)).toBe("12:34");
    expect(clockText(3725)).toBe("1:02:05");
    expect(clockText(null)).toBe("00:00");
    expect(meterBars(0, 12)).toBe(0);
    expect(meterBars(0.5, 12)).toBe(6);
    expect(meterBars(3, 12)).toBe(12);
  });
  it("titles and attendees", () => {
    const at = new Date(2026, 8, 14, 14, 3);
    expect(defaultTitle([], "Harbor Foods — weekly", at)).toBe("Harbor Foods — weekly");
    expect(defaultTitle(["Dana Kline"], null, at)).toBe("Call with Dana Kline");
    expect(defaultTitle(["Dana Kline", "Marcus Webb"], null, at)).toBe("Call with Dana Kline and Marcus Webb");
    expect(defaultTitle(["A", "B", "C"], "", at)).toBe("Call with A and 2 others");
    expect(defaultTitle([], null, at)).toBe("Call 14:03");
    expect(localDate(at)).toBe("2026-09-14");
    expect(parseAttendees("Dana Kline, Marcus Webb;  Dana Kline\n")).toEqual(["Dana Kline", "Marcus Webb"]);
  });
  it("says why it cannot record, in order", () => {
    expect(cannotRecord(null, "idle")).toBe("Loading…");
    expect(cannotRecord({ ...SETTINGS, enabled: false }, "idle")).toMatch(/Recording is off/);
    expect(cannotRecord({ ...SETTINGS, transcription: { enabled: false, installed: true } }, "idle")).toMatch(/transcription/);
    expect(cannotRecord({ ...SETTINGS, consent_ack_at: null }, "idle")).toMatch(/consent/);
    expect(cannotRecord(SETTINGS, "stopping")).toMatch(/still being saved/);
    expect(cannotRecord(SETTINGS, "idle")).toBeNull();
  });
  it("warns when the others' side is exact silence, and not otherwise", () => {
    expect(silenceWarning(T())).toBeNull();
    expect(silenceWarning(T({ silent_s: 0 }))).toBeNull();
    expect(silenceWarning(T({ silent_s: null }))).toBeNull();
    expect(silenceWarning(T({ silent_s: 24 }))).toBe("No sound from the others for 24 seconds. Check which speaker or headset the call is using.");
    expect(silenceWarning(T({ silent_s: 1 }))).toMatch(/for 1 second\./);
    // a track that is not running shows its error instead
    expect(silenceWarning(T({ silent_s: 30, error: "the Mac's sound device did not appear" }))).toBeNull();
    // sound arriving clears it: the shell sends no number again
    expect(silenceWarning({ ...T({ silent_s: 30 }), silent_s: undefined })).toBeNull();
  });
  it("the recording card draws the warning beside the Others bar only", () => {
    const src = readFileSync("src/components/RecordPanel.svelte", "utf8");
    expect(src).toMatch(/m\.k === "system" && silenceWarning\(m\.t\)/);
    expect(src).toMatch(/no-sound-warning/);
  });
  it("track hints: errors, permissions, silence", () => {
    const perms = { microphone: "granted", system_audio: "unknown", system_audio_supported: true, macos: "15.4", calendar: "unknown" } as const;
    expect(trackHint("mic", T(), 60, perms)).toBeNull();
    expect(trackHint("mic", T({ error: "no microphone is available" }), 1, perms)).toBe("no microphone is available");
    expect(trackHint("mic", T(), 5, { ...perms, microphone: "denied" })).toMatch(/not allowed/);
    expect(trackHint("system", T(), 5, { ...perms, system_audio_supported: false })).toMatch(/14\.4/);
    expect(trackHint("system", T({ heard: false }), 10, perms)).toBeNull();
    expect(trackHint("system", T({ heard: false }), 25, perms)).toMatch(/System Audio Recording/);
    expect(trackHint("mic", T({ heard: false }), 25, perms)).toMatch(/microphone/);
  });
  it("live transcript as turns, and the line under it", () => {
    const segs = [
      { track: "system", speaker: "Others", start_s: 10, end_s: 14, text: "Churn was 8.2 percent." },
      { track: "mic", speaker: "Priya Rao", start_s: 1, end_s: 5, text: "Can we start with churn?" },
      { track: "system", speaker: "Others", start_s: 16, end_s: 20, text: "Trending down." },
      { track: "system", speaker: "Others", start_s: 40, end_s: 44, text: "Next topic." },
    ] as const;
    const t = liveTurns([...segs]);
    expect(t.map((x) => x.speaker)).toEqual(["Priya Rao", "Others", "Others"]);
    expect(t[1].text).toBe("Churn was 8.2 percent. Trending down.");
    const L = (over: Partial<LiveTranscript>): LiveTranscript => ({ session: "s", state: "running", note: null, segments: [], segments_total: 0, behind_chunks: 0, chunk_secs: 15, ...over });
    expect(liveLine(null, "recording")).toMatch(/20 seconds/);
    expect(liveLine(L({}), "recording")).toMatch(/Listening/);
    expect(liveLine(L({ segments: [...segs], behind_chunks: 3 }), "recording")).toMatch(/3 pieces behind/);
    expect(liveLine(L({ state: "unavailable", note: "turn on call transcription" }), "recording")).toBe("turn on call transcription");
    expect(liveLine(L({ state: "off" }), "recording")).toMatch(/off/);
  });
  it("summary words", () => {
    expect(LAYOUTS.map((l) => l.key)).toEqual(["auto", "management", "expert", "customer", "internal"]);
    expect(layoutLabel("internal")).toBe("Internal / IC discussion");
    expect(layoutLabel("nope")).toBe("Auto");
    expect(summarySource({ engine: "rules", model: null })).toMatch(/rules, on this Mac/);
    expect(summarySource({ engine: "claude", model: "haiku", cost_usd: 0.0123 })).toBe("Written by Claude (haiku) · $0.012");
    expect(ownerDue({ text: "x", ts: "00:01", owner: "Dana Kline", due: "by Friday" })).toBe("Dana Kline · by Friday");
    expect(ownerDue({ text: "x", ts: "00:01" })).toBe("");
    expect(summaryEmpty(null)).toBe(true);
    expect(summaryEmpty({ title: "t", layout: "auto", layout_used: "management", highlights: [], decisions: [], action_items: [], figures: [], open_questions: [{ text: "q", ts: "00:01" }] })).toBe(false);
    expect(notesOrdered([{ id: "b", at_s: 30, text: "b" }, { id: "a", at_s: 5, text: "a" }]).map((n) => n.id)).toEqual(["a", "b"]);
    expect(pendingLine({ title: "Harbor call", duration_s: 754, state: "interrupted", local_date: "2026-09-14" })).toBe("Harbor call — 2026-09-14 · 12:34 · interrupted (the app quit)");
  });
  it("the consent notice says laws differ, tell everyone, and what leaves the Mac", () => {
    const all = CONSENT_POINTS.join(" ");
    expect(all).toMatch(/laws differ/i);
    expect(all).toMatch(/everyone on the call must agree/);
    expect(all).toMatch(/No bot joins/);
    expect(all).toMatch(/only thing that can leave the Mac/);
  });
});

// ── the store, against a fake shell + engine ──────────────────────────────────────────────────

describe("RecorderStore", () => {
  let calls: { cmd: string; args?: Record<string, unknown> }[];
  let listeners: Map<string, (p: unknown) => void>;
  let status: RecStatus;
  let settings: RecSettings;

  function fake(): Transport {
    return {
      kind: "mock",
      async invoke<T>(cmd: string, args?: Record<string, unknown>) {
        calls.push({ cmd, args });
        if (cmd === "cg_call") {
          const path = String(args?.path);
          if (path.startsWith("/api/v1/calls/recording/settings")) {
            if (args?.body) settings = { ...settings, ...(args.body as object), consent_ack_at: (args.body as { consent_ack?: boolean }).consent_ack ? 1 : settings.consent_ack_at };
            return settings as T;
          }
          if (path.startsWith("/api/v1/calls/recording/finish")) return { job: { id: "j1", state: "queued", name: "x" }, session: "s" } as T;
          if (path.startsWith("/api/v1/calls/recording/live")) return { session: "s", state: "running", note: null, segments: [], segments_total: 0, behind_chunks: 0, chunk_secs: 15 } as T;
          if (path.startsWith("/api/v1/calls/transcription")) return { jobs: [] } as T;
          return {} as T;
        }
        if (cmd === "cg_rec_status") return status as T;
        if (cmd === "cg_rec_pending") return [] as T;
        if (cmd === "cg_rec_permissions") return { microphone: "granted", system_audio_supported: true } as T;
        if (cmd === "cg_rec_start") {
          status = { ...status, phase: "recording", session_id: "20260914-140305-a1b2c3", title: (args?.args as { title: string }).title };
          return status as T;
        }
        if (cmd === "cg_rec_note") return { id: "n1", at_s: (args?.atS as number) ?? 3, text: String(args?.text) } as T;
        if (cmd === "cg_rec_stop") return { id: "20260914-140305-a1b2c3" } as T;
        return null as T;
      },
      listen(ev, cb) {
        listeners.set(ev, cb);
      },
      onDragDrop() {},
    };
  }

  beforeEach(() => {
    calls = [];
    listeners = new Map();
    status = { phase: "idle", session_id: null, title: null, memory: null, layout: null, consent_told: false, elapsed_s: 0, mic: null, system: null, notes: 0, shortcut: null, calendar: false };
    settings = { ...SETTINGS };
    setTransport(fake());
  });

  async function booted() {
    const s = new RecorderStore();
    s.start();
    await new Promise((r) => setTimeout(r, 20));
    return s;
  }

  it("listens to the shell and syncs the shortcut and calendar with the settings", async () => {
    const s = await booted();
    expect([...listeners.keys()].sort()).toEqual(["rec://call-ended", "rec://meeting", "rec://meeting-accept", "rec://shortcut", "rec://show-calls", "rec://status", "rec://stopped"]);
    expect(s.settings?.user_name).toBe("Priya Rao");
    expect(calls.find((c) => c.cmd === "cg_rec_shortcut")?.args).toEqual({ enable: true });
    expect(calls.find((c) => c.cmd === "cg_rec_calendar")?.args).toEqual({ enable: false });
    expect(calls.find((c) => c.cmd === "cg_rec_mic_watch")?.args).toEqual({ enable: true });
    expect(s.draft.layout).toBe("management");               // the project's default layout
  });

  it("says when the mute shortcut cannot be registered instead of swallowing it (cg220)", async () => {
    const s = await booted();
    const base = fake();
    setTransport({ ...base, async invoke<T>(cmd: string, args?: Record<string, unknown>) {
      if (cmd === "cg_rec_mute_shortcut" && (args as { enable?: boolean })?.enable) throw new Error("the shortcut ⌃⌥⌘M could not be registered: taken");
      return base.invoke<T>(cmd, args);
    } });
    await s.saveSettings({ mute_shortcut: true });
    expect(s.settingsError).toMatch(/could not be registered/);
  });

  it("will not record before the consent notice is read", async () => {
    settings.consent_ack_at = null;
    const s = await booted();
    await s.record();
    expect(s.error).toMatch(/consent/);
    expect(s.consentOpen).toBe(true);
    expect(calls.some((c) => c.cmd === "cg_rec_start")).toBe(false);
    await s.acknowledgeConsent();
    expect(s.consentOpen).toBe(false);
    expect(calls.some((c) => c.cmd === "cg_call" && (c.args?.body as { consent_ack?: boolean })?.consent_ack)).toBe(true);
  });

  it("starts with the form, stamps notes, and hands a stopped recording to the engine", async () => {
    const s = await booted();
    s.draft.attendees = "Dana Kline";
    s.draft.told = true;
    await s.record();
    const start = calls.find((c) => c.cmd === "cg_rec_start")!.args!.args as Record<string, unknown>;
    expect(start.title).toBe("Call with Dana Kline");
    expect(start.attendees).toEqual(["Dana Kline"]);
    expect(start.consent_told).toBe(true);
    expect(start.user_name).toBe("Priya Rao");
    expect(String(start.local_date)).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    expect(s.status.phase).toBe("recording");
    expect(await s.addNote("  Ask for the cohort file  ", 42)).toBe(true);
    expect(s.notes[0]).toEqual({ id: "n1", at_s: 42, text: "Ask for the cohort file" });
    expect(await s.addNote("   ")).toBe(false);
    listeners.get("rec://stopped")!({ id: "20260914-140305-a1b2c3", title: "Call with Dana Kline", memory: "harbor", layout: "management" });
    await new Promise((r) => setTimeout(r, 20));
    const fin = calls.find((c) => c.cmd === "cg_call" && String(c.args?.path).endsWith("/recording/finish"));
    expect(fin?.args?.body).toEqual({ session: "20260914-140305-a1b2c3", title: "Call with Dana Kline", memory: "harbor", layout: "management" });
    expect(s.status.phase).toBe("idle");
  });

  it("the shortcut starts when it can and stops when recording", async () => {
    const s = await booted();
    listeners.get("rec://shortcut")!({});
    await new Promise((r) => setTimeout(r, 20));
    expect(calls.some((c) => c.cmd === "cg_rec_start")).toBe(true);
    listeners.get("rec://status")!({ ...status, phase: "recording" });
    listeners.get("rec://shortcut")!({});
    await new Promise((r) => setTimeout(r, 20));
    expect(calls.some((c) => c.cmd === "cg_rec_stop")).toBe(true);
    expect(s.panelOpen).toBe(true);
  });

  it("accepting the pop-up opens the form and never records by itself", async () => {
    const s = await booted();
    listeners.get("rec://meeting-accept")!({ id: "mic-1", title: "", starts_at: 0, attendees: [] });
    expect(s.panelOpen).toBe(true);
    expect(calls.some((c) => c.cmd === "cg_rec_start")).toBe(false);
  });

  it("a calendar offer prefills, and never records by itself", async () => {
    const s = await booted();
    listeners.get("rec://meeting")!({ id: "e1", title: "Harbor Foods weekly", starts_at: 0, attendees: ["Dana Kline", "Marcus Webb"] });
    expect(s.meeting?.title).toBe("Harbor Foods weekly");
    expect(calls.some((c) => c.cmd === "cg_rec_start")).toBe(false);
    s.openPanel(s.meeting);
    expect(s.draft.title).toBe("Harbor Foods weekly");
    expect(s.draft.attendees).toBe("Dana Kline, Marcus Webb");
  });
});

describe("the mock recorder (browser preview)", () => {
  it("records, pauses, notes and stops", async () => {
    const events: string[] = [];
    const emit = (ev: string) => events.push(ev);
    const st = (await MOCK.invoke("cg_rec_start", { args: { title: "Harbor call", layout: "expert" } }, emit)) as RecStatus;
    expect(st.phase).toBe("recording");
    expect(((await MOCK.invoke("cg_rec_pause", {}, emit)) as RecStatus).phase).toBe("paused");
    expect(((await MOCK.invoke("cg_rec_resume", {}, emit)) as RecStatus).phase).toBe("recording");
    await MOCK.invoke("cg_rec_note", { text: "Ask about Midwest", atS: 4 }, emit);
    expect(((await MOCK.invoke("cg_rec_notes", {}, emit)) as unknown[]).length).toBe(1);
    await MOCK.invoke("cg_rec_stop", {}, emit);
    await new Promise((r) => setTimeout(r, 80));
    expect(events).toContain("rec://stopped");
    const sum = MOCK.route("/api/v1/calls/summary", undefined) as { summary: { figures: unknown[] } };
    expect(sum.summary.figures.length).toBeGreaterThan(0);
  });
});

// ── cg279: a model writes unless the project says no model ──────────────────────────────────

describe("per-project no model", () => {
  const mk = (provider: string | null, own: boolean, map?: Record<string, boolean>): RecSettings => ({
    ...SETTINGS, writer: { ...SETTINGS.writer, provider }, memory: { ...SETTINGS.memory, no_model: own }, memory_no_model: map,
  });
  it("needs a provider chosen and the project not set to no model", () => {
    expect(modelWritesFor(mk("claude-code", false), null)).toBe(true);
    expect(modelWritesFor(mk("claude-code", true), null)).toBe(false);
    expect(modelWritesFor(mk(null, false), null)).toBe(false);
    expect(modelWritesFor(null, null)).toBe(false);
  });
  it("answers for the project a call is filed in, not the open one", () => {
    const s = mk("claude-code", false, { open: false, other: true });
    expect(modelWritesFor(s, "other")).toBe(false);
    expect(modelWritesFor(s, "open")).toBe(true);
  });
  it("the mock records the choice and the agreement, and one project's no model", () => {
    const before = MOCK.route("/api/v1/calls/recording/settings", undefined) as RecSettings;
    expect(before.memory.no_model).toBe(false);
    expect(before.writer.choice).toBeNull();
    const after = MOCK.route("/api/v1/calls/recording/settings", { memory_no_model: true }) as RecSettings;
    expect(after.memory.no_model).toBe(true);
    MOCK.route("/api/v1/calls/recording/settings", { memory_no_model: false });
  });
  it("the screens show the choice, the disclosure, the no-model switch and what was sent", () => {
    const rs = readFileSync("src/components/RecordingSettings.svelte", "utf8");
    expect(rs).toMatch(/data-testid="memory-no-model"/);
    expect(rs).toMatch(/memory_no_model/);
    expect(rs).toMatch(/pendingDisclosure\.text/);
    expect(rs).toMatch(/st\.sent_line/);
    expect(readFileSync("src/components/CallSummary.svelte", "utf8")).toMatch(/data\?\.writer/);
    expect(readFileSync("src/components/RecordPanel.svelte", "utf8")).toMatch(/modelWritesFor\(R\.settings, R\.draft\.memory/);
    const rp = readFileSync("src/components/ReadingPanel.svelte", "utf8");
    expect(rp).toMatch(/st\.sent_line/);
    expect(rp).toMatch(/st\.consent\?\.text/);
  });
});
