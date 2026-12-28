<script lang="ts">
  // The graph settings HUD (glass, top-right): world swatches with live previews, layout mode, node
  // size, labels, motion, freeze. The world skins the whole app (app-wide, like Settings →
  // Appearance); the rest is per memory.
  import { tick } from "svelte";
  import Icon from "./Icon.svelte";
  import { graphPrefs, type LayoutMode, type LabelMode, type SizeMode } from "../lib/stores/graphprefs.svelte";
  import { WORLDS, WORLD_ORDER, rgb, type WorldId } from "../lib/worlds";
  import { paintPreview } from "../lib/graph/ambient";
  import { ui } from "../lib/stores/ui.svelte";

  let { shifted = false }: { shifted?: boolean } = $props();

  const P = $derived(graphPrefs.prefs);
  const W = $derived(graphPrefs.world);
  let previews: Record<string, HTMLCanvasElement | undefined> = $state({});

  const LAYOUTS: { id: LayoutMode; label: string; icon: string; hint: string }[] = [
    { id: "force", label: "Force", icon: "graph", hint: "Connected things pull together" },
    { id: "clusters", label: "Clusters", icon: "layers", hint: "Communities packed side by side" },
    { id: "radial", label: "Radial", icon: "target", hint: "One wedge per type, hubs inward" },
    { id: "timeline", label: "Timeline", icon: "history", hint: "Left to right by when it was learned" },
  ];

  /** the CanonGraph skin's own type hues (the Default preview), read inside its preview scope */
  const appHues = (el: Element) => [0, 4, 2, 6, 3, 8].map((i) => getComputedStyle(el).getPropertyValue(`--type-${i}`).trim());

  $effect(() => {
    if (!graphPrefs.hudOpen) return;
    void tick().then(() => {
      for (const id of WORLD_ORDER) {
        const c = previews[id];
        if (c) paintPreview(c, WORLDS[id], appHues(c));
      }
    });
  });

  function onKey(e: KeyboardEvent) {
    if (e.key === "Escape" && graphPrefs.hudOpen) {
      graphPrefs.hudOpen = false;
      e.stopPropagation();
    }
  }
</script>

<svelte:window onkeydown={onKey} />

