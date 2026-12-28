// cg212 — the small floating recorder bar. Its own window loads this page (`index.html?recorder-bar`),
// hears the shell's `rec://status` (the SAME status the Calls screen draws, so pausing in one shows
// in the other at once) and calls the same commands the Record panel calls. This module holds the
// PURE parts: what the bar shows from a status, and what each control sends.
import { clockText, silenceWarning, type Phase, type RecStatus, type TrackStatus } from "./recorder";

/** How long "Saved · Open" stays before the shell closes the bar (the shell owns the timer). */
export const SAVED_SHOWN_S = 6;

/** A level under this is drawn flat: quiet is quiet, never a fake animation. */
export const FLOOR = 0.02;

export type BarMode = "live" | "paused" | "saved";

export interface BarView {
  mode: BarMode;
  clock: string;
  /** 0..1 width of the "others" and "you" meters (0 = flat) */
  others: number;
  mine: number;
  /** your side is muted in CanonGraph: the mic meter is flat and marked */
  muted: boolean;
  /** the amber dot, with this sentence on hover; null = no dot */
  warning: string | null;
  /** what is being recorded, as text */
  input: string;
  output: string;
  /** the label of the pause button */
  pauseLabel: "Pause" | "Resume";
}

/** PURE. A level (0..1) as a meter width: flat when quiet or muted. */
export function meterWidth(level: number | null | undefined, muted = false): number {
  if (muted) return 0;
  const v = Number(level);
  if (!Number.isFinite(v) || v < FLOOR) return 0;
  return Math.min(v, 1);
}

/** PURE. The amber dot's sentence: no sound from the others first, then a track that is not running. */
export function barWarning(s: Pick<RecStatus, "mic" | "system"> | null | undefined): string | null {
  if (!s) return null;
  const quiet = silenceWarning(s.system);
  if (quiet) return quiet;
  if (s.system?.error) return `The Mac's sound is not being recorded: ${s.system.error}`;
  if (s.mic?.error) return `Your microphone is not being recorded: ${s.mic.error}`;
  return null;
}

function deviceText(kind: "input" | "output", t: TrackStatus | null | undefined): string {
  const label = kind === "input" ? "Input" : "Output";
  if (!t) return `${label}: none`;
  if (t.error) return `${label}: not recording`;
  return `${label}: ${t.device ?? "starting"}`;
}

/** PURE. What the bar draws for a status. `saved` is true once the recording that was on screen stopped. */
export function barView(s: RecStatus | null | undefined, saved = false): BarView {
  const live = s?.phase === "recording" || s?.phase === "paused";
  const mode: BarMode = live ? (s!.phase === "paused" ? "paused" : "live") : "saved";
  const muted = !!s?.mic?.muted;
  const paused = s?.phase === "paused";
  return {
    mode: live || !saved ? mode : "saved",
    clock: clockText(s?.elapsed_s),
    // a paused recording draws flat meters (nothing is being written)
    others: paused ? 0 : meterWidth(s?.system?.level),
    mine: paused ? 0 : meterWidth(s?.mic?.level, muted),
    muted,
    warning: live && !paused ? barWarning(s) : null,
    input: deviceText("input", s?.mic),
    output: deviceText("output", s?.system),
    pauseLabel: paused ? "Resume" : "Pause",
  };
}

export interface BarApi {
  pause: () => Promise<unknown>;
  resume: () => Promise<unknown>;
  stop: () => Promise<unknown>;
  setMicMuted: (muted: boolean) => Promise<unknown>;
  barMenu: () => Promise<unknown>;
  barOpen: () => Promise<unknown>;
  barDrag: () => Promise<unknown>;
}

/** The controls, each calling exactly the command the Calls screen calls for the same thing. Every
 *  call runs inside a promise chain, so an error thrown at once reaches `onError`. */
export function barActions(ready: Promise<unknown>, api: BarApi, phase: () => Phase | undefined, muted: () => boolean, onError: (e: unknown) => void) {
  const go = (f: () => Promise<unknown>) => ready.then(f).then(() => undefined).catch(onError);
  return {
    pauseResume: () => go(() => (phase() === "paused" ? api.resume() : api.pause())),
    stop: () => go(() => api.stop()),
    toggleMute: () => go(() => api.setMicMuted(!muted())),
    menu: () => go(() => api.barMenu()),
    open: () => go(() => api.barOpen()),
    drag: () => go(() => api.barDrag()),
  };
}
