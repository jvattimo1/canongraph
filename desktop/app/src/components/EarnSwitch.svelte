<script lang="ts">
  // cg332: Settings > Project > Reading: let what re-reading learns about a document change how it is used once it has
  // proved right. On by default; off, every note is only shown, at once. Beside it: how many documents it changes now.
  import { untrack } from "svelte";
  import { rereading, type RereadingStatus } from "../lib/api";
  import { errorMessage } from "../lib/errors";
  import { affectedLine, SWITCH_HINT, SWITCH_LABEL } from "../lib/rereadNotes";
  import { memory } from "../lib/stores/memory.svelte";
  import { ui } from "../lib/stores/ui.svelte";

  let st = $state<RereadingStatus | null>(null);
  let error = $state<string | null>(null);
  let busy = $state(false);
  let showing = $state(false);

  async function load() {
    try { st = await rereading.status(); error = null; } catch (e) { error = errorMessage(e); }
  }
  async function set(on: boolean) {
    busy = true;
    try { st = await rereading.set({ act: on }); error = null; } catch (e) { error = errorMessage(e); await load(); }
    busy = false;
  }
  $effect(() => { void memory.active; untrack(() => void load()); });
  const n = $derived(st?.affected?.count ?? 0);
</script>

<section class="earn" data-testid="earn-switch">
  <h3>Reading</h3>
  <label class="row"><input type="checkbox" checked={st?.act !== false} disabled={busy || !st} onchange={(e) => void set(e.currentTarget.checked)} data-testid="earn-on" /> {SWITCH_LABEL}</label>
  <p class="faint">{SWITCH_HINT}</p>
  {#if st && st.act !== false}
    <p class="faint" data-testid="earn-count">{affectedLine(n)}{#if n > 0} · <button type="button" class="link" onclick={() => (showing = !showing)} data-testid="earn-see">{showing ? "hide them" : "see them"}</button>{/if}</p>
    {#if showing && st.affected}
      <ul class="docs" data-testid="earn-docs">
        {#each st.affected.documents as d, ki (d + "#" + ki)}
          <li><button type="button" class="link" onclick={() => ui.go("library", d)}>{d}</button></li>
        {/each}
      </ul>
    {/if}
  {/if}
  {#if error}<p class="err" role="alert">{error}</p>{/if}
</section>

<style>
  .earn { display: grid; gap: 6px; margin-top: 16px; }
  .row { display: flex; gap: 10px; align-items: center; font-size: var(--fs-13); }
  .docs { margin: 0; padding-left: 18px; font-size: var(--fs-12); }
  h3 { margin: 0; }
  p { margin: 0; }
  .err { color: var(--danger); }
</style>
