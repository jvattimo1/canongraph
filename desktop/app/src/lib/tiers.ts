// Settings → AI, Track C (2.1): hardware, tiers, the scheduling state, and the experimental
// Colibri runtime. Calls mirror desktop/src-tauri/src/{hardware,colibri,llm_server}.rs; the
// helpers below are pure so the panel's wording is unit-tested.
import { transport } from "./transport";
import type { CatalogEntry, LlmStatus, ModelView, ModelsList, Tier, TierId } from "./models";

export interface Chip {
  name: string | null;
  apple_silicon: boolean;
  generation: number | null;
  variant: string | null;
  performance_cores: number | null;
  efficiency_cores: number | null;
  gpu_cores: number | null;
  metal: boolean;
}

export interface PowerState {
  on_ac: boolean | null;
  battery_percent: number | null;
  memory_pressure: "normal" | "warn" | "critical" | null;
  thermal: "nominal" | "throttled" | null;
}

export interface HardwareInfo {
  total_ram_bytes: number | null;
  available_ram_bytes: number | null;
  gpu_budget_bytes: number | null;
  chip: Chip;
  free_disk_bytes: number | null;
  power: PowerState;
}

export interface LlmPreferences {
  enabled: boolean;
  model_id: string | null;
  tier: TierId | null;
  experimental: boolean;
}

export interface ColibriStatus {
  version: string;
  license: string;
  installed: boolean;
  /** The pinned OpenMP runtime the release's engines are linked against (absent on stock Macs). */
  openmp?: boolean;
  openmp_license?: string;
  /** A Python >= 3.10, or null — Colibri's launcher and gateway need one; macOS ships 3.9. */
  python3: string | null;
  dir: string;
}

export const hardware = {
  detect: () => transport().invoke<HardwareInfo>("cg_hardware"),
};

export const preferences = {
  /** `tier: "auto"` = follow the recommendation again. Omitted fields are left as they are. */
  set: (p: { tier?: TierId | "auto"; experimental?: boolean }) => transport().invoke<LlmPreferences>("cg_llm_preferences", p),
};

export const colibri = {
  status: () => transport().invoke<ColibriStatus>("cg_colibri_status"),
  /** Refused unless experimental runtimes are on. */
  install: () => transport().invoke<ColibriStatus>("cg_colibri_install"),
};

// ── presentation ────────────────────────────────────────────────────────────────────────────

const GiB = 2 ** 30;

/** "36 GB" as a person reads their Mac's spec; "1.4 TB" for disks. */
export function roundGB(n: number | null | undefined): string {
  if (typeof n !== "number" || !isFinite(n)) return "—";
  const g = n / GiB;
  if (g >= 1000) return `${(g / 1024).toFixed(1)} TB`;
  return `${Math.round(g)} GB`;
}

/** "Apple M5 Max · 6 performance + 12 efficiency cores · 32-core GPU (Metal)". */
export function chipLine(c: Chip): string {
  const parts = [c.name ?? "Unknown chip"];
  if (c.performance_cores != null) {
    parts.push(c.efficiency_cores != null ? `${c.performance_cores} performance + ${c.efficiency_cores} efficiency cores` : `${c.performance_cores} performance cores`);
  }
  if (c.gpu_cores != null) parts.push(`${c.gpu_cores}-core GPU${c.metal ? " (Metal)" : ""}`);
  else if (c.metal) parts.push("Metal GPU");
  return parts.join(" · ");
}

export function powerLine(p: PowerState): string {
  if (p.on_ac === true) return "On AC power";
  if (p.on_ac === false) return p.battery_percent != null ? `On battery (${p.battery_percent}%)` : "On battery";
  return "Power source unknown";
}

/** The Rust policy (hardware::background_pause), mirrored for when no model is running. */
export function backgroundPause(p: PowerState | null | undefined): string | null {
  if (!p) return null;
  if (p.on_ac === false) return "on battery";
  if (p.memory_pressure === "warn" || p.memory_pressure === "critical") return "memory pressure";
  if (p.thermal === "throttled") return "the Mac is running hot";
  return null;
}

export interface ScheduleView {
  paused: string | null;
  headline: string;
  detail: string;
}

/** What the panel says about background work. The running supervisor's verdict wins; with no
 * model running, the hardware probe's. */
export function scheduleView(llm: LlmStatus | null, hw: HardwareInfo | null): ScheduleView {
  const paused = llm?.paused ?? backgroundPause(hw?.power);
  if (paused) {
    return {
      paused,
      headline: `Background work paused — ${paused}`,
      detail: "Answers still work. Relation filling and overnight jobs wait, and resume on their own when the Mac is plugged in and not under pressure. Importing never waits.",
    };
  }
  return {
    paused: null,
    headline: "Background work runs now",
    detail: "Heavy model passes run only on AC power and when memory is not under pressure; they pause by themselves otherwise.",
  };
}

const SPEED: Record<CatalogEntry["speed_class"], string> = {
  fast: "Fast — interactive",
  moderate: "Moderate",
  slow: "Slow",
  batch: "Batch — about 1 token/s",
};

export function speedLabel(s: CatalogEntry["speed_class"] | undefined): string {
  return s ? SPEED[s] ?? s : "—";
}

const USE: Record<string, string> = {
  answers: "answers",
  extraction: "background filling",
  schema_design: "schema design",
  overnight_batch: "overnight batch",
};

export function usesLabel(u: string[] | undefined): string {
  return (u ?? []).map((x) => USE[x] ?? x).join(" · ") || "—";
}

/** Weights (or the resident part, for Colibri) + runtime overhead — what must be free to start. */
export function memoryNeeded(m: Partial<CatalogEntry>): number {
  return (m.resident_bytes ?? m.size_bytes ?? 0) + (m.runtime_overhead_bytes ?? 0);
}

export interface TierCard {
  tier: Tier;
  models: ModelView[];
  lead: ModelView | null;
  recommended: boolean;
  chosen: boolean;
  /** Does the lead model's memory need fit this Mac's total? null = unknown. */
  fits: boolean | null;
}

export function effectiveTier(list: ModelsList | null): TierId | null {
  return list?.tier_override ?? list?.recommendation?.tier ?? null;
}

/** One card per tier, in catalog order; the experimental tier is returned too (the panel puts it
 * behind the disclosure). */
export function tierCards(list: ModelsList | null): TierCard[] {
  if (!list?.tiers) return [];
  const rec = list.recommendation?.tier ?? null;
  const chosen = list.tier_override ?? null;
  return list.tiers.map((tier) => {
    const models = list.models.filter((m) => m.tier === tier.id);
    const lead = models.find((m) => m.tier_default) ?? models[0] ?? null;
    const total = list.memory?.total_bytes ?? null;
    return {
      tier,
      models,
      lead,
      recommended: rec === tier.id,
      chosen: chosen === tier.id,
      fits: lead && total != null ? memoryNeeded(lead) <= total : null,
    };
  });
}
