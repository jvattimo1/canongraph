import { describe, expect, it } from "vitest";
import { eta, gb, llmPill, needsUnverifiedConsent, pct, rowPhase, smoothSpeed, speed } from "../src/lib/modelsView";
import type { LlmStatus, ModelView } from "../src/lib/models";

const st = (status: LlmStatus["status"], restarts = 0): LlmStatus => ({ status, detail: "", model_id: null, enabled: false, restarts, memory: null, log: [] });

describe("model presentation helpers", () => {
  it("formats sizes, speed and ETA", () => {
    expect(gb(2740937888)).toBe("2.6 GB");
    expect(speed(12.5 * 2 ** 20)).toBe("12.5 MB/s");
    expect(speed(0)).toBe("—");
    expect(eta(0, 100 * 2 ** 20, 2 ** 20)).toBe("1m 40s");
    expect(eta(50, 100, 0)).toBe("—");
    expect(pct(5, 0)).toBe(0);
    expect(smoothSpeed(0, 10)).toBe(10);
  });

  it("maps llm status to the top-bar pill", () => {
    expect(llmPill(null)).toEqual({ text: "off", tone: "off" });
    expect(llmPill(st("ready")).tone).toBe("ok");
    expect(llmPill(st("starting", 2)).text).toBe("restarting");
    expect(llmPill(st("refused")).tone).toBe("warn");
    expect(llmPill(st("failed")).tone).toBe("warn");
  });

  it("lets a live progress event override the listed state", () => {
    const m = { id: "a", state: "partial", partial_bytes: 5, verified: null, path: null, recommended: false, fits: true } as ModelView;
    expect(rowPhase(m, undefined)).toBe("partial");
    expect(rowPhase(m, { id: "a", state: "verifying", received: 1, total: 1, bytes_per_sec: 0, error: null })).toBe("verifying");
  });

  it("recognises the unverified-import refusal (a bare string from Tauri)", () => {
    expect(needsUnverifiedConsent("this file (sha256 ab) is not one of the models this app knows. It can…")).toBe(true);
    expect(needsUnverifiedConsent("cannot read /x: No such file")).toBe(false);
  });
});
