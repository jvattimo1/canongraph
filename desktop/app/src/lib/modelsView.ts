// Pure presentation helpers for Settings → AI and the top-bar pill.
import type { LlmStatus, ModelProgress, ModelView } from "./models";

export function gb(n: number | null | undefined): string {
  if (typeof n !== "number" || !isFinite(n)) return "—";
  return `${(n / 2 ** 30).toFixed(1)} GB`;
}

export function speed(bps: number | null | undefined): string {
  if (!bps || bps <= 0) return "—";
  if (bps >= 2 ** 20) return `${(bps / 2 ** 20).toFixed(1)} MB/s`;
  return `${Math.round(bps / 1024)} KB/s`;
}

/** "2m 14s", "38s", "1h 5m"; "—" when it cannot be estimated. */
export function eta(received: number, total: number, bps: number): string {
  if (!bps || bps <= 0 || !total || received >= total) return "—";
  const s = Math.ceil((total - received) / bps);
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${String(s % 60).padStart(2, "0")}s`;
  return `${Math.floor(m / 60)}h ${m % 60}m`;
}

export function pct(received: number, total: number): number {
  if (!total || total <= 0) return 0;
  return Math.max(0, Math.min(1, received / total));
}

/** Exponential smoothing so the speed readout does not jitter per event. */
export function smoothSpeed(prev: number, next: number, k = 0.3): number {
  if (!prev) return next;
  if (!next) return prev;
  return prev + (next - prev) * k;
}

export type PillTone = "ok" | "info" | "warn" | "off";

export function llmPill(s: LlmStatus | null): { text: string; tone: PillTone } {
  if (!s) return { text: "off", tone: "off" };
  switch (s.status) {
    case "ready":
      return { text: "ready", tone: "ok" };
    case "starting":
      return { text: s.restarts ? "restarting" : "starting", tone: "info" };
    case "refused":
      return { text: "not enough memory", tone: "warn" };
    case "failed":
      return { text: "stopped after errors", tone: "warn" };
    default:
      return { text: "off", tone: "off" };
  }
}

/** What a catalog row shows, combining the list state with a live progress event. */
export type RowPhase = "not_installed" | "partial" | "downloading" | "verifying" | "installed" | "error";

export function rowPhase(m: ModelView, p: ModelProgress | undefined): RowPhase {
  if (p) {
    if (p.state === "downloading") return "downloading";
    if (p.state === "verifying") return "verifying";
    if (p.state === "error") return "error";
  }
  if (m.state === "downloading") return "downloading";
  return m.state;
}

/** Tauri rejects app commands with a bare string; the unverified-import refusal is one of them. */
export function needsUnverifiedConsent(e: unknown): boolean {
  const msg = typeof e === "string" ? e : e instanceof Error ? e.message : String(e);
  return /not one of the models this app knows/i.test(msg);
}
