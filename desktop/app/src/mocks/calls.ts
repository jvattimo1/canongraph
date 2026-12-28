// cg50 — the mock engine's calls (fictional): one management call, imported from a Teams export.
import * as PIC from "./picture";
import type { CallDetail, CallDigest, CallRow } from "../lib/calls";

const people = [
  { name: "Dana Kline", org: "Harbor Foods", email: "dana.kline@harborfoods.example", match: "exact" as const, entity_id: "person:dana-kline", org_domain: "harborfoods" },
  { name: "Marcus Webb", org: "Harbor Foods", email: "marcus.webb@harborfoods.example", match: null, entity_id: null, org_domain: "harborfoods" },
  { name: "Priya Rao", org: "Meridian Capital", email: "priya.rao@meridian.example", match: null, entity_id: null, org_domain: "meridian" },
];

const row: CallRow = {
  doc_id: "2026-09-14 Harbor Foods management call.vtt", title: "Harbor Foods management call", format: "vtt",
  started_at: "2026-09-14", date: "14 Sep 2026", date_day: "2026-09-14", date_basis: "filename", duration_s: 300,
  platform: "Teams", turns: 11, speakers: 3, timed: true, participants: people,
};

const L = (n: number, ts: string, s: number, speaker: string, text: string) => ({ n, ts, start_s: s, speaker, text, locator: `${ts} · ${speaker}` });

export function list(): { calls: CallRow[]; total: number } {
  return { calls: [row], total: 1 };
}

export function get(): CallDetail {
  const lines = [
    L(1, "00:05", 5, "Priya Rao", "Thanks for making time, Dana. I would like to start with retention before we get to the cost plan."),
    L(2, "00:21", 21, "Dana Kline", "Of course. Gross customer churn ran at 8.2 percent last year, and it is trending down this quarter."),
    L(3, "01:01", 61, "Priya Rao", "The information memorandum says churn was 5.1 percent. Can you reconcile that?"),
    L(4, "01:52", 112, "Marcus Webb", "From the technology side, we run 140 FTEs in engineering and the annual cloud bill is 3.4 million dollars."),
    L(5, "03:10", 190, "Dana Kline", "I will send the customer cohort file by Friday so your team can check the churn numbers themselves."),
  ];
  return { ...row, lines, turns_total: lines.length, more: 0 };
}

export function digest(): CallDigest {
  return {
    doc_id: row.doc_id,
    figures: [
      { measure: "churn", label: "churn", unit: "%", value: 8.2, text: "8.2%", speaker: "Dana Kline", ts: "00:21", locator: "00:21 · Dana Kline", quote: "Gross customer churn ran at 8.2 percent last year" },
      { measure: "headcount", label: "headcount", unit: "count", value: 140, text: "140 FTEs", speaker: "Marcus Webb", ts: "01:52", locator: "01:52 · Marcus Webb", quote: "we run 140 FTEs in engineering" },
    ],
    figures_total: 2,
    decisions: [],
    action_items: [{ text: "I will send the customer cohort file by Friday so your team can check the churn numbers themselves.", speaker: "Dana Kline", ts: "03:10", locator: "03:10 · Dana Kline", owner: "Dana Kline", due: "by Friday" }],
    differences: [{
      measure: "churn", label: "churn",
      call: { value: 8.2, text: "8.2%", speaker: "Dana Kline", ts: "00:21", locator: "00:21 · Dana Kline", quote: "Gross customer churn ran at 8.2 percent last year" },
      document: { doc_id: "Harbor Foods CIM.pdf", document: "Harbor Foods CIM", date: "Aug 2026", locator: "p.12", text: "5.1%" },
    }],
    agree: 1,
    counts: { figures: 2, decisions: 0, action_items: 1, differences: 1 },
  };
}

// ── cg52: call transcription (fictional engine state the Settings panel and the Calls tab draw) ──
import type { TranscribeJob, TranscriptionStatus } from "../lib/calls";

