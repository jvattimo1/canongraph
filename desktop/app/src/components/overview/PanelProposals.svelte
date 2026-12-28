<script lang="ts">
  // cg324 — a panel an AI app proposed waits here, with the Overview's other proposals (the Panels screen is part of the
  // Overview now). Approve, Decline and Preview make the same engine calls as before (`panelsStore`); the saved panel then
  // appears on the Overview's Panels tab.
  import PanelView from "../panels/PanelView.svelte";
  import { panelsStore as P } from "../../lib/stores/panels.svelte";
  import { overviewStore as S } from "../../lib/stores/overview.svelte";
  import { proposalLine } from "../../lib/panels";

  async function approve(p: (typeof P.proposals)[number]) {
    if (await P.approve(p)) await S.load();
  }
</script>

{#if P.proposals.length}
  <section class="props" aria-label="Panels waiting for your approval" data-testid="panel-proposals">
    {#each P.proposals as p (p.id)}
      {@const pv = P.previews[p.id]}
      {@const busy = P.answering.includes(p.id)}
      <article class="prop">
        <p class="p-line" data-testid="panel-proposal-line">{proposalLine(p)}</p>
        {#if p.description && !p.withheld}<p class="p-desc faint">{p.description}</p>{/if}
        {#if p.replaces_existing && !p.withheld}<p class="p-desc faint">It replaces the panel already named &ldquo;{p.name}&rdquo;.</p>{/if}
        <p class="p-by faint">Nothing changes until you approve it.</p>
        <div class="p-btns">
          <button type="button" class="btn btn--sm" disabled={busy || p.withheld || pv?.status === "loading"} onclick={() => (pv ? P.closePreview(p.id) : void P.preview(p.id))} aria-expanded={!!pv}>{pv ? "Hide preview" : "Preview"}</button>
          <button type="button" class="btn btn--sm btn--primary" disabled={busy || p.withheld} onclick={() => void approve(p)} aria-label="Approve the panel {p.title}" data-testid="panel-approve">Approve</button>
          <button type="button" class="btn btn--sm btn--ghost" disabled={busy} onclick={() => void P.decline(p)} aria-label="Decline the panel {p.title}" data-testid="panel-decline">Decline</button>
        </div>
        {#if pv}
          <div class="p-prev" aria-live="polite">
            {#if pv.status === "loading"}<span class="skeleton" style="height:60px"></span>
            {:else if pv.status === "error"}<p class="err small">{pv.error}</p>
            {:else if pv.run}<PanelView run={pv.run} />{/if}
          </div>
        {/if}
      </article>
    {/each}
    {#if P.actionError}<p class="err small" role="alert">{P.actionError}</p>{/if}
  </section>
{/if}

<style>
  .props { display: grid; gap: 10px; }
  .prop { display: grid; gap: 6px; padding: 14px 16px; border: 1px solid var(--accent-ring); border-radius: var(--r-panel); background: var(--accent-softer); }
  .p-line { margin: 0; font-size: var(--fs-13); color: var(--text-0); line-height: 1.5; overflow-wrap: anywhere; }
  .p-desc, .p-by { margin: 0; font-size: var(--fs-12); }
  .p-btns { display: flex; gap: 6px; flex-wrap: wrap; }
  .p-prev { display: grid; gap: 6px; }
  .small { font-size: var(--fs-12); margin: 0; }
  .err { color: var(--danger); }
</style>
