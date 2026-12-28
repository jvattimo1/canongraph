<script lang="ts">
  import { alignsRight, formatCell, percentPoints, type PanelRun } from "../../lib/panels";
  import PanelSource from "./PanelSource.svelte";

  let { run }: { run: PanelRun } = $props();
  const cols = $derived((run.display.type === "table" ? run.display.options?.columns : undefined) ?? []);
</script>

<div class="wrap">
  <table>
    <caption class="sr">{run.title}</caption>
    <thead>
      <tr>
        {#each cols as c (c.key)}<th scope="col" class:r={alignsRight(c.format)}>{c.label}</th>{/each}
        <th scope="col">Source</th>
      </tr>
    </thead>
    <tbody>
      {#each run.rows as r, i (i)}
        <tr>
          {#each cols as c (c.key)}
            <td class:r={alignsRight(c.format)} class:num={alignsRight(c.format)}>{formatCell(r.cells[c.key], c.format, c.currency, percentPoints(run.rows, c.key))}</td>
          {/each}
          <td class="s"><PanelSource cite={r.cite} /></td>
        </tr>
      {/each}
    </tbody>
  </table>
</div>

<style>
  .wrap { overflow-x: auto; border: 1px solid var(--line); border-radius: var(--r-panel); }
  table { border-collapse: collapse; width: 100%; font-size: var(--fs-13); }
  th, td { padding: 8px 12px; text-align: left; border-bottom: 1px solid var(--line); vertical-align: top; overflow-wrap: anywhere; }
  th { font-size: var(--fs-12); color: var(--text-1); font-weight: 600; background: var(--bg-2); white-space: nowrap; }
  tr:last-child td { border-bottom: 0; }
  .r { text-align: right; font-variant-numeric: tabular-nums; }
  .s { min-width: 120px; max-width: 260px; }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
</style>
