<script lang="ts">
  // The source of a row (document + where in it), as answers show it; clicking opens the document in
  // the Library, the same way a citation does elsewhere. Shown as text only.
  import { sourceLabel, type Cite } from "../../lib/panels";
  import { ui } from "../../lib/stores/ui.svelte";
  import { library } from "../../lib/stores/library.svelte";

  let { cite }: { cite: Cite | null } = $props();
  const label = $derived(sourceLabel(cite));

  function open() {
    if (!cite) return;
    ui.go("library", cite.doc_id);
    void library.openDetail(cite.doc_id);
  }
</script>

{#if cite && label}
  <button type="button" class="src" title="Open this document" aria-label="Open source: {label}" onclick={open} data-testid="panel-source">{label}</button>
{:else}
  <span class="none faint" data-testid="panel-nosource">no source</span>
{/if}

<style>
  .src { max-width: 100%; border: 0; background: var(--evidence-softer); color: var(--evidence-text); border-radius: calc(6px * var(--radius-scale)); padding: 2px 7px; font-size: var(--fs-12); cursor: pointer; text-align: left; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .src:hover { background: var(--evidence-soft); }
  .src:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 1px; }
  .none { font-size: var(--fs-12); }
</style>