<div class="hud-wrap" class:shifted>
  <button
    type="button"
    class="trigger glass"
    class:on={graphPrefs.hudOpen}
    aria-expanded={graphPrefs.hudOpen}
    aria-controls="graph-hud"
    onclick={() => (graphPrefs.hudOpen = !graphPrefs.hudOpen)}
    title="World, layout and display"
  >
    <span class="dot" style:background={W.id === "default" ? "var(--accent)" : rgb(W.accent)}></span>
    <span class="tw">{W.label}</span>
    <span class="sep"></span>
    <span class="tl">{LAYOUTS.find((l) => l.id === P.layout)?.label}</span>
    <Icon name="sliders" size={13} />
  </button>

  {#if graphPrefs.hudOpen}
    <section id="graph-hud" data-tour="graph-hud" class="hud" aria-label="Graph settings" data-world={W.id}>
      <header>
        <span class="eyebrow">{W.eyebrow}</span>
        <button type="button" class="x" aria-label="Close" onclick={() => (graphPrefs.hudOpen = false)}><Icon name="x" size={13} /></button>
      </header>

      <div class="lbl">World</div>
      <div class="worlds" role="radiogroup" aria-label="World">
        {#each WORLD_ORDER as id (id)}
          {@const w = WORLDS[id]}
          <button type="button" role="radio" aria-checked={P.world === id} class="world" class:on={P.world === id} onclick={() => graphPrefs.set("world", id as WorldId)} title={w.blurb}>
            <canvas bind:this={previews[id]} class="pv" data-skin-preview={id} aria-hidden="true"></canvas>
            <span class="wn">{w.label}</span>
          </button>
        {/each}
      </div>
      <p class="blurb">{W.blurb} <span class="faint">Skins the whole app.</span></p>

      <div class="lbl">Layout</div>
      <div class="layouts" role="radiogroup" aria-label="Layout">
        {#each LAYOUTS as l (l.id)}
          <button type="button" role="radio" aria-checked={P.layout === l.id} class="lay" class:on={P.layout === l.id} onclick={() => graphPrefs.set("layout", l.id)} title={l.hint}>
            <Icon name={l.icon} size={14} />
            <span>{l.label}</span>
          </button>
        {/each}
      </div>

      <div class="row2">
        <div>
          <div class="lbl">Dot size</div>
          <div class="seg" role="radiogroup" aria-label="Dot size">
            {#each [["degree", "By links"], ["uniform", "Uniform"]] as [v, t] (v)}
              <button type="button" role="radio" aria-checked={P.size === v} class:on={P.size === v} onclick={() => graphPrefs.set("size", v as SizeMode)}>{t}</button>
            {/each}
          </div>
        </div>
        <div>
          <div class="lbl">Labels</div>
          <div class="seg" role="radiogroup" aria-label="Labels">
            {#each [["auto", "Auto"], ["all", "All"], ["off", "Off"]] as [v, t] (v)}
              <button type="button" role="radio" aria-checked={P.labels === v} class:on={P.labels === v} onclick={() => graphPrefs.set("labels", v as LabelMode)}>{t}</button>
            {/each}
          </div>
        </div>
      </div>

      <div class="toggles">
        <label class="tg">
          <input type="checkbox" checked={P.motion} disabled={ui.motionReduced} onchange={(e) => graphPrefs.set("motion", (e.target as HTMLInputElement).checked)} />
          <span class="sw"></span>
          <span>Motion{#if ui.motionReduced}<span class="faint"> — off (reduced motion)</span>{/if}</span>
        </label>
        <label class="tg">
          <input type="checkbox" checked={P.freeze} onchange={(e) => graphPrefs.set("freeze", (e.target as HTMLInputElement).checked)} />
          <span class="sw"></span>
          <span>Freeze layout</span>
        </label>
      </div>
    </section>
  {/if}
</div>

<style>
  .hud-wrap {
    position: absolute;
    top: 12px;
    right: 12px;
    z-index: 15;
    display: flex;
    flex-direction: column;
    align-items: flex-end;
    gap: 8px;
    transition: right var(--dur-3) var(--ease);
  }
  .hud-wrap.shifted {
    right: 392px;
  }
  .trigger {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    height: 32px;
    padding: 0 12px;
    border-radius: var(--r-chip);
    border: 1px solid var(--line-strong);
    color: var(--text-1);
    font-size: var(--fs-12);
    cursor: pointer;
    transition: border-color var(--dur-1) var(--ease), color var(--dur-1) var(--ease), transform var(--dur-1) var(--ease);
  }
  .trigger:hover,
  .trigger.on {
    color: var(--text-0);
    border-color: var(--line-hover);
  }
  .trigger:active {
    transform: scale(0.97);
  }
  .dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    box-shadow: 0 0 10px currentColor;
  }
  .tw {
    font-weight: 600;
  }
  .sep {
    width: 1px;
    height: 12px;
    background: var(--line-strong);
  }
  .hud {
    width: 340px;
    padding: 14px;
    border-radius: calc(16px * var(--radius-scale));
    background: var(--bg-glass-strong);
    backdrop-filter: blur(22px) saturate(150%);
    border: 1px solid var(--line-strong);
    box-shadow: var(--shadow-3);
    transform-origin: top right;
    animation: hud-in 260ms cubic-bezier(0.2, 0.9, 0.25, 1.15);
  }
  @keyframes hud-in {
    from {
      opacity: 0;
      transform: translateY(-6px) scale(0.96);
    }
    to {
      opacity: 1;
      transform: none;
    }
  }
  header {
    display: flex;
    align-items: center;
    margin-bottom: 6px;
  }
  .eyebrow {
    font-family: var(--font-mono);
    font-size: 10.5px;
    letter-spacing: 0.1em;
    text-transform: uppercase;
    color: var(--accent);
  }
  .hud[data-world="westeros"] .eyebrow {
    font-family: var(--font-display);
    letter-spacing: 0.06em;
    text-transform: none;
    font-style: italic;
    font-size: 12px;
  }
  .x {
    margin-left: auto;
    width: 24px;
    height: 24px;
    display: grid;
    place-items: center;
    border-radius: calc(6px * var(--radius-scale));
    border: 0;
    background: none;
    color: var(--text-2);
    cursor: pointer;
  }
  .x:hover {
    background: var(--bg-3);
    color: var(--text-0);
  }
  .lbl {
    font-family: var(--font-mono);
    font-size: 10px;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: var(--text-2);
    margin: 12px 0 6px;
  }
  .worlds {
    display: grid;
    grid-template-columns: repeat(5, 1fr);
    gap: 6px;
  }
  .world {
    display: grid;
    gap: 4px;
    padding: 0;
    border: 0;
    background: none;
    cursor: pointer;
    color: var(--text-2);
  }
  .pv {
    width: 100%;
    height: 46px;
    border-radius: calc(9px * var(--radius-scale));
    border: 1px solid var(--line-strong);
    display: block;
    transition: transform var(--dur-2) var(--ease), box-shadow var(--dur-2) var(--ease), border-color var(--dur-2) var(--ease);
  }
  .world:hover .pv {
    transform: translateY(-2px);
  }
  .world.on .pv {
    border-color: var(--accent);
    box-shadow: 0 0 0 2px var(--accent-ring), var(--shadow-2);
  }
  .world:focus-visible .pv {
    box-shadow: var(--glow-focus);
  }
  .wn {
    font-size: 10.5px;
    text-align: center;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .world.on .wn {
    color: var(--text-0);
    font-weight: 600;
  }
  .blurb {
    margin: 8px 0 0;
    font-size: var(--fs-12);
    color: var(--text-1);
    line-height: 1.45;
  }
  .layouts {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 6px;
  }
  .lay {
    display: grid;
    justify-items: center;
    gap: 4px;
    padding: 9px 4px 7px;
    border-radius: calc(10px * var(--radius-scale));
    border: 1px solid var(--line);
    background: var(--bg-2);
    color: var(--text-1);
    font-size: var(--fs-11);
    cursor: pointer;
    transition: border-color var(--dur-1) var(--ease), background var(--dur-1) var(--ease), transform var(--dur-1) var(--ease);
  }
  .lay:hover {
    border-color: var(--line-hover);
  }
  .lay:active {
    transform: scale(0.96);
  }
  .lay.on {
    background: var(--accent-soft);
    border-color: var(--accent-ring);
    color: var(--accent);
  }
  .row2 {
    display: grid;
    grid-template-columns: auto 1fr;
    gap: 12px;
  }
  .seg {
    display: flex;
    gap: 2px;
    padding: 2px;
    border-radius: calc(8px * var(--radius-scale));
    background: var(--bg-2);
    border: 1px solid var(--line);
  }
  .seg button {
    flex: 1;
    height: 24px;
    padding: 0 8px;
    border: 0;
    border-radius: calc(6px * var(--radius-scale));
    background: none;
    color: var(--text-1);
    font-size: var(--fs-11);
    cursor: pointer;
    white-space: nowrap;
  }
  .seg button.on {
    background: var(--bg-4);
    color: var(--text-0);
  }
  .toggles {
    display: grid;
    gap: 8px;
    margin-top: 14px;
    padding-top: 12px;
    border-top: 1px solid var(--line);
  }
  .tg {
    display: flex;
    align-items: center;
    gap: 10px;
    font-size: var(--fs-12);
    color: var(--text-1);
    cursor: pointer;
  }
  .tg input {
    position: absolute;
    opacity: 0;
    pointer-events: none;
  }
  .tg .sw {
    width: 28px;
    height: 16px;
    border-radius: var(--r-chip);
    background: var(--bg-4);
    position: relative;
    flex: none;
    transition: background var(--dur-2) var(--ease);
  }
  .tg .sw::after {
    content: "";
    position: absolute;
    top: 2px;
    left: 2px;
    width: 12px;
    height: 12px;
    border-radius: 50%;
    background: var(--text-2);
    transition: transform var(--dur-2) cubic-bezier(0.3, 1.4, 0.5, 1), background var(--dur-2) var(--ease);
  }
  .tg input:checked + .sw {
    background: var(--accent-soft);
  }
  .tg input:checked + .sw::after {
    transform: translateX(12px);
    background: var(--accent);
  }
  .tg input:focus-visible + .sw {
    box-shadow: var(--glow-focus);
  }
  .tg input:disabled + .sw {
    opacity: 0.5;
  }
</style>