const MODELS = [
  { key: "vad", name: "Silero VAD", bytes: 643854 },
  { key: "segment", name: "pyannote segmentation 3.0", bytes: 6958444 },
  { key: "embedding", name: "3D-Speaker ERes2Net", bytes: 26485263 },
  { key: "parakeet", name: "NVIDIA Parakeet TDT 0.6B v3 (int8)", bytes: 487170055 },
];
export const tx = {
  enabled: false, installed: false, keep_audio: false, dl: 0, jobs: [] as TranscribeJob[],
};

export function transcription(): TranscriptionStatus {
  const dl = tx.dl > 0 && tx.dl < 1;
  return {
    installed: tx.installed, enabled: tx.enabled, keep_audio: tx.keep_audio, download_bytes: 521257416,
    installed_bytes: tx.installed ? 692000000 : 0, models: MODELS,
    memory: { ok: true, available_gb: 14.2, needed_gb: 8 },
    licences: [
      { component: "NVIDIA Parakeet TDT 0.6B v3 (speech recognition model)", licence: "CC-BY-4.0", url: "", attribution_required: true },
      { component: "pyannote segmentation-3.0 (speaker segmentation model)", licence: "MIT", url: "", attribution_required: true },
    ],
    attribution: "Speech recognition uses NVIDIA Parakeet TDT 0.6B v3 (CC-BY-4.0).",
    download: { state: dl ? "downloading" : "idle", progress: tx.dl, stage: dl ? "Downloading the speech recognition model" : "", error: null, code: null },
    jobs: tx.jobs, audio_formats: [".m4a", ".mp3", ".wav", ".mp4", ".mov"],
  };
}

export function setTranscription(body: { enabled?: boolean; keep_audio?: boolean }): TranscriptionStatus {
  if (typeof body.keep_audio === "boolean") tx.keep_audio = body.keep_audio;
  if (typeof body.enabled === "boolean") {
    tx.enabled = body.enabled;
    if (body.enabled && !tx.installed) { tx.installed = true; tx.dl = 1; }
  }
  return transcription();
}

export function transcribe(paths: string[]) {
  const queued = paths.map((p, i): TranscribeJob => ({
    id: `job${tx.jobs.length + i}`, name: p.split("/").pop() ?? p, state: "transcribing", progress: 0.4,
    stage: "Transcribing", created_at: Date.now() / 1000,
  }));
  tx.jobs = [...queued, ...tx.jobs];
  return { queued, refused: [] };
}

export function speakers() {
  return {
    doc_id: "Harbor Foods call.m4a",
    speakers: [
      { label: "Speaker 1", name: null, turns: 4, seconds: 120, match: null, entity_id: null },
      { label: "Speaker 2", name: "Priya Rao", turns: 3, seconds: 80, match: null, entity_id: null },
    ],
    history: [],
  };
}

// ── cg155: calls recorded with "Decide later" (fictional; whole Mac) ────────────────────────────
// Two wait to be sorted (one with a suggestion, one without) and one is filed in two projects.
import type { FileResult } from "../lib/calls";

const DAY = (iso: string) => Date.parse(iso) / 1000;

function sortJob(over: Partial<TranscribeJob> & Pick<TranscribeJob, "id" | "name">): TranscribeJob {
  return {
    state: "to_sort", progress: 1, stage: "To sort", created_at: DAY("2026-11-18T15:00:00Z"), doc_id: null, profile: null,
    audio_s: 1800, speakers: 2, unsorted: true, filed: [], suggestions: [], ...over,
  };
}

