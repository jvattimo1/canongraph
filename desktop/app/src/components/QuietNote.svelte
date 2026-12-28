<script lang="ts">
  // cg151 — one small line over data that is the last known while a refresh is under way.
  // cg331: it can also carry small controls after the words (a text button), and a test id.
  import type { Snippet } from "svelte";
  let { text, testid, children }: { text: string | null; testid?: string; children?: Snippet } = $props();
</script>

{#if text}<p class="quiet-note" role="status" aria-live="polite" data-testid={testid}>{text}{#if children}{" "}{@render children()}{/if}</p>{/if}

<style>
  .quiet-note {
    margin: 0 0 8px;
    color: var(--text-2);
    font-size: var(--fs-12);
  }
</style>
