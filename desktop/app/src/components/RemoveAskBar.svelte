<script lang="ts">
  // The inline "are you sure" bar (same look as the project map's link question): names what goes, Remove-verb
  // button, Cancel focused first, Escape cancels. Focus return is the caller's (RemoveAsk.restoreFocus).
  import { onMount } from "svelte";
  let { question, verb, onconfirm, oncancel, testid = "remove-ask" }: { question: string; verb: string; onconfirm: () => void; oncancel: () => void; testid?: string } = $props();
  let cancelBtn: HTMLButtonElement | undefined = $state();
  onMount(() => cancelBtn?.focus());
  function onKey(e: KeyboardEvent) {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); oncancel(); }
  }
</script>

<div class="ask" role="alertdialog" aria-label={question} aria-describedby="{testid}-q" data-testid={testid} onkeydown={onKey} tabindex="-1">
  <span id="{testid}-q">{question}</span>
  <button type="button" class="btn btn--sm btn--ghost" bind:this={cancelBtn} onclick={oncancel} data-testid="{testid}-no">Cancel</button>
  <button type="button" class="btn btn--sm btn--danger" onclick={onconfirm} data-testid="{testid}-yes">{verb}</button>
</div>

<style>
  .ask { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; padding: 8px 12px; border: 1px solid var(--accent-ring); border-radius: 8px; background: var(--accent-softer); font-size: var(--fs-13); }
  .ask span { flex: 1 1 320px; overflow-wrap: anywhere; }
</style>
