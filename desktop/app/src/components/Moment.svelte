<script lang="ts">
  // The small success moment — a pill that lands at the top with a glint across it: an import
  // finished, a kind of thing earned trust. One at a time, 3.2 s, never blocking.
  import Icon from "./Icon.svelte";
  import { ui } from "../lib/stores/ui.svelte";
</script>

{#if ui.moment}
  {#key ui.moment.id}
    <div class="moment" role="status" aria-live="polite">
      <span class="ic"><Icon name={ui.moment.icon} size={15} stroke={2} /></span>
      <div class="t">
        <b>{ui.moment.title}</b>
        {#if ui.moment.detail}<span>{ui.moment.detail}</span>{/if}
      </div>
      <span class="glint" aria-hidden="true"></span>
    </div>
  {/key}
{/if}

<style>
  .moment {
    position: fixed;
    top: calc(var(--topbar-h) + 14px);
    left: 50%;
    transform: translateX(-50%);
    z-index: 95;
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 10px 18px 10px 10px;
    border-radius: var(--r-chip);
    background: var(--bg-glass-strong);
    backdrop-filter: blur(18px) saturate(150%);
    border: 1px solid color-mix(in srgb, var(--ok) 40%, var(--line-strong));
    box-shadow: var(--shadow-3), 0 0 0 1px var(--ok-soft), 0 0 32px var(--ok-soft);
    overflow: hidden;
    animation: moment-in var(--dur-5) var(--ease-spring) both;
    pointer-events: none;
  }
  @keyframes moment-in {
    from {
      opacity: 0;
      transform: translate(-50%, -14px) scale(0.92);
    }
    to {
      opacity: 1;
      transform: translate(-50%, 0);
    }
  }
  .ic {
    width: 30px;
    height: 30px;
    border-radius: 50%;
    display: grid;
    place-items: center;
    color: var(--bg-0);
    background: var(--ok);
    box-shadow: 0 0 16px var(--ok-soft);
    animation: ic-pop var(--dur-5) var(--ease-spring) 120ms both;
  }
  @keyframes ic-pop {
    from {
      transform: scale(0.3) rotate(-30deg);
    }
    to {
      transform: none;
    }
  }
  .t {
    display: grid;
    gap: 1px;
  }
  .t b {
    font-size: var(--fs-13);
    color: var(--text-0);
    font-weight: 600;
  }
  .t span {
    font-size: var(--fs-12);
    color: var(--text-1);
  }
  .glint {
    position: absolute;
    inset: 0 auto 0 0;
    width: 36%;
    background: linear-gradient(90deg, transparent, color-mix(in srgb, var(--ok) 22%, transparent), transparent);
    animation: glint 1.1s var(--ease-in-out) 260ms both;
  }
  @media (prefers-reduced-motion: reduce) {
    .moment,
    .ic,
    .glint {
      animation: none;
    }
    .glint {
      display: none;
    }
  }
</style>
