<script lang="ts">
  // The one-time notice on first launch: what the anonymous "app opened" count sends, that no
  // documents or names go with it, and the switch (the same state as Settings → Privacy). Not a
  // modal: a card in the corner of the main window; the app stays usable. Nothing is counted until
  // "Got it" (the shell enforces that). The wording is usageCount.ts's, not a second copy.
  import { onMount } from "svelte";
  import { LEAD, NOTICE_DONE, NOTICE_NO_DATA, NOTICE_OFF, NOTICE_TITLE, SENT_SENTENCE, SWITCH_LABEL } from "../lib/usageCount";
  import { usageNotice as n } from "../lib/stores/usageNotice.svelte";

  onMount(() => void n.load());

  async function flip(el: HTMLInputElement) {
    await n.setEnabled(el.checked);
    el.checked = n.enabled; // a refused change puts the box back where the saved state is
  }
</script>

{#if n.visible}
  <section class="un-card" role="status" aria-live="polite" aria-labelledby="un-title" data-testid="usage-notice">
    <h2 id="un-title">{NOTICE_TITLE}</h2>
    <p>{SENT_SENTENCE} {NOTICE_NO_DATA}</p>
    <p class="un-faint">{LEAD} {NOTICE_OFF}</p>
    <label class="un-switch">
      <input type="checkbox" checked={n.enabled} disabled={n.busy} data-testid="usage-notice-switch" onchange={(e) => void flip(e.target as HTMLInputElement)} />
      <span>{SWITCH_LABEL}</span>
    </label>
    {#if n.failure}<p class="un-err" role="alert">{n.failure}</p>{/if}
    <div class="un-row">
      <button type="button" class="btn btn--primary btn--sm" disabled={n.busy} data-testid="usage-notice-done" onclick={() => void n.dismiss()}>{NOTICE_DONE}</button>
    </div>
  </section>
{/if}

<style>
  .un-card {
    position: fixed;
    left: 50%;
    transform: translateX(-50%);
    bottom: 18px;
    z-index: 59;
    display: grid;
    gap: 8px;
    width: min(420px, calc(100vw - 36px));
    padding: 14px 16px;
    border-radius: calc(12px * var(--radius-scale));
    background: var(--bg-glass-strong);
    border: 1px solid var(--accent-ring);
    box-shadow: 0 10px 30px var(--accent-glow);
    color: var(--text-0);
    font-size: var(--fs-13);
  }
  h2 {
    margin: 0;
    font-size: var(--fs-13);
  }
  p {
    margin: 0;
  }
  .un-faint {
    color: var(--text-2);
    font-size: var(--fs-12);
  }
  .un-switch {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .un-err {
    color: var(--danger);
    font-size: var(--fs-12);
  }
  .un-row {
    display: flex;
    justify-content: flex-end;
  }
</style>
