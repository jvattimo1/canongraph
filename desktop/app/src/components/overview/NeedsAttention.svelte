<script lang="ts">
  // cg380 — the one short list of what needs a look on this page (at most two lines); nothing when there is none.
  import type { AttentionItem } from "../../lib/overview";
  let { items, only, onone, onjump }: { items: AttentionItem[]; only: boolean; onone: () => void; onjump: (factId: string) => void } = $props();
</script>

{#if items.length}
  <section class="na" aria-label="Needs attention" data-testid="needs-attention">
    <h2>Needs attention</h2>
    <ul role="list">
      {#each items as a, i (a.kind + "#" + i)}
        {#if a.kind === "one_source"}
          <li data-testid="one-source-line">{a.text} <button type="button" class="linkish" aria-pressed={only} onclick={onone}>{only ? "Show all rows" : "Show only these"}</button></li>
        {:else}
          <li data-testid="newer-line">{a.text} <button type="button" class="linkish" onclick={() => a.fact && onjump(a.fact)}>Go to it</button></li>
        {/if}
      {/each}
    </ul>
  </section>
{/if}

<style>
  .na { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 16px; font-size: var(--fs-12); color: var(--text-1); }
  h2 { margin: 0; font-size: var(--fs-12); font-weight: 600; color: var(--text-0); }
  ul { display: flex; flex-wrap: wrap; gap: 4px 20px; list-style: none; margin: 0; padding: 0; }
  .linkish { margin-left: 4px; border: 0; background: transparent; padding: 0; font: inherit; color: var(--evidence-text); cursor: pointer; text-decoration: underline; }
  .linkish:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
</style>
