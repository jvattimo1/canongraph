<script lang="ts">
  // A bar or line chart drawn as inline SVG (no chart library). Values are readable: axis ticks,
  // x labels thinned to fit, and a table of the same numbers below for exact values and sources.
  import { CHART, chartGeometry, formatCell, percentPoints, type PanelRun } from "../../lib/panels";
  import PanelSource from "./PanelSource.svelte";

  let { run }: { run: PanelRun } = $props();
  const o = $derived(run.display.type === "chart" ? run.display.options : null);
  const g = $derived(o ? chartGeometry(run.rows, o) : null);
  const showValues = $derived(!!g && run.rows.length <= 12);
</script>

{#if o && g}
  {#if g.empty}
    <p class="faint" data-testid="chart-empty">There is nothing to chart yet.</p>
  {:else}
    <figure>
      <svg viewBox="0 0 {CHART.w} {CHART.h}" role="img" aria-label={g.summary} data-testid="panel-chart">
        {#each g.ticks as t, ki (t.value + "#" + ki)}
          <line x1={CHART.left} x2={CHART.w - CHART.right} y1={t.y} y2={t.y} class="grid" />
          <text x={CHART.left - 8} y={t.y + 4} text-anchor="end" class="tick">{t.label}</text>
        {/each}
        <line x1={CHART.left} x2={CHART.w - CHART.right} y1={g.zeroY} y2={g.zeroY} class="zero" />
        {#each g.xLabels as l, ki (l.row + "#" + ki)}
          <text x={l.x} y={CHART.h - CHART.bottom + 18} text-anchor="middle" class="tick">{l.label.length > 12 ? l.label.slice(0, 11) + "…" : l.label}</text>
        {/each}
        {#if o.kind === "bar"}
          {#each g.bars as b, ki (`${b.row}-${b.series}` + "#" + ki)}
            <rect x={b.x} y={b.y} width={b.w} height={b.h} fill={b.color} rx="2"><title>{b.label}: {formatCell(b.value, o.format ?? "number", o.currency, true)}</title></rect>
            {#if showValues}<text x={b.x + b.w / 2} y={b.value >= 0 ? b.y - 4 : b.y + b.h + 12} text-anchor="middle" class="val">{formatCell(b.value, o.format ?? "number", o.currency, true)}</text>{/if}
          {/each}
        {:else}
          {#each g.series as s (s.key)}
            {#if s.path}<path d={s.path} fill="none" stroke={s.color} stroke-width="2" stroke-linejoin="round" />{/if}
            {#each s.points as p, ki (p.row + "#" + ki)}
              <circle cx={p.x} cy={p.y} r={g.series[0].points.length > 60 ? 1.5 : 3.5} fill={s.color}><title>{p.label}: {formatCell(p.value, o.format ?? "number", o.currency, true)}</title></circle>
            {/each}
          {/each}
        {/if}
      </svg>
      {#if o.y.length > 1}
        <figcaption>
          {#each g.series as s (s.key)}<span class="key"><i style="background:{s.color}"></i>{s.key}</span>{/each}
        </figcaption>
      {/if}
    </figure>
    <details class="vals">
      <summary>Show the numbers and their sources</summary>
      <table>
        <thead><tr><th scope="col">{o.x}</th>{#each o.y as y, ki (y + "#" + ki)}<th scope="col" class="r">{y}</th>{/each}<th scope="col">Source</th></tr></thead>
        <tbody>
          {#each run.rows as r, i (i)}
            <tr><td>{formatCell(r.cells[o.x])}</td>{#each o.y as y, ki (y + "#" + ki)}<td class="r num">{formatCell(r.cells[y], o.format ?? "number", o.currency, percentPoints(run.rows, y))}</td>{/each}<td><PanelSource cite={r.cite} /></td></tr>
          {/each}
        </tbody>
      </table>
    </details>
  {/if}
{/if}

<style>
  figure { margin: 0; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); padding: 10px; }
  svg { width: 100%; height: auto; display: block; }
  .grid { stroke: var(--line); stroke-width: 1; }
  .zero { stroke: var(--line-strong); stroke-width: 1.25; }
  .tick { fill: var(--text-1); font-size: 11px; font-variant-numeric: tabular-nums; }
  .val { fill: var(--text-0); font-size: 10.5px; font-variant-numeric: tabular-nums; }
  figcaption { display: flex; gap: 14px; flex-wrap: wrap; font-size: var(--fs-12); color: var(--text-1); padding: 4px 6px 0; }
  .key { display: inline-flex; gap: 6px; align-items: center; }
  .key i { width: 10px; height: 10px; border-radius: 3px; display: inline-block; }
  .vals { margin-top: 8px; font-size: var(--fs-12); }
  .vals summary { cursor: pointer; color: var(--text-1); }
  .vals table { border-collapse: collapse; width: 100%; margin-top: 6px; }
  .vals th, .vals td { padding: 5px 8px; border-bottom: 1px solid var(--line); text-align: left; }
  .r { text-align: right; }
</style>
