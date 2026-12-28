<script lang="ts">
  // How a fact got into the graph, drawn the same way everywhere the graph draws it: tentative is
  // dashed and dim, automatic is solid, confirmed carries a check, an agent's write a small prompt.
  import Icon from "./Icon.svelte";
  import { trustExplain, trustWord } from "../lib/autopilot";
  import type { Trust } from "../lib/types";

  let {
    trust,
    sources = undefined,
    compact = false,
    label = undefined,
  }: { trust: Trust | null | undefined; sources?: number; compact?: boolean; label?: string } = $props();

  const icon = $derived(trust === "confirmed" ? "check" : trust === "auto" ? "sparkle" : trust === "agent" ? "terminal" : "dot");
</script>

{#if trust}
  <span class="tb tb--{trust}" class:compact title={trustExplain(trust, sources)} aria-label={trustExplain(trust, sources)}>
    <Icon name={icon} size={compact ? 10 : 11} stroke={2} />
    {#if !compact}<span>{label ?? trustWord(trust)}</span>{/if}
    {#if !compact && typeof sources === "number" && sources > 0}<span class="src mono">· {sources} src</span>{/if}
  </span>
{/if}

<style>
  .tb {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    height: 20px;
    padding: 0 8px 0 6px;
    border-radius: var(--r-chip);
    font-size: var(--fs-11);
    white-space: nowrap;
    border: 1px solid transparent;
    line-height: 1;
  }
  .tb.compact {
    width: 16px;
    height: 16px;
    padding: 0;
    justify-content: center;
  }
  .tb--confirmed {
    color: var(--ok);
    background: var(--ok-soft);
  }
  .tb--auto {
    color: var(--accent);
    background: var(--accent-softer);
    border-color: var(--accent-soft);
  }
  .tb--agent {
    color: var(--info);
    background: var(--info-soft);
  }
  .tb--tentative {
    color: var(--text-1);
    background: transparent;
    border: 1px dashed var(--line-hover);
  }
  .src {
    color: inherit;
    opacity: 0.75;
    font-size: 10px;
  }
</style>
