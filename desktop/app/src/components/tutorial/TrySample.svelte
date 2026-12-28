<script lang="ts">
  // "Try it with sample data" — for a first run with no documents at hand. Creates a separate
  // memory labelled Sample, imports a small fictional corpus through the normal import path, and
  // starts the tour. Deletable in one click from the top bar.
  import Icon from "../Icon.svelte";
  import { trySample } from "../../lib/tutorial/sample";
  import { tutorial } from "../../lib/tutorial/store.svelte";

  let busy = $state(false);
  let err = $state<string | null>(null);

  async function go() {
    busy = true;
    err = null;
    err = await trySample({ tour: !tutorial.p.toured });
    busy = false;
  }
</script>

<div class="ts" data-tour="try-sample">
  <button type="button" class="btn btn--lg try" disabled={busy} onclick={() => void go()}>
    {#if busy}<span class="spinner"></span>{:else}<Icon name="sparkle" size={14} />{/if}
    {busy ? "Setting up the sample…" : "Try it with sample data"}
  </button>
  <span class="faint">A made-up company’s board minutes, calls and a revenue sheet — in its own project, deletable in one click.</span>
  {#if err}<span class="err" role="alert">{err}</span>{/if}
</div>

<style>
  .ts {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 6px;
    margin-top: 12px;
    text-align: center;
    font-size: var(--fs-12);
    max-width: 420px;
  }
  .try {
    gap: 8px;
  }
  .err {
    color: var(--danger);
  }
</style>
