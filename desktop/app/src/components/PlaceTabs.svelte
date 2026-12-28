<script lang="ts">
  // cg153: the tab strip of a rail place that holds several screens (Findings: Links · History). Each tab is the existing screen and route; the place
  // remembers the last one used (ui.placeTabs).
  import { ui } from "../lib/stores/ui.svelte";
  import { placeOf } from "../lib/places";
  import { autopilotStore as AP } from "../lib/stores/autopilot.svelte";

  const place = $derived(placeOf(ui.route.screen));
</script>

{#if place && place.tabs.length > 1}
  <div class="ptabs" role="tablist" aria-label={place.label} data-testid="place-tabs">
    {#each place.tabs as t (t.screen)}
      {@const on = ui.route.screen === t.screen}
      <button type="button" role="tab" class="ptab" class:on aria-selected={on} onclick={() => ui.go(t.screen)}>
        {t.label}
        {#if t.screen === "activity" && AP.unread && !on}<span class="pdot accent" aria-label="{AP.unread} new"></span>{/if}
      </button>
    {/each}
  </div>
{/if}

<style>
  .ptabs {
    flex: none;
    display: flex;
    align-items: flex-end;
    gap: 2px;
    height: 36px;
    padding: 0 14px;
    border-bottom: 1px solid var(--line);
    background: var(--chrome-bg);
  }
  .ptab {
    position: relative;
    display: inline-flex;
    align-items: center;
    gap: 6px;
    height: 32px;
    padding: 0 12px;
    font-size: var(--fs-13);
    font-weight: 500;
    color: var(--text-2);
    border-bottom: 2px solid transparent;
    margin-bottom: -1px;
    transition: color var(--dur-1) var(--ease), border-color var(--dur-1) var(--ease);
  }
  .ptab:hover {
    color: var(--text-0);
  }
  .ptab.on {
    color: var(--text-0);
    border-bottom-color: var(--accent);
  }
  .pdot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--text-2);
  }
  .pdot.accent {
    background: var(--accent);
  }
</style>
