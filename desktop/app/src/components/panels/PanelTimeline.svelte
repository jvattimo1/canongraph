<script lang="ts">
  import { formatCell, sortTimeline, type PanelRun } from "../../lib/panels";
  import PanelSource from "./PanelSource.svelte";

  let { run }: { run: PanelRun } = $props();
  const o = $derived(run.display.type === "timeline" ? run.display.options : null);
  const rows = $derived(o ? sortTimeline(run.rows, o.date) : []);
</script>

{#if o}
  <ol>
    {#each rows as r, i (i)}
      <li>
        <span class="when num">{formatCell(r.cells[o.date], "date")}</span>
        <span class="dot" aria-hidden="true"></span>
        <span class="what">{formatCell(r.cells[o.label])}<span class="s"><PanelSource cite={r.cite} /></span></span>
      </li>
    {/each}
  </ol>
{/if}

<style>
  ol { list-style: none; margin: 0; padding: 0; display: grid; gap: 0; }
  li { display: grid; grid-template-columns: 110px 14px minmax(0, 1fr); gap: 10px; padding: 8px 0; align-items: start; font-size: var(--fs-13); border-left: 0; }
  .when { color: var(--text-1); text-align: right; font-size: var(--fs-12); padding-top: 2px; }
  .dot { width: 9px; height: 9px; margin-top: 5px; border-radius: 50%; background: var(--accent); justify-self: center; }
  .what { display: grid; gap: 3px; color: var(--text-0); overflow-wrap: anywhere; justify-items: start; }
</style>
