<script lang="ts">
  // cg328 — in place of "Yours" on a block an AI app added and CanonGraph checked and saved without asking:
  // "Added by <app> · Undo · Why". Undo takes back exactly what it added; Why lists the checks that passed, in words.
  import Icon from "../Icon.svelte";
  import { addedByLine, whyLines, type DirectMark } from "../../lib/direct";
  let { mark, onundo }: { mark: DirectMark; onundo: () => void } = $props();
  let open = $state(false);
</script>

<span class="dm" data-testid="direct-mark">
  <span class="by"><Icon name="sparkle" size={11} /><span data-testid="direct-by">{addedByLine(mark)}</span></span>
  {#if mark.undo}<span class="dot" aria-hidden="true">&middot;</span><button type="button" class="lnk" data-testid="direct-undo" onclick={onundo}>Undo</button>{/if}
  <span class="dot" aria-hidden="true">&middot;</span><button type="button" class="lnk" data-testid="direct-why" aria-expanded={open} onclick={() => (open = !open)}>Why</button>
</span>
{#if open}
  <ul class="why" data-testid="direct-why-list" aria-label="What CanonGraph checked before saving this">
    {#each whyLines(mark) as w, i (i)}<li>{w}</li>{/each}
  </ul>
{/if}

<style>
  .dm { display: inline-flex; align-items: center; gap: 6px; font-size: var(--fs-11); color: var(--text-2); white-space: nowrap; }
  .by { display: inline-flex; align-items: center; gap: 4px; font-weight: 500; }
  .dot { color: var(--text-2); }
  .lnk { border: 0; background: transparent; padding: 0; font: inherit; color: var(--evidence-text); cursor: pointer; text-decoration: underline; }
  .lnk:focus-visible { outline: 2px solid var(--accent-ring); border-radius: 2px; }
  .why { flex-basis: 100%; margin: 0; padding: 0 0 0 18px; list-style: disc; font-size: var(--fs-12); color: var(--text-1); display: grid; gap: 2px; }
</style>
