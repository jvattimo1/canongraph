// calls2b — the mock recorder (browser preview, fictional): the shell's cg_rec_* commands and the
// engine's recording / summary routes, so the Record panel and the summary draw without a Mac.
import type { CallSummary, LayoutKey, LiveTranscript, Permissions, RecNote, RecSettings, RecStatus, SessionManifest } from "../lib/recorder";

const LIVE_LINES: [string, "mic" | "system", string][] = [
  ["Priya Rao", "mic", "Thanks for making time, Dana. Can we start with retention?"],
  ["Others", "system", "Of course. Gross customer churn ran at 8.2 percent last year and it is trending down."],
  ["Priya Rao", "mic", "The memorandum says 5.1 percent. Is that logo churn?"],
  ["Others", "system", "That is revenue churn. I will send the cohort file by Friday."],
];

const R = {
  status: {
    phase: "idle", session_id: null, title: null, memory: null, layout: null, consent_told: false, elapsed_s: 0,
    mic: null, system: null, notes: 0, shortcut: null, calendar: false,
  } as RecStatus,
  started: 0,
  pausedAt: 0,
  pausedTotal: 0,
  notes: [] as RecNote[],
  ticker: null as ReturnType<typeof setInterval> | null,
  settings: {
    enabled: true, consent_ack_at: null, user_name: "Priya Rao", live_transcript: true, shortcut: true, calendar: false, mic_offer: true,
    summary_model: "sonnet", summary_budget_usd: 0.5, keep_audio: false,
    transcription: { enabled: true, installed: true }, claude: { ready: true, why: null },
    memory: { instructions: "", layout: "auto", no_model: false },
    writer: { choice: null, provider: "claude-code", source: "default-first", label: "Claude Code", agreed: [], builtin_label: "Built-in (no model)" },
    unfiled: { no_model: false, daily_limit: 40 },
    memory_no_model: {}, sent: null, sent_line: "Nothing has been sent from this project.",
    disclosures: {
      "claude-code": { text: "Turning this on sends each call's transcript and your notes for that call to Anthropic through your own Claude Code on this Mac. Nothing else is sent. The audio never leaves this Mac.", version: "call-summary-1", receiver: "Anthropic", needs_agreement: true },
    },
    layouts: [{ key: "auto", label: "Auto" }, { key: "management", label: "Management call" }, { key: "expert", label: "Expert call" },
      { key: "customer", label: "Customer reference" }, { key: "internal", label: "Internal / IC discussion" }],
  } as RecSettings,
  pending: [] as SessionManifest[],
};

if (typeof location !== "undefined" && new URLSearchParams(location.search).get("calls") === "live") {
  R.status = { ...R.status, phase: "recording", session_id: "20261203-110000-a1b2c3", title: "Beacon steering call", memory: null, unsorted: true, layout: "auto", consent_told: true };
  R.started = Date.now() - 754_000;
}

let muted = false;

function elapsed(): number {
  if (R.status.phase === "idle") return 0;
  const now = R.status.phase === "paused" ? R.pausedAt : Date.now();
  return Math.max(0, (now - R.started - R.pausedTotal) / 1000);
}

function track(level: number, device: string) {
  return { running: true, level: device.includes("Microphone") && muted ? 0 : level, muted: device.includes("Microphone") && muted, heard: true, device, error: null, seconds: elapsed(), chunks: Math.floor(elapsed() / 15), dropped_blocks: 0 };
}

function snapshot(): RecStatus {
  const live = R.status.phase === "recording";
  return {
    ...R.status, elapsed_s: Math.round(elapsed() * 10) / 10, notes: R.notes.length,
    mic: R.status.phase === "idle" ? null : track(live ? 0.35 + Math.random() * 0.4 : 0, "MacBook Pro Microphone"),
    system: R.status.phase === "idle" ? null : track(live ? 0.2 + Math.random() * 0.5 : 0, "All sound this Mac plays"),
    shortcut: R.settings.enabled && R.settings.shortcut ? "⌃⌥⌘R" : null,
  };
}

