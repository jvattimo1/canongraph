<script lang="ts">
  // cg316: one quiet line under the Documents header: how much of what is in the project's tables and
  // headings search can find, a "Check again" button and the documents that were missed.
  import { onMount, untrack } from "svelte";
  import { clearPoll, pollTimeout } from "../lib/visibleTimer";
  import { recallApi, recallDate, recallLine, recallMisses, recallWarning, RECALL_ADVICE, RECALL_NOTE, type RecallStatus } from "../lib/recallCheck";
  import { memory } from "../lib/stores/memory.svelte";

  let { initial = null }: { initial?: RecallStatus | null } = $props();
  let st = $state<RecallStatus | null>(untrack(() => initial));
  let asked = $state(false);
  let timer: ReturnType<typeof setTimeout> | undefined;

  async function load() {
    try {
      st = await recallApi.get();
    } catch {
      /* the line is optional: nothing shows */
    }
    clearPoll(timer);
    if (st?.running || asked) timer = pollTimeout(() => void poll(), 4000);
  }
  async function poll() {
    await load();
    if (!st?.running) asked = false;
  }
  async function again() {
    asked = true;
    try {
      await recallApi.run();
    } catch {
      asked = false;
    }
    await load();
  }
  onMount(() => {
    void load();
    return () => clearPoll(timer);
  });
  $effect(() => {
    void memory.active;
    if (!initial) void load();
  });

  const r = $derived(st?.result ?? null);
  const warn = $derived(recallWarning(r));
  const misses = $derived(recallMisses(r));
  const busy = $derived(asked || !!st?.running);
</script>

{#if r || busy}
  <div class="recall" class:warn data-testid="recall-check">
    <p class="rc-line" data-testid="recall-line">
      {#if r}{recallLine(r)}{#if recallDate(r.at)} · {recallDate(r.at)}{/if}{:else}Search check: running…{/if}
      <button type="button" class="btn btn--ghost btn--sm" onclick={again} disabled={busy} data-testid="recall-again">{busy ? "Checking…" : "Check again"}</button>
    </p>
    {#if r && warn}<p class="rc-warn" data-testid="recall-warning">{RECALL_ADVICE}</p>{/if}
    {#if r}
      <details class="rc-more">
        <summary>What was missed</summary>
        <p class="rc-note" data-testid="recall-note">{RECALL_NOTE}</p>
        {#if misses.length}
          <ul data-testid="recall-misses">
            {#each misses as m, ki (m.name + "#" + ki)}<li>{m.name}: {m.found} of {m.probes} found</li>{/each}
          </ul>
        {:else}
          <p class="rc-note">Nothing was missed.</p>
        {/if}
      </details>
    {/if}
  </div>
{/if}

<style>
  .recall { margin: 4px 0 0; font-size: var(--fs-12); color: var(--text-2); }
  .recall.warn .rc-line { color: var(--warn); }
  .rc-line, .rc-warn, .rc-note { margin: 0 0 2px; }
  .rc-warn { color: var(--warn); }
  .rc-more summary { cursor: pointer; width: fit-content; }
  .rc-more ul { margin: 4px 0 0 16px; padding: 0; }
</style>
