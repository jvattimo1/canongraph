// "Try it with sample data": a separate memory, clearly labelled Sample, filled from a small
// fictional corpus bundled with the app (Harbor Analytics — a made-up logistics-software company;
// the same corpus the real-engine end-to-end run uses). It goes through the NORMAL import tray, so
// the person sees exactly what a real drop does. One click deletes it and returns them to the
// memory they came from.

import { tick } from "svelte";
import { api } from "../api";
import { memory } from "../stores/memory.svelte";
import { importer } from "../stores/importer.svelte";
import { ui } from "../stores/ui.svelte";
import { errorMessage, isCancelled } from "../errors";
import { exclusiveCall, samplePath, sampleNames } from "./signals";
import { tutorial } from "./store.svelte";

export const SAMPLE_BASE = "Sample-Harbor-Analytics";

/** PURE. The first free name: Sample-Harbor-Analytics, -2, -3 … */
export function sampleName(existing: string[]): string {
  if (!existing.includes(SAMPLE_BASE)) return SAMPLE_BASE;
  for (let i = 2; i < 100; i++) if (!existing.includes(`${SAMPLE_BASE}-${i}`)) return `${SAMPLE_BASE}-${i}`;
  return `${SAMPLE_BASE}-${Date.now()}`;
}

let busy = false;

/** Create the sample memory, switch to it, import the corpus. Returns an error message or null. */
export async function trySample(opts: { tour?: boolean } = {}): Promise<string | null> {
  if (busy) return null;
  busy = true;
  try {
    const from = memory.active;
    const name = sampleName(memory.memories.map((m) => m.name));
    const err = await memory.createMemory(name, "universal");
    if (err) return err;
    tutorial.rememberSample(name, from);
    await memory.switchMemory(name);
    if (memory.active !== name) return memory.switchError ?? "Could not open the sample project.";
    ui.go("ask");
    if (opts.tour) tutorial.start(0);
    // let the switched memory's (empty) library and graph settle first — the first bloom plays
    // only for a drop into an empty memory
    await tick();
    await new Promise((r) => setTimeout(r, 60));
    // the normal import path: the tray, background extraction, the first bloom
    importer.enqueue(sampleNames().map(samplePath));
    return null;
  } catch (e) {
    return errorMessage(e);
  } finally {
    busy = false;
  }
}

/** cg265: a sample project of either kind: the older tutorial's (this install made it) or the engine's own
 *  (its project row carries `sample`). The rail's badge and the delete both go by this. */
export function isAnySample(name: string | null): boolean {
  return !!name && (tutorial.isSample(name) || memory.memories.some((m) => m.name === name && !!m.sample));
}

/** Delete a sample memory this install created, after switching away from it. */
export async function deleteSample(name: string): Promise<string | null> {
  if (!isAnySample(name)) return "Only a sample project can be deleted from here.";
  try {
    if (memory.active === name) {
      // let the sample's own background reading finish first: deleting a memory resets the engine's
      // open stores, and a job still writing into it would fail loudly
      for (let i = 0; i < 40; i++) {
        const st = await api.extractionStatus().catch(() => null);
        if (!st || (st as { idle?: boolean }).idle !== false) break;
        await new Promise((r) => setTimeout(r, 500));
      }
      const back = tutorial.p.returnTo && memory.memories.some((m) => m.name === tutorial.p.returnTo) ? tutorial.p.returnTo : memory.memories.find((m) => m.name !== name)?.name;
      if (!back) return "Create another project first — the sample is the only one.";
      await memory.switchMemory(back);
      if (memory.active === name) return memory.switchError ?? "Could not switch away from the sample.";
    }
    await exclusiveCall("/api/v1/profiles/delete", { name, confirm: true });
    tutorial.forgetSample(name);
    await memory.loadRail();
    ui.toast("ok", "Sample deleted", "Your own projects were not touched.");
    return null;
  } catch (e) {
    // Cancel in the system dialog Rust shows before a delete: the sample stays, nothing to report.
    if (isCancelled(e)) return null;
    return errorMessage(e);
  }
}