export async function invoke(command: string, args: Record<string, unknown> | undefined, emit: (ev: string, p: unknown) => void): Promise<unknown> {
  switch (command) {
    case "cg_rec_status":
      return snapshot();
    case "cg_rec_start": {
      const a = (args?.args ?? {}) as Record<string, unknown>;
      R.status = { ...R.status, phase: "recording", session_id: "20260914-140305-a1b2c3", title: String(a.title || "Call"),
        memory: a.unsorted ? null : (a.memory as string) ?? null, unsorted: !!a.unsorted, layout: (a.layout as RecStatus["layout"]) ?? "auto", consent_told: !!a.consent_told };
      R.started = Date.now();
      muted = false;
      R.pausedTotal = 0;
      R.notes = [];
      R.ticker = setInterval(() => emit("rec://status", snapshot()), 250);
      return snapshot();
    }
    case "cg_rec_pause":
      if (R.status.phase === "recording") { R.status.phase = "paused"; R.pausedAt = Date.now(); }
      return snapshot();
    case "cg_rec_resume":
      if (R.status.phase === "paused") { R.pausedTotal += Date.now() - R.pausedAt; R.status.phase = "recording"; }
      return snapshot();
    case "cg_rec_stop": {
      if (R.ticker) clearInterval(R.ticker);
      const m: SessionManifest = { id: R.status.session_id ?? "", title: R.status.title ?? "Call", memory: R.status.memory, unsorted: !!R.status.unsorted, layout: R.status.layout ?? "auto",
        user_name: R.settings.user_name, consent_told: R.status.consent_told, attendees: [], local_date: "2026-09-14",
        started_at: "2026-09-14T14:03:05Z", stopped_at: "2026-09-14T14:40:00Z", state: "stopped", duration_s: elapsed() };
      R.status = { ...R.status, phase: "idle", session_id: null };
      emit("rec://status", snapshot());
      setTimeout(() => emit("rec://stopped", m), 50);
      return m;
    }
    case "cg_rec_update": {
      const a = (args?.args ?? {}) as Record<string, unknown>;
      R.status = { ...R.status, ...(a.title ? { title: String(a.title) } : {}), ...(a.memory ? { memory: String(a.memory), unsorted: false } : {}),
        ...(a.unsorted === true ? { memory: null, unsorted: true } : {}),
        ...(a.layout ? { layout: a.layout as RecStatus["layout"] } : {}), ...(typeof a.consent_told === "boolean" ? { consent_told: a.consent_told } : {}) };
      return snapshot();
    }
    case "cg_rec_note": {
      const n = { id: Math.random().toString(16).slice(2, 10), at_s: typeof args?.atS === "number" ? (args.atS as number) : elapsed(), text: String(args?.text ?? "") };
      R.notes.push(n);
      return n;
    }
    case "cg_rec_note_edit": {
      const id = String(args?.id);
      if (args?.text) R.notes = R.notes.map((n) => (n.id === id ? { ...n, text: String(args.text) } : n));
      else R.notes = R.notes.filter((n) => n.id !== id);
      return R.notes;
    }
    case "cg_rec_notes":
      return R.notes;
    case "cg_rec_pending":
      return R.pending;
    case "cg_rec_discard":
      R.pending = R.pending.filter((p) => p.id !== args?.id);
      return null;
    case "cg_rec_permissions":
    case "cg_rec_request_mic":
      return { microphone: "granted", system_audio: "unknown", system_audio_supported: true, macos: "15.4", calendar: "not_determined" } as Permissions;
    case "cg_rec_open_settings":
      return null;
    case "cg_rec_set_mic_muted":
      muted = !!args?.muted;
      return snapshot();
    case "cg_rec_mute_shortcut":
      return !!args?.enable;
    case "cg_rec_bar":
    case "cg_rec_bar_drag":
    case "cg_rec_bar_menu":
    case "cg_rec_bar_open":
      return undefined;
    case "cg_rec_shortcut":
      return !!args?.enable;
    case "cg_rec_calendar":
      return args?.enable ? "granted" : "not_determined";
    case "cg_rec_mic_watch":
    case "cg_rec_offer_answer":
      return undefined;
    case "cg_rec_offer":
      return null;
  }
  throw { reason: "unknown_command", message: `mock: ${command} is not implemented` };
}

