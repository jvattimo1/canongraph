<script lang="ts">
  import { errorMessage } from "../lib/errors";
  import { retryDraw, type RetryGate } from "../lib/boundary";

  let { error, reset, label, reload, resetKey, float, gate }: {
    error: unknown;
    reset: () => void;
    label: string;
    reload?: () => unknown;
    resetKey: string;
    float: boolean;
    gate: RetryGate;
  } = $props();

  // seen once, at the moment of failing; a later change (another project) clears the failure
  // svelte-ignore state_referenced_locally
  const born = resetKey;
  $effect(() => {
    if (resetKey !== born) reset();
  });

  // svelte-ignore state_referenced_locally
  const still = gate.recurred();
  let working = $state(false);
  // a failed retry can be tried again once the window has passed (never sooner: no loop)
  let cooling = $state(still);
  $effect(() => {
    if (!still) return;
    const timer = setTimeout(() => (cooling = false), gate.remaining() + 50);
    return () => clearTimeout(timer);
  });
  let dismissed = $state(false);

  async function again() {
    working = true;
    await retryDraw(gate, reload, reset);
  }
</script>

{#if !dismissed}
  <p class="guard" class:float role="alert" data-testid="guard-failed">
    {#if still}
      <b>{label} still cannot be drawn.</b> <span>{errorMessage(error)}</span>
    {:else}
      <b>{label} could not be drawn.</b> <span>{errorMessage(error)}</span>
    {/if}
    {#if !still || !cooling}
      <button type="button" class="lnk" disabled={working} onclick={again}>Try again</button>
    {/if}
    {#if float}
      <button type="button" class="lnk close" aria-label="Close this message" data-testid="guard-close" onclick={() => (dismissed = true)}>Close</button>
    {/if}
  </p>
{/if}

<style>
  .guard { margin: 0; padding: 6px 10px; font-size: var(--fs-12, 12px); color: var(--text-1); }
  .guard span { color: var(--text-2); }
  .guard.float { position: fixed; right: 12px; bottom: 12px; z-index: 50; max-width: 360px; background: var(--bg-2); border: 1px solid var(--line-strong); border-radius: var(--r-small, 6px); }
  .close { margin-left: 8px; color: var(--text-2); }
  .lnk { background: none; border: 0; padding: 0; color: var(--accent); cursor: pointer; text-decoration: underline; font: inherit; }
</style>
