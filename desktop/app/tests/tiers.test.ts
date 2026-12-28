import { describe, expect, it } from "vitest";
import catalog from "../../src-tauri/src/model_catalog.json";
import { backgroundPause, chipLine, effectiveTier, memoryNeeded, powerLine, roundGB, scheduleView, speedLabel, tierCards, usesLabel, type HardwareInfo } from "../src/lib/tiers";
import type { LlmStatus, ModelView, ModelsList } from "../src/lib/models";

const GiB = 2 ** 30;

const hw = (power: Partial<HardwareInfo["power"]>): HardwareInfo => ({
  total_ram_bytes: 36 * GiB,
  available_ram_bytes: 12 * GiB,
  gpu_budget_bytes: 27 * GiB,
  chip: { name: "Apple M5 Max", apple_silicon: true, generation: 5, variant: "Max", performance_cores: 6, efficiency_cores: 12, gpu_cores: 32, metal: true },
  free_disk_bytes: 1466 * GiB,
  power: { on_ac: true, battery_percent: 100, memory_pressure: "normal", thermal: "nominal", ...power },
});

const llm = (paused: string | null): LlmStatus => ({ status: "ready", detail: "", model_id: "m", enabled: true, restarts: 0, memory: null, log: [], paused });

function list(total: number, override: ModelsList["tier_override"] = null): ModelsList {
  const models = catalog.models.map((e) => ({ ...e, state: "not_installed", partial_bytes: 0, verified: null, path: null, recommended: false, fits: null }) as unknown as ModelView);
  return { dir: "/m", memory: { total_bytes: total, available_bytes: total / 2 }, recommended_id: "qwen3.5-4b-q4km", models, tiers: catalog.tiers as ModelsList["tiers"], recommendation: { tier: "lite", model_id: "qwen3.5-4b-q4km", why: "x" }, tier_override: override };
}

describe("Track C presentation", () => {
  it("describes the machine the way a person reads its spec", () => {
    expect(chipLine(hw({}).chip)).toBe("Apple M5 Max · 6 performance + 12 efficiency cores · 32-core GPU (Metal)");
    expect(roundGB(36 * GiB)).toBe("36 GB");
    expect(roundGB(1466 * GiB)).toBe("1.4 TB");
    expect(powerLine(hw({ on_ac: false, battery_percent: 91 }).power)).toBe("On battery (91%)");
    expect(powerLine(hw({}).power)).toBe("On AC power");
  });

  it("mirrors the Rust pause policy, and the supervisor's verdict wins over the probe", () => {
    expect(backgroundPause(hw({ on_ac: false }).power)).toBe("on battery");
    expect(backgroundPause(hw({ memory_pressure: "critical" }).power)).toBe("memory pressure");
    expect(backgroundPause(hw({ thermal: "throttled" }).power)).toBe("the Mac is running hot");
    expect(backgroundPause(hw({ on_ac: null }).power)).toBeNull();
    expect(scheduleView(null, hw({ on_ac: false })).headline).toBe("Background work paused — on battery");
    expect(scheduleView(llm("memory pressure"), hw({ on_ac: false })).paused).toBe("memory pressure");
    expect(scheduleView(llm(null), hw({})).paused).toBeNull();
    expect(scheduleView(null, hw({ on_ac: false })).detail).toMatch(/Answers still work/);
  });

  it("builds one card per tier from the shipped catalog, with RAM/disk/speed/use", () => {
    const cards = tierCards(list(36 * GiB));
    expect(cards.map((c) => c.tier.id)).toEqual(["lite", "standard", "max", "overnight"]);
    const std = cards.find((c) => c.tier.id === "standard")!;
    expect(std.lead?.id).toBe("qwen3.6-35b-a3b-q4km");
    expect(std.fits).toBe(true);
    expect(cards.find((c) => c.tier.id === "max")!.fits).toBe(false);
    expect(cards.find((c) => c.tier.id === "lite")!.recommended).toBe(true);
    const night = cards.find((c) => c.tier.id === "overnight")!;
    expect(night.lead?.id).toBe("qwen3.6-35b-a3b-colibri");
    // A streaming model's RAM is its RESIDENT part, not its size on disk. No shipped entry streams
    // (the 186 GB Qwen3.8 was removed for its licence), so a synthetic one keeps the property.
    const streamed = { ...night.lead!, size_bytes: 186e9, resident_bytes: 17 * GiB, runtime_overhead_bytes: GiB };
    expect(memoryNeeded(streamed)).toBe(18 * GiB);
    expect(memoryNeeded({ size_bytes: 10 * GiB, runtime_overhead_bytes: GiB })).toBe(11 * GiB);
    expect(speedLabel("batch")).toMatch(/1 token/);
    expect(usesLabel(["answers", "extraction", "schema_design"])).toBe("answers · background filling · schema design");
  });

  it("the user's tier choice overrides the recommendation until cleared", () => {
    expect(effectiveTier(list(36 * GiB))).toBe("lite");
    expect(effectiveTier(list(36 * GiB, "standard"))).toBe("standard");
    expect(tierCards(list(36 * GiB, "standard")).find((c) => c.tier.id === "standard")!.chosen).toBe(true);
  });
});
