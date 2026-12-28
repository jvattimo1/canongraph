<script lang="ts">
  import { formatCell, percentPoints, type PanelRun } from "../../lib/panels";
  import PanelSource from "./PanelSource.svelte";

  let { run }: { run: PanelRun } = $props();
  const o = $derived(run.display.type === "number" ? run.display.options : null);
  const r = $derived(run.rows[0] ?? null);
</script>

{#if o && r}
  <div class="big" data-testid="panel-number">
    <span class="fig num">{formatCell(r.cells[o.value], o.format, o.currency, percentPoints(run.rows, o.value))}</span>
    <span class="lbl">{o.label}</span>
    <PanelSource cite={r.cite} />
  </div>
{/if}

<style>
  .big { display: grid; gap: 6px; justify-items: start; padding: 20px 22px; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); }
  .fig { font-size: 44px; line-height: 1.05; font-weight: 600; letter-spacing: -0.02em; color: var(--text-0); font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
  .lbl { font-size: var(--fs-13); color: var(--text-1); }
</style>
