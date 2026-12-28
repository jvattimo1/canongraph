<script lang="ts">
  import Icon from "./Icon.svelte";
  import { archiveStore as A } from "../lib/stores/archive.svelte";
  import { jobFraction, jobText } from "../lib/archive";
  const job = $derived(A.job);
  const frac = $derived(job ? jobFraction(job) : null);
</script>

{#if job}
  <section class="atray" aria-label="Archive" aria-live="polite" data-testid="archive-tray">
    <div class="line">
      {#if job.state === "running"}<span class="spinner"></span>
      {:else if job.state === "done"}<Icon name="check" size={13} stroke={2.2} />
      {:else}<Icon name="alert" size={13} />{/if}
      <span class="t" data-testid="archive-job-text">{jobText(job)}</span>
      {#if job.state === "running" && job.cancellable !== false}
        <button type="button" class="btn btn--ghost btn--sm" onclick={() => A.cancel()}>Cancel</button>
      {:else if job.state !== "running"}
        <button type="button" class="btn btn--ghost btn--sm btn--icon" aria-label="Close" onclick={() => A.dismiss()}><Icon name="x" size={14} /></button>
      {/if}
    </div>
    {#if frac != null}
      <span class="bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow={Math.round(frac * 100)} aria-label="Progress"><span style:width="{Math.round(frac * 100)}%"></span></span>
    {/if}
  </section>
{/if}

<style>
  .atray { position: fixed; left: 16px; bottom: 16px; z-index: 40; width: min(420px, calc(100vw - 32px)); background: var(--bg-2); border: 1px solid var(--line-strong); border-radius: 10px; padding: 10px 12px; box-shadow: var(--shadow-2, none); }
  .line { display: flex; align-items: center; gap: 8px; }
  .t { flex: 1; min-width: 0; font-size: 13px; }
  .bar { display: block; height: 3px; margin-top: 8px; background: var(--line); border-radius: 2px; overflow: hidden; }
  .bar > span { display: block; height: 100%; background: var(--accent, currentColor); }
</style>
