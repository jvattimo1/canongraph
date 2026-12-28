<script lang="ts">
  // Settings → Projects → Details of the active project (cg149): the one-line description and the
  // links chosen when it was created stay editable here. Linking is the same card route the
  // Models → This project panel uses (canongraph/cards.py): both projects look into each other.
  import { untrack } from "svelte";
  import { projectCard, type ProjectCard } from "../lib/api";
  import { errorMessage } from "../lib/errors";
  import { ABOUT_MAX, cleanLine } from "../lib/newProject";
  import { memory } from "../lib/stores/memory.svelte";

  let pc = $state<ProjectCard | null>(null);
  let about = $state("");
  let error = $state<string | null>(null);
  let busy = $state(false);
  let saved = $state(false);

  async function load() {
    try {
      pc = await projectCard.get();
      about = pc.about ?? "";
      error = null;
    } catch (e) {
      error = errorMessage(e);
    }
  }
  $effect(() => {
    void memory.active;
    untrack(() => void load());
  });

  async function act(fn: () => Promise<ProjectCard>) {
    busy = true;
    saved = false;
    try {
      pc = await fn();
      about = pc.about ?? about;
      error = null;
      saved = true;
    } catch (e) {
      error = errorMessage(e);
    } finally {
      busy = false;
    }
  }
</script>

<h2>Details of {memory.active}</h2>
<form class="det" onsubmit={(e) => { e.preventDefault(); void act(() => projectCard.setAbout(cleanLine(about))); }}>
  <label class="field">
    <span class="label">What is this project about?</span>
    <input class="input" bind:value={about} maxlength={ABOUT_MAX} placeholder="Buy-side diligence on a regional logistics company" autocomplete="off" />
  </label>
  <button type="submit" class="btn btn--sm" disabled={busy || !pc || cleanLine(about) === (pc.about ?? "")}>Save</button>
</form>
<div role="status">{#if saved}<p class="hint">Saved.</p>{/if}</div>
<div role="alert">{#if error}<p class="err">{error}</p>{/if}</div>

<style>
  h2 { font-size: var(--fs-13); font-weight: 600; margin: 30px 0 12px; }
  .det { display: flex; gap: 10px; align-items: flex-end; flex-wrap: wrap; }
  .field { display: grid; gap: 6px; width: min(520px, 100%); }
  .hint { font-size: var(--fs-12); color: var(--text-2); }
  .err { color: var(--danger); font-size: var(--fs-12); }
</style>
