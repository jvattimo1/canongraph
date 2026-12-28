<script lang="ts">
  // cg174 — the disagreements the person settled: the answer they chose, the reason they typed, and Undo.
  // (The Conflicts screen that listed them is hidden.) Undo is the Conflicts route that always undid them.
  import { overviewStore as S } from "../../lib/stores/overview.svelte";
  import { dayText } from "../../lib/briefing";
  import type { Decision } from "../../lib/overview";
  let { items }: { items: Decision[] } = $props();
</script>

<ul class="dec" role="list" data-testid="decisions">
  {#each items as d (d.id)}
    <li class="d" data-testid="decision">
      <div class="q">{d.question}</div>
      <div class="a"><span class="k">You settled it as</span> <b>{d.answer}</b></div>
      {#if d.reason}<div class="r"><span class="k">Your reason</span> {d.reason}</div>{/if}
      <div class="foot">
        {#if d.at}<span class="when">{dayText(d.at)}</span>{/if}
        <button type="button" class="btn btn--sm" aria-label="Undo: {d.question}" onclick={() => void S.undoDecision(d.id)}>Undo</button>
      </div>
    </li>
  {/each}
</ul>

<style>
  .dec { list-style: none; margin: 0; padding: 0; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); }
  .d { display: grid; gap: 3px; padding: 10px 12px; border-bottom: 1px solid var(--line); }
  .d:last-child { border-bottom: 0; }
  .q { font-size: var(--fs-13); font-weight: 600; color: var(--text-0); overflow-wrap: anywhere; }
  .a, .r { font-size: var(--fs-13); color: var(--text-1); overflow-wrap: anywhere; }
  .k { font-size: var(--fs-11); letter-spacing: 0.06em; text-transform: uppercase; color: var(--text-2); margin-right: 6px; }
  .foot { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-top: 4px; }
  .when { font-size: var(--fs-12); color: var(--text-2); }
</style>
