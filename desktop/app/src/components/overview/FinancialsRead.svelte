<script lang="ts">
  // cg286 — under the Financials table: one closed line that opens to the documents the figures come from (with
  // their role), the documents set aside and why, and how many share tables were left out. Names are text, never markup.
  import { docShort, financialsReadLine, shareTablesLine, type FinancialsRead } from "../../lib/overview";
  import { ui } from "../../lib/stores/ui.svelte";
  import { library } from "../../lib/stores/library.svelte";
  let { read }: { read: FinancialsRead } = $props();
  const line = $derived(financialsReadLine(read));
  const shares = $derived(shareTablesLine(read.share_tables_left_out));
  function open(id: string) {
    ui.go("library", id);
    void library.openDetail(id);
  }
</script>

{#if line}
  <details class="fr" data-testid="financials-read">
    <summary data-testid="financials-read-line">{line}</summary>
    {#if read.fed.length}
      <p class="h">Used</p>
      <ul>
        {#each read.fed as d, ki (d.doc_id + "#" + ki)}
          <li data-testid="fin-fed"><button type="button" class="nm" title={d.name} onclick={() => open(d.doc_id)}>{docShort(d.name)}</button>{#if d.role}<span class="why"> {d.role}</span>{/if}</li>
        {/each}
      </ul>
    {/if}
    {#if read.set_aside.length}
      <p class="h">Set aside</p>
      <ul>
        {#each read.set_aside as d, ki (d.doc_id + "#" + ki)}
          <li data-testid="fin-aside"><button type="button" class="nm" title={d.name} onclick={() => open(d.doc_id)}>{docShort(d.name)}</button><span class="why"> {d.why}</span></li>
        {/each}
      </ul>
    {/if}
    {#if shares}<p class="more" data-testid="fin-shares">{shares}</p>{/if}
  </details>
{/if}

<style>
  .fr { margin-top: 8px; font-size: var(--fs-12); color: var(--text-1); }
  summary { cursor: pointer; color: var(--text-2); }
  summary:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
  .h { margin: 8px 0 2px; color: var(--text-2); font-weight: 500; }
  ul { list-style: none; margin: 0; padding: 0; }
  li { padding: 2px 0; overflow-wrap: anywhere; }
  .why { color: var(--text-2); }
  .more { margin: 6px 0 0; color: var(--text-2); }
  .nm { all: unset; cursor: pointer; color: var(--text-0); }
  .nm:hover { color: var(--accent); }
  .nm:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
</style>
