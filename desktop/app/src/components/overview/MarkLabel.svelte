<script lang="ts">
  // cg171 — what an item is, in words (never colour alone): from the documents, the app's view, or yours.
  import Icon from "../Icon.svelte";
  import { MARK_HINTS, MARK_WORDS, type Mark } from "../../lib/overview";
  let { mark }: { mark: Mark } = $props();
  const icon = $derived(mark === "documents" ? "quote" : mark === "view" ? "sparkle" : "edit");
</script>

<span class="mark" data-mark={mark} title={MARK_HINTS[mark]}><Icon name={icon} size={11} />{MARK_WORDS[mark]}</span>

<style>
  .mark { display: inline-flex; align-items: center; gap: 4px; font-size: var(--fs-11); font-weight: 500; color: var(--text-2); white-space: nowrap; }
</style>
