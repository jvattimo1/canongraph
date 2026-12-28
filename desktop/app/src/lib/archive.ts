// cg259 — Archive a project that is not open. PURE helpers: what the page says, never what it decides.
// The engine decides (and refuses); it also supplies the name, size and documents shown to confirm.

export interface ArchivedRow {
  id: string;
  name: string;
  archived_at: string | null;
  bytes_before: number | null;
  bytes_after: number | null;
  documents: number | null;
  calls: number | null;
  files: number | null;
}

export interface ArchiveJob {
  kind: "archive" | "restore";
  name: string;
  id?: string | null;
  state: "running" | "done" | "failed" | "cancelled";
  phase: string;
  bytes_done: number;
  bytes_total: number;
  cancellable?: boolean;
  error?: string | null;
  reason?: string | null;
  result?: { archived?: string; restored?: string; as?: string; renamed?: boolean; warning?: string | null } | null;
}

export interface ArchivePreview {
  name: string;
  bytes: number;
  files: number;
  documents: number | null;
  calls: number;
  confirm_required: boolean;
}

export function bytesText(n: number | null | undefined): string {
  if (n == null || !Number.isFinite(n)) return "";
  if (n < 1024) return `${n} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let v = n / 1024;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v < 10 ? v.toFixed(1) : Math.round(v)} ${units[i]}`;
}

const PHASES: Record<string, string> = {
  starting: "Starting",
  stopping: "Stopping the project's workers",
  packing: "Packing",
  checking: "Checking the archive against the folder",
  removing: "Removing the folder",
  unpacking: "Unpacking",
  placing: "Putting it back",
};

/** The tray line for a job. */
export function jobText(j: ArchiveJob): string {
  const verb = j.kind === "archive" ? "Archiving" : "Restoring";
  if (j.state === "done") {
    if (j.kind === "archive") return j.result?.warning ? `Archived ${j.name}. ${j.result.warning}` : `Archived ${j.name}`;
    const as = j.result?.as ?? j.name;
    return as !== j.name ? `Restored ${j.name} as ${as} (the name was taken)` : `Restored ${j.name}`;
  }
  if (j.state === "cancelled") return `${verb} ${j.name} was cancelled; nothing changed`;
  if (j.state === "failed") return `${j.kind === "archive" ? "Could not archive" : "Could not restore"} ${j.name}: ${j.error ?? "failed"}`;
  const phase = PHASES[j.phase] ?? j.phase;
  const progress = j.bytes_total > 0 && ["packing", "checking", "unpacking"].includes(j.phase)
    ? ` · ${bytesText(j.bytes_done)} of ${bytesText(j.bytes_total)}`
    : "";
  return `${verb} ${j.name} · ${phase}${progress}`;
}

export function jobFraction(j: ArchiveJob): number | null {
  if (j.state !== "running" || !j.bytes_total) return null;
  return Math.max(0, Math.min(1, j.bytes_done / j.bytes_total));
}

/** "4.1 GB to 1.2 GB" */
export function sizeChange(r: Pick<ArchivedRow, "bytes_before" | "bytes_after">): string {
  return `${bytesText(r.bytes_before)} to ${bytesText(r.bytes_after)}`;
}

export function archivedOn(r: Pick<ArchivedRow, "archived_at">): string {
  if (!r.archived_at) return "";
  const d = new Date(r.archived_at);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

/** The Calls screen's count of calls that live in archived projects (a count, never a list). */
export function archivedCallsText(n: number | null | undefined): string | null {
  if (!n || n < 1) return null;
  return n === 1 ? "1 call is in an archived project" : `${n.toLocaleString()} calls are in archived projects`;
}

/** Why Archive is off for a project on the page's own knowledge; the engine still decides. */
export function archiveBlockedReason(name: string, active: string | null, jobRunning: boolean): string | null {
  if (name === "default") return "The default project cannot be archived";
  if (name === active) return "Open another project first";
  if (jobRunning) return "Another archive or restore is running";
  return null;
}
