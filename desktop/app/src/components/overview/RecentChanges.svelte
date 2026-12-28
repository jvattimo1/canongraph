<script lang="ts">
  // cg337 — a quiet line near the top of the Overview: what an AI app added to the page without asking, with Undo.
  // Only when there is something to say. More than one collapses behind "and N more". Undo is the same call the mark
  // on a block makes (overviewStore.undoDirect). All text is set as text, never as markup.
  import { moreLine, recentLine, type RecentChange } from "../../lib/direct";
  let { rows, onundo }: { rows: RecentChange[]; onundo: (id: string) => void } = $props();
  let open = $state(false);
  const first = $derived(rows[0]);
  const rest = $derived(rows.slice(1));
</script>

{#snippet one(r: RecentChange)}
  <span data-testid="recent-text">{recentLine(r)}</span>
  {#if r.undone}<span class="dot" aria-hidden="true">&middot;</span><span data-testid="recent-undone">Undone</span>
  {:else if r.undo}<span class="dot" aria-hidden="true">&middot;</span><button type="button" class="lnk" data-testid="recent-undo" onclick={() => onundo(r.id)}>Undo</button>{/if}
{/snippet}

{#if first}
  <div class="rc faint" data-testid="recent-changes">
    <p class="row">{@render one(first)}
      {#if rest.length}<span class="dot" aria-hidden="true">&middot;</span><button type="button" class="lnk" data-testid="recent-more" aria-expanded={open} onclick={() => (open = !open)}>{open ? "Show less" : moreLine(rest.length)}</button>{/if}
    </p>
    {#if open}
      {#each rest as r (r.id)}<p class="row" data-testid="recent-extra">{@render one(r)}</p>{/each}
    {/if}
  </div>
{/if}

<style>
  .rc { display: grid; gap: 2px; margin: 0 0 8px; font-size: var(--fs-12); }
  .row { margin: 0; display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
  .dot { color: var(--text-2); }
  .lnk { border: 0; background: transparent; padding: 0; font: inherit; color: var(--evidence-text); cursor: pointer; text-decoration: underline; }
  .lnk:focus-visible { outline: 2px solid var(--accent-ring); border-radius: 2px; }
</style>
