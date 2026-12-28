<script lang="ts">
  // cg249 — "Try the sample project": beside New project (first run, Settings → Projects). Invented data,
  // prepared answers; nothing is read by a model or sent anywhere.
  import Icon from "./Icon.svelte";
  import { memory } from "../lib/stores/memory.svelte";
  import { sampleOffered, trySampleProject } from "../lib/sampleProject";

  let busy = $state(false);
  let err = $state<string | null>(null);
  const offered = $derived(sampleOffered(memory.memories));

  async function go() {
    busy = true;
    err = null;
    err = await trySampleProject();
    busy = false;
  }
</script>

{#if offered}
  <div class="sp" data-testid="sample-project">
    <button type="button" class="btn btn--lg" disabled={busy} onclick={() => void go()}>
      {#if busy}<span class="spinner"></span>{:else}<Icon name="sparkle" size={14} />{/if}
      {busy ? "Setting up the sample…" : "Try the sample project"}
    </button>
    <span class="faint">A made-up engineering company’s data room with a full, cited Overview. Invented data; nothing is sent anywhere.</span>
    {#if err}<span class="err" role="alert">{err}</span>{/if}
  </div>
{/if}

<style>
  .sp {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 6px;
    margin-top: 12px;
    text-align: center;
    font-size: var(--fs-12);
    max-width: 420px;
  }
  .err {
    color: var(--danger);
  }
</style>
