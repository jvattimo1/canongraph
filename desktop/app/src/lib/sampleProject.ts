// cg249 — "Try the sample project": one click makes a project of invented data (the repository's own data
// room), its files go through the normal import and its facts come from the bundle, so the Overview is full
// and cited with no model call, no Reading switch and nothing sent anywhere. It is labelled as a sample.

import { api } from "./api";
import { memory } from "./stores/memory.svelte";
import { ui } from "./stores/ui.svelte";
import { errorMessage } from "./errors";

/** The line the Overview prints under the title of the sample (the engine sends the same words). */
export const SAMPLE_NOTE =
  "A sample project with invented data. Its facts were prepared in advance; on your own projects they are read from your documents once you switch on Reading.";

/** PURE. Is the sample offered? Only while no project here is already the sample. */
export function sampleOffered(rows: { sample?: boolean }[]): boolean {
  return !rows.some((r) => r.sample);
}

/** cg251: the sample's title on its Overview (the project's folder name is `Sample-Linden`). */
export const SAMPLE_TITLE = "Sample: Linden";

/** cg251: shown in place of a question and of AI opportunities on the sample, which no model reads. */
export const SAMPLE_NO_AI =
  "Not available on the sample project: questions and AI opportunities are written by a model, and nothing in the sample is sent to one. Make a project of your own to use them.";

let busy = false;

/** Make the sample project, open it and go to its Overview. Returns an error sentence or null. */
export async function trySampleProject(): Promise<string | null> {
  if (busy) return null;
  busy = true;
  try {
    const made = await api.makeSample();
    await memory.loadRail();
    await memory.switchMemory(made.name);
    if (memory.active !== made.name) return memory.switchError ?? "Could not open the sample project.";
    ui.go("overview");
    return null;
  } catch (e) {
    return errorMessage(e);
  } finally {
    busy = false;
  }
}
