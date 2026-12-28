// cg153 — the top bar's ONE status chip, in place of the separate engine pill, health dot and
// local-model pill: "Ready", "Working: 412 of 803 files", or "Needs attention" with the reason.
// Every fact those marks showed is still in the chip's hover text and one click away (the click
// opens the existing detail: the import tray, Settings → Advanced or Settings → AI).
// PURE (tested in tests/cg153-status-chip.test.ts).

import type { HealthStatus } from "./health";
import type { PillTone } from "./modelsView";

export interface ChipInput {
  engineStopped: boolean;
  /** true = answering; false = could not be reached; null = still starting */
  engineReachable: boolean | null;
  memoryInUse: boolean;
  /** the engine is busy and the app is retrying (memory.busyWaiting || memory.engineBusy) */
  engineBusy: boolean;
  health: HealthStatus | null;
  /** the first health problem's title, when there is one */
  healthProblem?: string | null;
  healthProblems?: number;
  llm: { text: string; tone: PillTone };
  /** the engine's two import stages (importer.stages), when it has a queue */
  stages?: { searchable: { done: number; total: number }; extracted: { done: number; total: number } } | null;
  /** files waiting or being read in the app's own queue (legacy engines), and its size */
  queue?: { running: number; done: number; total: number; extracting: number };
}

export type ChipKind = "ready" | "working" | "attention";
/** Where a click goes: the import tray, or a Settings section. */
export type ChipTarget = "imports" | "diagnostics" | "models";

export interface Chip {
  kind: ChipKind;
  text: string;
  reason: string | null;
  target: ChipTarget;
  /** every status line the old marks showed, for the hover text */
  lines: string[];
}

function engineLine(i: ChipInput): string {
  if (i.engineStopped) return "Engine stopped";
  if (i.memoryInUse) return "Project in use elsewhere";
  if (i.engineBusy) return "Busy reading your files — trying again…";
  if (i.engineReachable) return "Engine running on this Mac";
  if (i.engineReachable === false) return "Engine unreachable";
  return "Starting engine…";
}

function healthLine(i: ChipInput): string | null {
  if (i.health === "ok") return "Health: all clear";
  if (i.health === "warn" || i.health === "alert") {
    const n = i.healthProblems ?? 0;
    return `Health: ${n} thing${n === 1 ? "" : "s"} to look at${i.healthProblem ? ` (${i.healthProblem})` : ""}`;
  }
  return null;
}

/** "412 of 803": the step still going — reading the files, then finding facts in them. */
function progress(i: ChipInput): { done: number; total: number } | null {
  const s = i.stages;
  if (s && s.searchable.total && s.searchable.done < s.searchable.total) return s.searchable;
  if (s && s.extracted.total && s.extracted.done < s.extracted.total) return s.extracted;
  const q = i.queue;
  if (q && q.total && (q.running || q.extracting)) return q.running ? { done: q.done, total: q.total } : { done: q.total - q.extracting, total: q.total };
  return null;
}

export function statusChip(i: ChipInput): Chip {
  const lines = [engineLine(i)];
  const h = healthLine(i);
  if (h) lines.push(h);
  lines.push(`Local model: ${i.llm.text}${i.llm.tone === "off" ? " (optional — answers still work)" : ""}`);
  const p = progress(i);
  if (p) lines.push(`Importing: ${p.done} of ${p.total} files`);

  const attention = (reason: string, target: ChipTarget): Chip => ({ kind: "attention", text: "Needs attention", reason, target, lines });

  if (i.engineStopped) return attention("The engine stopped", "diagnostics");
  if (i.engineReachable === false) return attention("The engine cannot be reached", "diagnostics");
  if (i.memoryInUse) return attention("This project is open somewhere else", "diagnostics");
  // cg158: while an import runs, a health item or a failed local model must not hide the progress —
  // the chip keeps the working count and carries the attention as its reason ("Working: 667 of 803
  // files · 4 to look at"). It stays an attention chip (colour, and a click that opens Diagnostics).
  const working = p ? `Working: ${p.done} of ${p.total} files` : "Needs attention";
  const note = (reason: string, target: ChipTarget): Chip => ({ kind: "attention", text: working, reason, target, lines });
  if (i.health === "alert" || i.health === "warn") {
    const n = i.healthProblems ?? 0;
    return note(p ? `${n || 1} to look at` : i.healthProblem || `${n} thing${n === 1 ? "" : "s"} to look at`, "diagnostics");
  }
  if (i.llm.tone === "warn") return note(`Local model: ${i.llm.text}`, "models");

  if (p) return { kind: "working", text: `Working: ${p.done} of ${p.total} files`, reason: null, target: "imports", lines };
  if (i.engineReachable === null) return { kind: "working", text: "Starting…", reason: null, target: "diagnostics", lines };
  if (i.engineBusy) return { kind: "working", text: "Working: busy, trying again", reason: null, target: "diagnostics", lines };
  return { kind: "ready", text: "Ready", reason: null, target: "diagnostics", lines };
}
