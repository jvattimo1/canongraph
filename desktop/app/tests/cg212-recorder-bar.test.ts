// cg212 — the floating recorder bar: what it draws from a status (flat when quiet or muted, the
// warning dot, "Saved"), that its controls call the right commands, that it is one state with the
// Calls screen, and that the shell's page switch mounts it.
// Deliberate break (applied, failed, reverted): meterWidth ignoring FLOOR failed "quiet is flat".
import { readFileSync } from "node:fs";
import { describe, expect, it, vi } from "vitest";
import { barActions, barView, barWarning, meterWidth, type BarApi } from "../src/lib/recorderBar";
import { recApi, type RecStatus, type TrackStatus } from "../src/lib/recorder";
import { setTransport, type Transport } from "../src/lib/transport";

const T = (o: Partial<TrackStatus> = {}): TrackStatus => ({
  running: true, level: 0.5, heard: true, device: "MacBook Pro Microphone", error: null, seconds: 30, chunks: 2, dropped_blocks: 0, ...o,
});
const S = (o: Partial<RecStatus> = {}): RecStatus => ({
  phase: "recording", session_id: "20261203-110000-a1b2c3", title: "Beacon call", memory: null, layout: "auto", consent_told: true, elapsed_s: 754.9,
  mic: T(), system: T({ device: "All sound this Mac plays", level: 0.3 }), notes: 0, shortcut: null, calendar: false, ...o,
});

