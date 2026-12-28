<script lang="ts">
  // s2: a safety net. A failure while drawing the children shows a one-line message in their place
  // and nothing else on the page changes. `reload` reads the data again before "Try again" re-draws;
  // a failure straight after a retry is not retried again. `resetKey` clears a stale failure when the
  // project changes.
  import type { Snippet } from "svelte";
  import { RetryGate } from "../lib/boundary";
  import GuardFailed from "./GuardFailed.svelte";

  let { children, label, reload, resetKey = "", float = false }: {
    children: Snippet;
    /** what this part is called, for the line shown if it fails */
    label: string;
    reload?: () => unknown;
    resetKey?: string;
    /** an overlay (tray, dialog, popover): the line floats at the corner instead of taking room */
    float?: boolean;
  } = $props();

  const gate = new RetryGate();
</script>

<svelte:boundary onerror={(e) => console.error(`${label} failed to draw`, e)}>
  {@render children()}
  {#snippet failed(error, reset)}
    <GuardFailed {error} {reset} {label} {reload} {resetKey} {float} {gate} />
  {/snippet}
</svelte:boundary>
