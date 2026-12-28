// cg43 — what the app says while the engine builds the graph for the first time on a large memory.
// The engine answers /viewdata at once with `status: "building"` and the phase it is in; the Graph
// tab shows this text and asks again. It is not an error and never looks like one.

export interface BuildingInfo {
  phase?: string;
  elapsed?: number;
  retry_after?: number;
}

/** "Preparing your graph… checking trust · 12 s" — the phase and the seconds so far, when known. */
export function preparingText(b: BuildingInfo | null | undefined): string {
  const head = "Preparing your graph…";
  if (!b) return head;
  const phase = b.phase && b.phase !== "starting" ? ` ${b.phase}` : "";
  const secs = typeof b.elapsed === "number" && b.elapsed >= 1 ? ` · ${Math.round(b.elapsed)} s` : "";
  return `${head}${phase}${secs}`;
}

/** How long to wait before asking again: the engine's hint, kept between 0.5 s and 5 s. */
export function retryDelayMs(b: BuildingInfo | null | undefined): number {
  const s = typeof b?.retry_after === "number" ? b.retry_after : 1.5;
  return Math.round(Math.min(5, Math.max(0.5, s)) * 1000);
}