describe("what the bar draws", () => {
  it("quiet is flat, never a fake animation", () => {
    expect(meterWidth(0)).toBe(0);
    expect(meterWidth(0.01)).toBe(0);
    expect(meterWidth(null)).toBe(0);
    expect(meterWidth(Number.NaN)).toBe(0);
    expect(meterWidth(0.5)).toBe(0.5);
    expect(meterWidth(7)).toBe(1);
  });
  it("shows both tracks, the clock and what is recorded as text", () => {
    const v = barView(S());
    expect(v).toMatchObject({ mode: "live", clock: "12:34", others: 0.3, mine: 0.5, muted: false, pauseLabel: "Pause" });
    expect(v.input).toBe("Input: MacBook Pro Microphone");
    expect(v.output).toBe("Output: All sound this Mac plays");
  });
  it("your side is flat and marked when muted, whatever the level", () => {
    const v = barView(S({ mic: T({ level: 0.9, muted: true }) }));
    expect(v.mine).toBe(0);
    expect(v.muted).toBe(true);
    expect(v.others).toBe(0.3);
  });
  it("paused: flat meters, Resume, no warning", () => {
    const v = barView(S({ phase: "paused", system: T({ silent_s: 40 }) }));
    expect(v).toMatchObject({ mode: "paused", others: 0, mine: 0, pauseLabel: "Resume", warning: null });
  });
  it("the amber dot carries the silence sentence, then a track error", () => {
    expect(barView(S({ system: T({ silent_s: 25 }) })).warning).toBe("No sound from the others for 25 seconds. Check which speaker or headset the call is using.");
    expect(barWarning(S({ system: T({ error: "the Mac's sound device did not appear" }) }))).toMatch(/not being recorded: the Mac's sound device/);
    expect(barWarning(S({ mic: T({ error: "no microphone is available" }) }))).toMatch(/microphone is not being recorded/);
    expect(barView(S()).warning).toBeNull();
  });
  it("after the stop it says Saved; while recording again it does not", () => {
    expect(barView(S({ phase: "idle", elapsed_s: 0, mic: null, system: null }), true).mode).toBe("saved");
    expect(barView(S(), true).mode).toBe("live");
    expect(barView(S({ mic: null, system: null })).input).toBe("Input: none");
  });
});

describe("the controls call the right commands", () => {
  type Fakes = { [K in keyof BarApi]: ReturnType<typeof vi.fn> };
  const api = (): Fakes => ({
    pause: vi.fn().mockResolvedValue(0), resume: vi.fn().mockResolvedValue(0), stop: vi.fn().mockResolvedValue(0),
    setMicMuted: vi.fn().mockResolvedValue(0), barMenu: vi.fn().mockResolvedValue(0), barOpen: vi.fn().mockResolvedValue(0), barDrag: vi.fn().mockResolvedValue(0),
  });
  it("pause or resume by the phase, stop, mute by the state, menu, open, drag", async () => {
    const a = api();
    let phase: "recording" | "paused" = "recording";
    let muted = false;
    const errs: unknown[] = [];
    const act = barActions(Promise.resolve(), a as BarApi, () => phase, () => muted, (e) => errs.push(e));
    await act.pauseResume();
    phase = "paused";
    await act.pauseResume();
    await act.stop();
    await act.toggleMute();
    muted = true;
    await act.toggleMute();
    await act.menu(); await act.open(); await act.drag();
    expect(a.pause).toHaveBeenCalledTimes(1);
    expect(a.resume).toHaveBeenCalledTimes(1);
    expect(a.stop).toHaveBeenCalledTimes(1);
    expect(a.setMicMuted.mock.calls).toEqual([[true], [false]]);
    expect([a.barMenu, a.barOpen, a.barDrag].map((f) => f.mock.calls.length)).toEqual([1, 1, 1]);
    expect(errs).toEqual([]);
  });
  it("waits for its connection, and shows an error thrown at once", async () => {
    const order: string[] = [];
    let open!: () => void;
    const ready = new Promise<void>((r) => (open = r));
    const a = api();
    a.stop.mockImplementation(() => { order.push("stop"); return Promise.resolve(0); });
    const act = barActions(ready, a as BarApi, () => "recording", () => false, () => order.push("error"));
    const p = act.stop();
    expect(order).toEqual([]);
    open();
    await p;
    expect(order).toEqual(["stop"]);
    const bad = { ...api(), stop: () => { throw new Error("no connection"); } } as BarApi;
    const errs: unknown[] = [];
    await barActions(Promise.resolve(), bad, () => "recording", () => false, (e) => errs.push(e)).stop();
    expect((errs[0] as Error).message).toBe("no connection");
  });
  it("go over the shell's command names, the same ones the Calls screen uses", async () => {
    const invoke = vi.fn().mockResolvedValue(undefined);
    setTransport({ kind: "mock", invoke, listen: () => {}, onDragDrop: () => {} } as Transport);
    await recApi.pause(); await recApi.resume(); await recApi.stop(); await recApi.setMicMuted(true);
    await recApi.barMenu(); await recApi.barOpen(); await recApi.barDrag(); await recApi.bar(false); await recApi.muteShortcut(true);
    expect(invoke.mock.calls).toEqual([
      ["cg_rec_pause", undefined], ["cg_rec_resume", undefined], ["cg_rec_stop", undefined], ["cg_rec_set_mic_muted", { muted: true }],
      ["cg_rec_bar_menu", undefined], ["cg_rec_bar_open", undefined], ["cg_rec_bar_drag", undefined], ["cg_rec_bar", { show: false }], ["cg_rec_mute_shortcut", { enable: true }],
    ]);
  });
});

describe("wiring", () => {
  const bar = readFileSync("src/components/RecorderBar.svelte", "utf8");
  const main = readFileSync("src/main.ts", "utf8");
  it("the shell's ?recorder-bar page mounts the bar, ?offer the offer, anything else the app", () => {
    expect(main).toMatch(/q\.has\("offer"\) \? MeetingOffer : q\.has\("recorder-bar"\) \? RecorderBar : App/);
  });
  it("the bar listens to the shell's status (one state with the Calls screen) and asks the engine nothing", () => {
    expect(bar).toMatch(/listen\("rec:\/\/status"/);
    expect(bar).toMatch(/listen\("rec:\/\/stopped"/);
    expect(bar).not.toMatch(/setInterval|setTimeout|\/api\/v1/);
    expect(bar).toMatch(/initTransport\(\)/);
  });
  it("shows Saved with an Open button, a muted mark and the warning dot", () => {
    expect(bar).toMatch(/data-testid="bar-saved"/);
    expect(bar).toMatch(/data-testid="bar-open"/);
    expect(bar).toMatch(/data-testid="bar-muted"/);
    expect(bar).toMatch(/data-testid="bar-warning"[^\n]*title=\{v\.warning\}/);
  });
  it("the Calls screen's panel has the same mute, and Settings has the two switches", () => {
    expect(readFileSync("src/components/RecordPanel.svelte", "utf8")).toMatch(/data-testid="record-mute"[^\n]*R\.setMuted\(/);
    const st = readFileSync("src/components/RecordingSettings.svelte", "utf8");
    expect(st).toMatch(/floating_bar/);
    expect(st).toMatch(/mute_shortcut/);
  });
  it("starting a recording tells the shell whether the bar is switched on (on by default)", () => {
    const store = readFileSync("src/lib/stores/recorder.svelte.ts", "utf8");
    expect(store).toMatch(/show_bar: this\.settings\?\.floating_bar !== false/);
    expect(store).toMatch(/rec:\/\/show-calls/);
  });
});
