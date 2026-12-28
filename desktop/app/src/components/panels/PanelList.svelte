<script lang="ts">
  import { formatCell, type PanelRun } from "../../lib/panels";
  import PanelSource from "./PanelSource.svelte";

  let { run }: { run: PanelRun } = $props();
  const o = $derived(run.display.type === "list" ? run.display.options : null);
</script>

{#if o}
  <ul>
    {#each run.rows as r, i (i)}
      <li>
        <div class="t">{formatCell(r.cells[o.title])}</div>
        {#if o.detail}<div class="d">{formatCell(r.cells[o.detail])}</div>{/if}
        <div class="s"><PanelSource cite={r.cite} /></div>
      </li>
    {/each}
  </ul>
{/if}

<style>
  ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 6px; }
  li { padding: 10px 12px; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); display: grid; gap: 3px; }
  .t { font-size: var(--fs-13); font-weight: 600; color: var(--text-0); overflow-wrap: anywhere; }
  .d { font-size: var(--fs-12); color: var(--text-1); overflow-wrap: anywhere; }
  .s { margin-top: 2px; }
</style>
