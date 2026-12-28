<script lang="ts">
  // "Sample" next to the memory name while a sample project is open, with one-click delete.
  import Icon from "../Icon.svelte";
  import { tutorial } from "../../lib/tutorial/store.svelte";
  import { deleteSample, isAnySample } from "../../lib/tutorial/sample";
  import { memory } from "../../lib/stores/memory.svelte";
  import { ui } from "../../lib/stores/ui.svelte";

  let busy = $state(false);
  const on = $derived(isAnySample(memory.active));

  async function del() {
    const name = memory.active;
    if (!name) return;
    busy = true;
    const err = await deleteSample(name);
    busy = false;
    if (err) ui.toast("warn", "Could not delete the sample", err);
  }
</script>

{#if on}
  <span class="sb" data-tour="sample-badge">
    <span class="lbl mono">Sample</span>
    <button type="button" class="del" disabled={busy} onclick={() => void del()} title="Delete this sample project and go back to your own" aria-label="Delete the sample project">
      {#if busy}<span class="spinner"></span>{:else}<Icon name="trash" size={12} />{/if}<span>Delete</span>
    </button>
  </span>
{/if}

<style>
  .sb {
    flex: none;
    white-space: nowrap;
    display: inline-flex;
    align-items: center;
    gap: 2px;
    margin-left: 10px;
    padding: 2px 2px 2px 8px;
    border-radius: var(--r-chip);
    border: 1px dashed var(--warn);
    background: var(--warn-soft);
    font-size: var(--fs-11);
  }
  .lbl {
    color: var(--warn);
    letter-spacing: 0.06em;
    text-transform: uppercase;
  }
  .del {
    white-space: nowrap;
    display: inline-flex;
    align-items: center;
    gap: 5px;
    height: 20px;
    padding: 0 8px;
    border-radius: var(--r-chip);
    color: var(--text-1);
  }
  .del:hover:not(:disabled) {
    background: var(--bg-3);
    color: var(--text-0);
  }
</style>