export function sortSeed(): TranscribeJob[] {
  if (PIC.on) return [];
  return [
    sortJob({
      id: "srt-aldermoor", name: "2026-11-19 Call with Nora Vance · 10.30", created_at: DAY("2026-11-19T10:30:00Z"), audio_s: 2040, speakers: 3,
      suggestions: [{ project: "aldermoor-rfp", score: 8, reasons: ["2 people on the call are in this project: Nora Vance, Ilan Brook", "company in this project: Tidewater Mills"] }],
    }),
    sortJob({ id: "srt-none", name: "2026-11-18 Call 16:05 · 16.05", created_at: DAY("2026-11-18T16:05:00Z"), audio_s: 640, speakers: 2 }),
    sortJob({
      id: "srt-filed", name: "2026-11-12 Beacon weekly check-in · 09.00", created_at: DAY("2026-11-12T09:00:00Z"), state: "done", stage: "Done",
      audio_s: 1500, speakers: 4, doc_id: "2026-11-12 Beacon weekly check-in · 09.00", profile: "project-beacon",
      filed: [
        { project: "project-beacon", doc_id: "2026-11-12 Beacon weekly check-in · 09.00", at: DAY("2026-11-12T11:00:00Z") },
        { project: "aldermoor-rfp", doc_id: "2026-11-12 Beacon weekly check-in · 09.00", at: DAY("2026-11-12T11:01:00Z") },
      ],
    }),
  ];
}

export const sorted = { jobs: sortSeed(), projects: ["project-beacon", "personal", "aldermoor-rfp"] };

/** reset the sorting state (tests) */
export function resetSorting(projects?: string[]) {
  sorted.jobs = sortSeed();
  if (projects) sorted.projects = projects;
}

/** a "Decide later" recording finished in the mock: it waits to be sorted */
export function addToSort(title: string) {
  sorted.jobs = [sortJob({ id: `srt-${sorted.jobs.length + 1}`, name: `2026-11-20 ${title}`, created_at: Date.now() / 1000 }), ...sorted.jobs];
}

const err = (status: number, code: string) => new Error(`${status}: ${JSON.stringify({ error: code, code })}`);

/** GET /calls/jobs and POST /calls/jobs/{id}/(file|unfile|suggest|discard), like the engine (cg154). */
export function sortRoute(p: string, body: Record<string, unknown> | undefined): unknown {
  if (p === "/api/v1/calls/jobs") {
    const all = [...sorted.jobs, ...tx.jobs];
    return { jobs: all, to_sort: all.filter((j) => j.state === "to_sort").length };
  }
  const m = /^\/api\/v1\/calls\/jobs\/([^/]+)\/(file|unfile|suggest|discard)$/.exec(p);
  if (!m) return undefined;
  const id = decodeURIComponent(m[1]);
  const j = sorted.jobs.find((x) => x.id === id);
  if (!j) throw err(404, "not_found");
  const filed = j.filed ?? [];
  switch (m[2]) {
    case "file": {
      const names = (body?.projects as string[] | undefined) ?? (body?.project ? [String(body.project)] : []);
      if (!names.length || names.length > 20) throw err(400, "bad_body");
      const results: FileResult[] = names.map((project) => {
        if (!sorted.projects.includes(project)) return { project, ok: false, code: "no_such_project", error: `no project named ${project}` };
        const had = filed.find((f) => f.project === project);
        if (had) return { project, ok: true, already: true, doc_id: had.doc_id };
        const doc_id = j.name;
        filed.push({ project, doc_id, at: Date.now() / 1000 });
        return { project, ok: true, doc_id };
      });
      j.filed = filed;
      if (filed.length) Object.assign(j, { state: "done", stage: "Done", doc_id: filed[0].doc_id, profile: filed[0].project });
      return { job: { ...j }, results };
    }
    case "unfile": {
      const project = String(body?.project ?? "");
      const row = filed.find((f) => f.project === project);
      if (!row) throw err(404, "not_filed");
      j.filed = filed.filter((f) => f !== row);
      if (!j.filed.length) Object.assign(j, { state: "to_sort", stage: "To sort", doc_id: null, profile: null });
      else Object.assign(j, { doc_id: j.filed[0].doc_id, profile: j.filed[0].project });
      return { job: { ...j }, removed: { project, doc_id: row.doc_id } };
    }
    case "suggest":
      return { job: { ...j } };
    case "discard":
      if (j.state !== "to_sort") throw err(409, "not_to_sort");
      sorted.jobs = sorted.jobs.filter((x) => x !== j);
      return { discarded: true };
  }
  return undefined;
}
