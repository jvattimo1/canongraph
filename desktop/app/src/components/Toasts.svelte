<script lang="ts">
  import Icon from "./Icon.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  const ICON = { ok: "check", info: "info", warn: "alert", danger: "alert" } as const;
</script>

<div class="toasts" aria-live="polite">
  {#each ui.toasts as t (t.id)}
    <div class="toast {t.tone}" role="status">
      <span class="ic"><Icon name={ICON[t.tone]} size={14} stroke={2} /></span>
      <div class="body">
        <div class="t">{t.title}</div>
        {#if t.detail}<div class="d">{t.detail}</div>{/if}
      </div>
      <button type="button" class="btn btn--ghost btn--sm btn--icon" onclick={() => ui.dismiss(t.id)} aria-label="Dismiss"><Icon name="x" size={12} /></button>
    </div>
  {/each}
</div>

<style>
  .toasts {
    position: fixed;
    left: 50%;
    bottom: 22px;
    transform: translateX(-50%);
    display: flex;
    flex-direction: column;
    gap: 8px;
    z-index: 80;
    pointer-events: none;
  }
  .toast {
    pointer-events: auto;
    display: flex;
    align-items: flex-start;
    gap: 10px;
    min-width: 300px;
    max-width: 460px;
    padding: 10px 8px 10px 12px;
    background: var(--bg-3);
    border: 1px solid var(--line-strong);
    border-radius: calc(10px * var(--radius-scale));
    box-shadow: var(--shadow-3);
    animation: fade-up var(--dur-2) var(--ease);
  }
  .ic {
    width: 20px;
    height: 20px;
    border-radius: 50%;
    display: grid;
    place-items: center;
    flex: none;
  }
  .ok .ic {
    color: var(--ok);
    background: var(--ok-soft);
  }
  .info .ic {
    color: var(--info);
    background: var(--info-soft);
  }
  .warn .ic {
    color: var(--warn);
    background: var(--warn-soft);
  }
  .danger .ic {
    color: var(--danger);
    background: var(--danger-soft);
  }
  .body {
    flex: 1;
    min-width: 0;
  }
  .t {
    font-weight: 550;
  }
  .d {
    font-size: var(--fs-12);
    color: var(--text-1);
  }
</style>
