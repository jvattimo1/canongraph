<script lang="ts">
  // cg185b — under the P&L: which statement it was read from and why that one, with a small Change
  // control listing the other statements the project holds (documents and sheets of the person's own)
  // and "Choose automatically". The engine reads the P&L again behind a choice.
  import { overviewStore as S } from "../../lib/stores/overview.svelte";
  import { docShort, pnlSourceLines, type FinancialsData } from "../../lib/overview";

  let { pnl }: { pnl: NonNullable<FinancialsData["pnl"]> } = $props();
  const sp = $derived(pnl.spine!);
  const text = $derived(pnlSourceLines(sp));
  const others = $derived((pnl.statements ?? []).filter((x) => !x.chosen));
  let open = $state(false);
  const choose = (doc_id: string | null, sheet: string | null) => {
    open = false;
    void S.setPnlSource(doc_id, sheet);
  };
</script>

<div class="src" data-testid="pnl-source">
  <p class="line">
    <span class="from" title={sp.document}>{text.from}</span>{#if text.why}<span class="why"> {text.why}</span>{/if}
    {#if others.length || sp.how === "choice"}
      <button type="button" class="btn btn--ghost btn--sm" aria-expanded={open} aria-controls="pnl-pick" onclick={() => (open = !open)}>Change</button>
    {/if}
  </p>
  {#if open}
    <ul id="pnl-pick" class="pick" role="list" data-testid="pnl-pick">
      {#each others as x, ki (x.doc_id + "|" + x.sheet + "#" + ki)}
        <li><button type="button" class="opt" onclick={() => choose(x.doc_id, x.sheet)}><span class="nm" title={x.document}>{docShort(x.document)}{x.sheet ? ` · ${x.sheet}` : ""}</span><span class="meta">{x.lines} lines, {x.years} {x.years === 1 ? "year" : "years"}</span></button></li>
      {/each}
      {#if sp.how === "choice"}<li><button type="button" class="opt auto" onclick={() => choose(null, null)}>Choose automatically</button></li>{/if}
    </ul>
  {/if}
</div>

<style>
  .src { margin-top: 8px; font-size: var(--fs-12); color: var(--text-2); }
  .line { margin: 0; display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 8px; }
  .from { color: var(--text-1); font-weight: 600; overflow-wrap: anywhere; }
  .pick { list-style: none; margin: 6px 0 0; padding: 0; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); max-width: 520px; }
  .pick li { border-bottom: 1px solid var(--line); }
  .pick li:last-child { border-bottom: 0; }
  .opt { display: flex; width: 100%; justify-content: space-between; gap: 12px; padding: 8px 12px; border: 0; background: transparent; color: var(--text-0); font-size: var(--fs-13); text-align: left; cursor: pointer; }
  .opt:hover { background: var(--accent-soft); }
  .opt:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: -2px; }
  .nm { overflow-wrap: anywhere; }
  .meta { color: var(--text-2); font-size: var(--fs-12); white-space: nowrap; font-variant-numeric: tabular-nums; }
  .auto { color: var(--accent); }
</style>
