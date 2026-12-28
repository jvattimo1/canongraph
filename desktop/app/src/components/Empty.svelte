<script lang="ts">
  import type { Snippet } from "svelte";
  import Icon from "./Icon.svelte";
  interface Props {
    icon?: string;
    title: string;
    children?: Snippet;
    actions?: Snippet;
    compact?: boolean;
  }
  let { icon = "info", title, children, actions, compact = false }: Props = $props();
</script>

<div class="empty" class:compact>
  <div class="glyph">
    <Icon name={icon} size={compact ? 18 : 22} />
    <span class="orbit" aria-hidden="true"><span></span></span>
    <span class="orbit o2" aria-hidden="true"><span></span></span>
  </div>
  <h3>{title}</h3>
  {#if children}<div class="body">{@render children()}</div>{/if}
  {#if actions}<div class="actions">{@render actions()}</div>{/if}
</div>

<style>
  .empty {
    display: flex;
    flex-direction: column;
    align-items: center;
    text-align: center;
    padding: 56px 24px;
    max-width: 520px;
    margin: 0 auto;
    animation: fade-up var(--dur-3) var(--ease);
  }
  .empty.compact {
    padding: 28px 16px;
  }
  .glyph {
    width: 48px;
    height: 48px;
    border-radius: calc(14px * var(--radius-scale));
    display: grid;
    place-items: center;
    color: var(--text-1);
    background: linear-gradient(180deg, var(--bg-3), var(--bg-2));
    border: 1px solid var(--line-strong);
    box-shadow: var(--shadow-2);
    margin-bottom: 26px;
    position: relative;
  }
  /* two quiet satellites: a little life, no noise */
  .orbit {
    position: absolute;
    inset: -9px;
    border-radius: 50%;
    border: 1px dashed color-mix(in srgb, var(--accent) 22%, transparent);
    animation: orbit 14s linear infinite;
  }
  .orbit span {
    position: absolute;
    top: -3px;
    left: 50%;
    width: 5px;
    height: 5px;
    margin-left: -2.5px;
    border-radius: 50%;
    background: var(--accent);
    box-shadow: 0 0 8px var(--accent-glow);
  }
  .orbit.o2 {
    inset: -17px;
    border-color: color-mix(in srgb, var(--accent) 10%, transparent);
    animation-duration: 23s;
    animation-direction: reverse;
  }
  .orbit.o2 span {
    width: 3px;
    height: 3px;
    margin-left: -1.5px;
    top: -2px;
    background: var(--text-2);
    box-shadow: none;
  }
  @keyframes orbit {
    to {
      transform: rotate(360deg);
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .orbit {
      animation: none;
    }
  }
  :global(:root[data-reduced-motion="true"]) .orbit {
    animation: none;
  }
  .compact .glyph {
    width: 38px;
    height: 38px;
    border-radius: calc(11px * var(--radius-scale));
    margin-bottom: 18px;
  }
  .compact .o2 {
    display: none;
  }
  h3 {
    font-size: var(--fs-15);
    font-weight: 600;
    letter-spacing: -0.005em;
  }
  .body {
    margin-top: 6px;
    color: var(--text-1);
    line-height: 1.6;
  }
  .actions {
    display: flex;
    gap: 8px;
    margin-top: 18px;
    flex-wrap: wrap;
    justify-content: center;
  }
</style>
