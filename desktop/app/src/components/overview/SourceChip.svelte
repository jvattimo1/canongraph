<script lang="ts">
  // cg171 — the source of a row (document and place); a click opens the document, as a citation does elsewhere.
  import { sourceLabel, type Source } from "../../lib/overview";
  import { ui } from "../../lib/stores/ui.svelte";
  import { library } from "../../lib/stores/library.svelte";
  let { source, label }: { source: Source; label?: string } = $props();
  function open() {
    ui.go("library", source.doc_id);
    void library.openDetail(source.doc_id, source.char_start ?? undefined, source.char_end ?? undefined);
  }
</script>

<button type="button" class="src" title="{sourceLabel(source)} — “{source.quote}”" aria-label="Open source: {sourceLabel(source)}" onclick={open} data-testid="source-chip">{label ?? sourceLabel(source)}</button>

<style>
  .src { max-width: 100%; border: 0; background: var(--evidence-softer); color: var(--evidence-text); border-radius: var(--r-small); padding: 2px 7px; font-size: var(--fs-12); cursor: pointer; text-align: left; white-space: normal; overflow-wrap: anywhere; line-height: 1.3; display: inline-block; vertical-align: middle; }
  .src:hover { background: var(--evidence-soft); }
  .src:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 1px; }
</style>
