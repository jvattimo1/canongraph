<script lang="ts">
  // Settings → Appearance: the world (app skin) picker. Each card is a LIVE preview: it carries
  // data-skin-preview, so the world's real tokens (surfaces, text, accent, semantic colours, faces,
  // radius) apply inside it — the mock chrome below is the skin itself, not a picture of it — plus
  // the world's graph thumbnail. Choosing one re-skins the whole app at once and is remembered
  // app-wide (and applied before first paint next launch).
  import { tick } from "svelte";
  import { graphPrefs } from "../lib/stores/graphprefs.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { conflictsShown } from "../lib/features";
  import { WORLDS, WORLD_ORDER, type WorldId } from "../lib/worlds";
  import { paintPreview } from "../lib/graph/ambient";

  const current = $derived(graphPrefs.prefs.world);
  let previews: Record<string, HTMLCanvasElement | undefined> = $state({});

  /** the CanonGraph skin's own type hues, read inside its preview scope (not the current world's) */
  function defaultHues(el: Element): string[] {
    const cs = getComputedStyle(el);
    return [0, 4, 2, 6, 3, 8].map((i) => cs.getPropertyValue(`--type-${i}`).trim());
  }

  $effect(() => {
    void previews;
    void tick().then(() => {
      for (const id of WORLD_ORDER) {
        const c = previews[id];
        if (c) paintPreview(c, WORLDS[id], defaultHues(c));
      }
    });
  });

  function pick(id: WorldId) {
    graphPrefs.set("world", id);
  }
</script>

<div class="wp" role="radiogroup" aria-label="World">
  {#each WORLD_ORDER as id (id)}
    {@const w = WORLDS[id]}
    <button type="button" role="radio" aria-checked={current === id} class="card" class:on={current === id} data-skin-preview={id} data-world-card={id} onclick={() => pick(id)}>
      <canvas bind:this={previews[id]} class="pv" aria-hidden="true"></canvas>
      <span class="mock" aria-hidden="true">
        <span class="mh">{w.title}</span>
        <span class="mrow">
          <span class="mbtn">Ask</span>
          <span class="mchip ok">trusted</span>
          <span class="mchip warn">review</span>
          {#if conflictsShown()}<span class="mchip danger">conflict</span>{/if}
        </span>
        <span class="mline"><span class="mev">“quoted evidence”</span> <span class="mfaint">· 2 sources</span></span>
      </span>
      <span class="meta">
        <span class="name">{w.label}{#if id === "default"}<span class="tag">Light &amp; dark</span>{:else}<span class="tag">Dark</span>{/if}</span>
        <span class="blurb">{w.blurb}</span>
      </span>
    </button>
  {/each}
</div>
{#if current !== "default"}
  <p class="note">Worlds are dark-only places: the Light / Dark setting applies to the CanonGraph world.{#if ui.motionReduced} Their ambient motion is off while reduced motion is on.{/if}</p>
{/if}

<style>
  .wp {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
    gap: 12px;
    margin-top: 4px;
  }
  .card {
    display: grid;
    gap: 0;
    text-align: left;
    padding: 0;
    overflow: hidden;
    border-radius: var(--r-panel);
    border: 1px solid var(--line-strong);
    background: var(--ground);
    box-shadow: var(--shadow-1);
    cursor: pointer;
    transition:
      transform var(--dur-2) var(--ease),
      box-shadow var(--dur-2) var(--ease),
      border-color var(--dur-2) var(--ease);
  }
  .card:hover {
    transform: translateY(-2px);
    border-color: var(--line-hover);
  }
  .card.on {
    border-color: var(--accent);
    box-shadow: 0 0 0 2px var(--accent-ring), var(--shadow-2);
  }
  .card:focus-visible {
    box-shadow: var(--glow-focus);
  }
  .pv {
    display: block;
    width: 100%;
    height: 64px;
  }
  .mock {
    display: grid;
    gap: 7px;
    padding: 10px 12px;
    background: var(--bg-1);
    border-top: 1px solid var(--line);
  }
  .mh {
    font-family: var(--font-display);
    font-size: var(--fs-13);
    font-weight: 600;
    color: var(--text-0);
    text-shadow: var(--text-glow);
  }
  .mrow {
    display: flex;
    gap: 5px;
    align-items: center;
    flex-wrap: wrap;
  }
  .mbtn {
    height: 20px;
    padding: 0 8px;
    display: inline-flex;
    align-items: center;
    border-radius: calc(6px * var(--radius-scale));
    background: var(--accent);
    color: var(--text-on-accent);
    font-size: 10.5px;
    font-weight: 600;
  }
  .mchip {
    height: 18px;
    padding: 0 6px;
    display: inline-flex;
    align-items: center;
    border-radius: var(--r-chip);
    font-size: 10px;
  }
  .mchip.ok {
    color: var(--ok);
    background: var(--ok-soft);
  }
  .mchip.warn {
    color: var(--warn);
    background: var(--warn-soft);
  }
  .mchip.danger {
    color: var(--danger);
    background: var(--danger-soft);
  }
  .mline {
    font-size: 11px;
  }
  .mev {
    color: var(--evidence-text);
    background: var(--evidence-soft);
    border-radius: calc(3px * var(--radius-scale));
    padding: 0 3px;
  }
  .mfaint {
    color: var(--text-2);
  }
  .meta {
    display: grid;
    gap: 3px;
    padding: 10px 12px 12px;
    background: var(--bg-2);
    border-top: 1px solid var(--line);
  }
  .name {
    display: flex;
    align-items: center;
    gap: 8px;
    font-weight: 600;
    color: var(--text-0);
  }
  .tag {
    margin-left: auto;
    font-family: var(--font-mono);
    font-size: 9.5px;
    font-weight: 500;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: var(--text-2);
  }
  .blurb {
    font-size: var(--fs-12);
    color: var(--text-1);
    line-height: 1.4;
  }
  .note {
    margin-top: 10px;
    font-size: var(--fs-12);
    color: var(--text-2);
  }
  @media (prefers-reduced-motion: reduce) {
    .card:hover {
      transform: none;
    }
  }
</style>
