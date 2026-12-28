<script lang="ts">
  // cg151 — the calm state for "CanonGraph is busy and there is nothing to show yet". Not an error:
  // no red, no address, no number of seconds. If an import is running it says how far it is.
  import type { Snippet } from "svelte";
  import Empty from "./Empty.svelte";
  import { importer } from "../lib/stores/importer.svelte";
  import { importLine, WAIT_BODY, WAIT_TITLE } from "../lib/calm";

  interface Props {
    /** the "Try again" button; the app also asks again by itself */
    retry: () => unknown;
    title?: string;
    children?: Snippet;
  }
  let { retry, title = WAIT_TITLE, children }: Props = $props();

  const line = $derived(importer.importing ? importLine(importer.progress.done, importer.progress.total) : null);
</script>

<div class="wait" role="status" aria-live="polite">
  <Empty icon="history" {title}>
    {#if line}<p class="wait-line">{line}</p>{/if}
    {#if children}{@render children()}{:else}{WAIT_BODY}{/if}
    {#snippet actions()}<button type="button" class="btn" onclick={() => retry()}>Try again</button>{/snippet}
  </Empty>
</div>

<style>
  .wait-line {
    margin: 0 0 6px;
    color: var(--text-0);
  }
</style>
