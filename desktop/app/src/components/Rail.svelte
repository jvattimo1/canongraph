<script lang="ts">
  import Icon from "./Icon.svelte";
  import mark from "../assets/canongraph-mark.png";
  import { ui, type Screen } from "../lib/stores/ui.svelte";
  import { PLACES, placeOf } from "../lib/places";
  import { memory } from "../lib/stores/memory.svelte";
  import { autopilotStore as AP } from "../lib/stores/autopilot.svelte";
  import RailHelp from "./tutorial/RailHelp.svelte";
  import { sorting } from "../lib/stores/sorting.svelte";
  import { untrack } from "svelte";
  import { briefingStore } from "../lib/stores/briefing.svelte";
  import { openingScreen, plural } from "../lib/briefing";

  // cg155: the calls waiting to be sorted (whole Mac), counted on the Calls entry
  $effect(() => {
    const ready = memory.engineReachable === true;
    untrack(() => {
      if (ready) sorting.start();
    });
  });

  // cg160: the Briefing's count of new lines (not documents)
  $effect(() => {
    const ready = memory.engineReachable === true && !!memory.active;
    untrack(() => {
      if (ready) briefingStore.start("rail");
    });
  });

  // cg164b: no open-conflicts badge — Conflicts is off the rail (lib/places.ts)

  // cg153: six places (Home is not built yet), each an icon AND a visible label. A place with
  // several screens opens on the tab last used there; its tabs sit at the top of the content.
  // The ⌘ number shown is the place's first screen's shortcut (screen shortcuts are unchanged).
  const KEY: Partial<Record<Screen, string>> = { ask: "1", activity: "2", library: "3", graph: "4", panels: "6", calls: "8", templates: "9", projects: "0" };
  const current = $derived(placeOf(ui.route.screen));
</script>

<nav class="rail" aria-label="Primary">
  <button class="brand" type="button" onclick={() => ui.go(openingScreen(memory.activeRow?.documents))} aria-label="CanonGraph — open this project">
    <img src={mark} alt="" width="26" height="26" />
  </button>

  <div class="items" role="tablist" aria-orientation="vertical">
    {#each PLACES as p (p.id)}
      {@const active = current?.id === p.id}
      {@const screens = p.tabs.map((t) => t.screen)}
      <button
        type="button"
        role="tab"
        aria-selected={active}
        class="item"
        class:active
        data-place={p.id}
        onclick={() => ui.goPlace(p.id)}
        title="{p.label}{p.tabs.length > 1 ? ': ' + p.tabs.map((t) => t.label).join(', ') : ''}{KEY[p.tabs[0].screen] ? ' · ⌘' + KEY[p.tabs[0].screen] : ''}"
      >
        <Icon name={p.icon} size={19} stroke={active ? 1.8 : 1.6} />
        <span class="name">{p.label}</span>
        {#if screens.includes("overview") && briefingStore.count && ui.route.screen !== "overview"}
          <!-- the Overview lists the new lines itself (New since you last looked): the count is for the other screens -->
          <span class="sort-count" data-testid="briefing-count" aria-label="{plural(briefingStore.count, 'new line')}">{briefingStore.count > 99 ? "99+" : briefingStore.count}</span>
        {/if}
        {#if screens.includes("calls") && sorting.count}
          <span class="sort-count" data-testid="calls-to-sort-count" aria-label="{sorting.count} {sorting.count === 1 ? 'call' : 'calls'} to sort">{sorting.count > 99 ? "99+" : sorting.count}</span>
        {/if}
        {#if screens.includes("activity") && AP.unread && ui.route.screen !== "activity"}
          <span class="unread" aria-label="{AP.unread} new in History"></span>
        {/if}
      </button>
    {/each}
  </div>

  <div class="bottom">
    <RailHelp />
    <button
      type="button"
      class="item"
      class:active={ui.route.screen === "settings" || ui.route.screen === "schema"}
      onclick={() => ui.go("settings")}
      title="Settings · ⌘,"
    >
      <Icon name="settings" size={19} />
      <span class="name">Settings</span>
    </button>
  </div>
</nav>

<style>
  .sort-count {
    position: absolute;
    top: 3px;
    right: 8px;
    min-width: 16px;
    height: 16px;
    padding: 0 4px;
    border-radius: 8px;
    display: grid;
    place-items: center;
    font-size: 10px;
    font-weight: 600;
    line-height: 1;
    background: var(--accent);
    color: var(--text-on-accent);
    box-shadow: 0 0 0 2px var(--bg-1);
  }
  .unread {
    position: absolute;
    top: 6px;
    right: 13px;
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--accent);
    box-shadow: 0 0 0 2px var(--bg-1), 0 0 10px var(--accent-glow);
  }
  .rail {
    width: var(--rail-w);
    flex: none;
    display: flex;
    flex-direction: column;
    align-items: center;
    padding: 10px 0 12px;
    background: var(--chrome-bg);
    border-right: 1px solid var(--line);
    position: relative;
    z-index: 30;
  }
  .brand {
    width: 36px;
    height: 36px;
    display: grid;
    place-items: center;
    border-radius: calc(10px * var(--radius-scale));
    margin-bottom: 14px;
    transition: transform var(--dur-2) var(--ease);
  }
  .brand img {
    filter: saturate(1.1) drop-shadow(0 0 10px var(--accent-glow));
  }
  .brand:hover {
    transform: rotate(-8deg) scale(1.04);
  }
  .items {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .bottom {
    margin-top: auto;
  }
  .item {
    position: relative;
    width: 76px;
    min-height: 48px;
    padding: 6px 2px 5px;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 3px;
    border-radius: calc(10px * var(--radius-scale));
    color: var(--text-2);
    transition:
      color var(--dur-1) var(--ease),
      background var(--dur-1) var(--ease);
  }
  .item:hover {
    color: var(--text-0);
    background: var(--bg-2);
  }
  .item.active {
    color: var(--accent);
    background: var(--accent-soft);
  }
  .item.active::before {
    content: "";
    position: absolute;
    left: -5px;
    top: 12px;
    bottom: 12px;
    width: 2px;
    border-radius: calc(2px * var(--radius-scale));
    background: var(--accent);
    box-shadow: 0 0 12px var(--accent);
  }
  /* always visible: the place's name under its icon */
  .name {
    font-size: 10.5px;
    line-height: 1.15;
    font-weight: 550;
    letter-spacing: 0;
    max-width: 100%;
    /* cg158: a label is never cut. The rail is sized for the longest label in the widest skin font;
       if a font ever outgrows it the label stays whole (it may only touch the rail's edge). */
    white-space: nowrap;
  }
</style>
