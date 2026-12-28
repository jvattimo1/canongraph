<script lang="ts">
  // W2 — the link inspector: click any link in the graph and see exactly why it is there. The quote
  // (or the spreadsheet cell), the document it is in, who added it and when, how sure the memory is,
  // and any open conflict. Everything from the engine is shown as TEXT, never markup.
  import Icon from "./Icon.svelte";
  import TrustBadge from "./TrustBadge.svelte";
  import { graph } from "../lib/stores/graph.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { basisLine, cellLine, conflictLine, inspectTitle, supportLine, trustLine, whoLine } from "../lib/graph/inspect";

  interface Props {
    /** the dossier panel is open on the right: sit beside it */
    shifted?: boolean;
  }
  let { shifted = false }: Props = $props();

  const I = $derived(graph.inspector);
  const d = $derived(I?.data ?? null);

  function openDoc(docId: string | null) {
    if (docId) ui.go("library");
  }
</script>

{#if I}
  <aside class="inspector glass" class:shifted aria-label="Link source" data-testid="edge-inspector">
    <header>
      <div class="head">
        {#if d}
          <b class="title">{inspectTitle(d)}</b>
          <span class="ends truncate" title="{d.from.name} → {d.to.name}">{d.from.name} → {d.to.name}</span>
        {:else}
          <b class="title">Link source</b>
        {/if}
      </div>
      <button type="button" class="btn btn--ghost btn--sm btn--icon" aria-label="Close" onclick={() => graph.closeEdge()}><Icon name="x" size={14} /></button>
    </header>

    {#if I.status === "loading"}
      <div class="body"><span class="skeleton line"></span><span class="skeleton line short"></span></div>
    {:else if I.status === "error"}
      <div class="body">
        <p class="plain">Could not read the source for this link — {I.error}</p>
        <button type="button" class="btn btn--sm" onclick={() => I && void graph.openEdge(I.ref)}>Try again</button>
      </div>
    {:else if d}
      <div class="body">
        <div class="meta">
          {#if d.trust}<TrustBadge trust={d.trust} />{/if}
          <span class="faint small">{trustLine(d.trust)}</span>
        </div>
        {#if conflictLine(d.conflicts)}
          <div class="meta"><span class="small {d.conflicts.open ? 'warn' : 'faint'}" data-testid="inspector-conflicts">{conflictLine(d.conflicts)}</span></div>
        {/if}
        {#if d.note}<p class="plain note">{d.note}</p>{/if}
        {#if supportLine(d)}<div class="label">{supportLine(d)}</div>{/if}
        {#each d.sources as s, i (i)}
          <section class="src" data-testid="inspector-source">
            {#if s.cell}<div class="cell mono">{cellLine(s.cell)}</div>{/if}
            {#if s.quote}
              <blockquote class="quote compact">
                {#if s.before}<span class="ctx">…{s.before}</span>{/if}<mark>{s.quote}</mark>{#if s.after}<span class="ctx">{s.after}…</span>{/if}
              </blockquote>
            {:else}
              <p class="plain faint">The cited text is not available in the current document.</p>
            {/if}
            <div class="by">
              {#if s.document}<button type="button" class="doc truncate" title="Open in Library" onclick={() => openDoc(s.doc_id)}>{s.document}</button>{/if}
              <span class="faint small who" data-who={s.added_by.kind}>{whoLine(s)}</span>
              {#if s.trust}<TrustBadge trust={s.trust} />{/if}
            </div>
            {#if basisLine(s)}<div class="faint small">{basisLine(s)}</div>{/if}
          </section>
        {/each}
      </div>
    {/if}
  </aside>
{/if}

<style>
  .inspector {
    position: absolute;
    right: 12px;
    bottom: 12px;
    width: 380px;
    max-height: calc(100% - 24px);
    display: flex;
    flex-direction: column;
    z-index: 21;
    background: var(--bg-glass-strong);
    animation: slide-in var(--dur-3) var(--ease);
  }
  .inspector.shifted {
    right: 392px;
  }
  @keyframes slide-in {
    from {
      opacity: 0;
      transform: translateY(6px);
    }
  }
  header {
    display: flex;
    align-items: flex-start;
    gap: 8px;
    padding: 12px 12px 8px 14px;
    border-bottom: 1px solid var(--line);
  }
  .head {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .title {
    font-size: var(--fs-14);
  }
  .ends {
    color: var(--text-2);
    font-size: var(--fs-12);
  }
  .body {
    padding: 10px 14px 14px;
    overflow: auto;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .meta {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }
  .small {
    font-size: var(--fs-12);
  }
  .warn {
    color: var(--warn, var(--text-0));
  }
  .src {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding-top: 8px;
    border-top: 1px solid var(--line);
  }
  .cell {
    font-size: var(--fs-12);
    color: var(--text-1);
  }
  .quote {
    margin: 0;
    padding: 8px 12px;
    font-size: var(--fs-12);
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }
  .ctx {
    color: var(--text-2);
  }
  .by {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }
  .doc {
    max-width: 200px;
    border: 0;
    background: none;
    padding: 0;
    color: var(--accent);
    cursor: pointer;
    font-size: var(--fs-12);
    text-align: left;
  }
  .line {
    display: block;
    height: 10px;
    margin: 5px 0;
  }
  .line.short {
    width: 60%;
  }
</style>
