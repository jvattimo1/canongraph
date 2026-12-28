<script lang="ts">
  // cg171 — one of the project's saved panels, drawn with the panel renderers (Outputs > Panels).
  import { untrack } from "svelte";
  import PanelView from "../panels/PanelView.svelte";
  import { panelsApi, type PanelRun, type PanelSummary } from "../../lib/panels";
  import { errorMessage } from "../../lib/errors";
  // cg174: while the page is being edited the panel can be pointed at another saved panel
  let { name, onTitle, editing = false, onpoint }: { name: string; onTitle?: (t: string) => void; editing?: boolean; onpoint?: (panel: string) => void } = $props();
  let choices = $state<PanelSummary[]>([]);
  $effect(() => {
    if (editing && !choices.length) panelsApi.list().then((r) => (choices = r.panels)).catch(() => (choices = []));
  });
  let run = $state<PanelRun | null>(null);
  let err = $state<string | null>(null);
  $effect(() => {
    const n = name;
    untrack(() => {
      run = null;
      err = null;
      panelsApi.run(n).then((r) => { run = r; onTitle?.(r.title); }).catch((e) => (err = errorMessage(e)));
    });
  });
</script>

<div class="pb" data-testid="panel-block">
  {#if editing && onpoint}
    <label class="pt">Show panel
      <select value={name} onchange={(e) => onpoint?.((e.currentTarget as HTMLSelectElement).value)} data-testid="panel-point">
        {#if !choices.some((c) => c.name === name)}<option value={name}>{name}</option>{/if}
        {#each choices as c, ki (c.name + "#" + ki)}<option value={c.name}>{c.title}</option>{/each}
      </select>
    </label>
  {/if}
  {#if err}
    <p class="msg"><b>This panel cannot be shown.</b> <span class="faint">{err}</span></p>
  {:else if !run}
    <span class="skeleton" style="height:90px"></span>
  {:else}
    <PanelView {run} />
  {/if}
</div>

<style>
  .pb { min-width: 0; }
  .pt { display: flex; align-items: center; gap: 8px; font-size: var(--fs-12); color: var(--text-1); margin-bottom: 8px; }
  .pt select { max-width: 100%; }
  .msg { margin: 0; padding: 14px 16px; border: 1px solid var(--warn); border-radius: var(--r-panel); font-size: var(--fs-13); }
</style>
