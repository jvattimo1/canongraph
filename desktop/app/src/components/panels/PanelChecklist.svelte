<script lang="ts">
  import { checklistSummary, formatCell, type PanelRun } from "../../lib/panels";
  import PanelSource from "./PanelSource.svelte";

  let { run }: { run: PanelRun } = $props();
  const o = $derived(run.display.type === "checklist" ? run.display.options : null);
</script>

{#if o}
  <p class="sum faint">{checklistSummary(run.rows, o.done)}</p>
  <ul>
    {#each run.rows as r, i (i)}
      {@const done = r.cells[o.done] === true}
      <li>
        <!-- read-only: the tick is drawn from the data; nothing here can be changed -->
        <span class="box" class:on={done} role="img" aria-label={done ? "Done" : "Not done"}>{done ? "✓" : ""}</span>
        <span class="txt" class:done>{formatCell(r.cells[o.label])}</span>
        <PanelSource cite={r.cite} />
      </li>
    {/each}
  </ul>
{/if}

<style>
  .sum { margin: 0 0 6px; font-size: var(--fs-12); }
  ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; }
  li { display: flex; gap: 10px; align-items: center; padding: 8px 10px; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); flex-wrap: wrap; }
  .box { width: 18px; height: 18px; border-radius: 5px; border: 1.5px solid var(--text-2); display: grid; place-items: center; font-size: 12px; color: var(--text-on-accent); flex: none; }
  .box.on { background: var(--ok); border-color: var(--ok); }
  .txt { flex: 1; min-width: 0; font-size: var(--fs-13); color: var(--text-0); overflow-wrap: anywhere; }
  .txt.done { color: var(--text-1); text-decoration: line-through; }
</style>
