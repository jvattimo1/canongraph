<script lang="ts">
  // One panel run, drawn: `problems` replace the content with a plain message (never an empty box),
  // an empty result says so, and each display type has its own small renderer.
  import { problemText, rowsLine, uncitedLine, type PanelRun } from "../../lib/panels";
  import PanelTable from "./PanelTable.svelte";
  import PanelList from "./PanelList.svelte";
  import PanelNumber from "./PanelNumber.svelte";
  import PanelChart from "./PanelChart.svelte";
  import PanelTimeline from "./PanelTimeline.svelte";
  import PanelChecklist from "./PanelChecklist.svelte";

  let { run }: { run: PanelRun } = $props();
  const problem = $derived(problemText(run));
  const type = $derived(run.display.type);
</script>

{#if problem}
  <div class="msg warn" role="status" data-testid="panel-problem"><b>This panel cannot be drawn</b><span>{problem}</span></div>
{:else if run.rows.length === 0}
  <div class="msg" role="status" data-testid="panel-empty"><b>Nothing to show yet</b><span>The saved script found no rows in this project's documents.</span></div>
{:else}
  {#if type === "table"}<PanelTable {run} />
  {:else if type === "list"}<PanelList {run} />
  {:else if type === "number"}<PanelNumber {run} />
  {:else if type === "chart"}<PanelChart {run} />
  {:else if type === "timeline"}<PanelTimeline {run} />
  {:else if type === "checklist"}<PanelChecklist {run} />
  {/if}
  <p class="foot faint" data-testid="panel-foot">{rowsLine(run.rows.length, run.truncated)}{#if run.uncited_rows} · {uncitedLine(run.uncited_rows)}{/if}</p>
  {#each run.notes ?? [] as n, ki (n + "#" + ki)}<p class="foot faint">{n}</p>{/each}
{/if}

<style>
  .msg { display: grid; gap: 4px; padding: 14px 16px; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); font-size: var(--fs-13); }
  .msg span { color: var(--text-1); font-size: var(--fs-12); overflow-wrap: anywhere; }
  .msg.warn { border-color: var(--warn); }
  .foot { margin: 8px 0 0; font-size: var(--fs-12); }
</style>