export function route(p: string, body: Record<string, unknown> | undefined): unknown {
  if (p.startsWith("/api/v1/calls/recording/settings")) {
    if (body) {
      const b = { ...body };
      if (b.consent_ack) { R.settings.consent_ack_at = Math.floor(Date.now() / 1000); delete b.consent_ack; }
      if (typeof b.instructions === "string") R.settings.memory.instructions = b.instructions;
      if (typeof b.layout === "string") R.settings.memory.layout = b.layout as RecSettings["memory"]["layout"];
      if (typeof b.memory_no_model === "boolean") R.settings.memory.no_model = b.memory_no_model;
      if (typeof b.unfiled_no_model === "boolean") R.settings.unfiled = { ...R.settings.unfiled, no_model: b.unfiled_no_model };
      if (typeof b.summary_writer === "string") {
        const id = b.summary_writer;
        R.settings.writer = { ...R.settings.writer, choice: id, provider: id === "rules" ? null : id, label: id === "rules" ? "Built-in (no model)" : id === "claude-code" ? "Claude Code" : id,
          agreed: id === "rules" || R.settings.writer.agreed.includes(id) ? R.settings.writer.agreed : [...R.settings.writer.agreed, id] };
        for (const d of Object.values(R.settings.disclosures ?? {})) if (id !== "rules" && d.version === b.agreed) d.needs_agreement = false;
      }
      delete b.instructions; delete b.layout; delete b.memory_no_model; delete b.unfiled_no_model; delete b.summary_writer; delete b.agreed;
      Object.assign(R.settings, b);
    }
    return JSON.parse(JSON.stringify(R.settings));
  }
  if (p.startsWith("/api/v1/calls/recording/live")) {
    const n = Math.min(LIVE_LINES.length, Math.floor(elapsed() / 6));
    const out: LiveTranscript = {
      session: String(body?.session), state: "running", note: null, behind_chunks: 0, chunk_secs: 15,
      segments: LIVE_LINES.slice(0, n).map(([speaker, track, text], i) => ({ speaker, track, text, start_s: i * 6 + 1, end_s: i * 6 + 5 })),
      segments_total: n,
    };
    return out;
  }
  if (p.startsWith("/api/v1/calls/recording/finish")) return { job: { id: "job1", state: "queued", name: "2026-09-14 Call" }, session: body?.session };
  if (p.startsWith("/api/v1/calls/recording/pending")) return { sessions: R.pending };
  if (p.startsWith("/api/v1/calls/recording/discard")) return { discarded: true };
  if (p.startsWith("/api/v1/calls/summary")) {
    const out: CallSummary = {
      doc_id: "2026-09-14 Harbor Foods management call.vtt", engine: body?.engine === "claude" ? "claude" : "rules",
      model: body?.engine === "claude" ? "haiku" : null, created_at: 1789394585, stored: !!body, running: false, cost_usd: body?.engine === "claude" ? 0.012 : 0,
      summary: {
        title: "Harbor Foods management call", layout: ((body?.layout as string) || "management") as LayoutKey, layout_used: "management",
        highlights: [{ text: "Gross customer churn ran at 8.2 percent last year, trending down this quarter.", ts: "00:21", speaker: "Dana Kline" }],
        decisions: [],
        action_items: [{ text: "Send the customer cohort file so the churn numbers can be checked.", ts: "03:10", owner: "Dana Kline", due: "by Friday" }],
        figures: [{ measure: "churn", value: "8.2%", ts: "00:21", speaker: "Dana Kline" }, { measure: "headcount", value: "140 FTEs", ts: "01:52", speaker: "Marcus Webb" }],
        open_questions: [{ text: "Reconcile churn: the call says 8.2%, the CIM says 5.1% — logo or revenue churn?", ts: "00:21" }],
      },
    };
    return out;
  }
  return undefined;
}
