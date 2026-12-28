<script lang="ts">
  // The skin's ambient layer, behind every panel: the world's still pattern (scanlines, a hex
  // lattice, a vignette, swell lines — from --fx-static), a slow moving band (--fx-sweep, a CSS
  // transform) and, for Matrix and Westeros, a faint canvas animation (lib/skinfx.ts). Default draws
  // nothing. Motion stops for reduced motion, a hidden window, and under the Graph screen (which
  // covers this layer and draws its own atmosphere).
  import { onMount } from "svelte";
  import { graphPrefs } from "../lib/stores/graphprefs.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { SkinFx, type FxKind } from "../lib/skinfx";
  import { parseCss } from "../lib/contrast";
  import type { WorldId } from "../lib/worlds";

  const KIND: Record<WorldId, FxKind> = { default: "none", forerunner: "none", matrix: "rain", westeros: "embers", beach: "none" };
  const SWEEP: Record<WorldId, string> = { default: "", forerunner: "scan", matrix: "roll", westeros: "", beach: "drift" };

  let canvas: HTMLCanvasElement | undefined = $state();
  let fx: SkinFx | null = null;
  let hidden = $state(typeof document !== "undefined" ? document.hidden : false);
  let systemReduced = $state(false);

  const world = $derived(graphPrefs.prefs.world);
  const reduced = $derived(ui.reducedMotion || systemReduced);
  const covered = $derived(ui.route.screen === "graph");
  const still = $derived(reduced || hidden || covered);

  /** the ink as a canvas-safe rgba() (tokens may use the space-separated CSS Color 4 syntax) */
  function ink(): string {
    const raw = getComputedStyle(document.documentElement).getPropertyValue("--fx-ink").trim();
    const c = parseCss(raw);
    return c ? `rgba(${Math.round(c[0])},${Math.round(c[1])},${Math.round(c[2])},${c[3]})` : "";
  }

  $effect(() => {
    const w = world;
    const on = !still;
    if (!fx) return;
    // the tokens follow <html data-world>, which the store sets synchronously before this runs
    fx.set(KIND[w], KIND[w] === "none" ? "" : ink(), on);
  });

  onMount(() => {
    const mq = matchMedia("(prefers-reduced-motion: reduce)");
    systemReduced = mq.matches;
    const onMq = () => (systemReduced = mq.matches);
    mq.addEventListener("change", onMq);
    const onVis = () => (hidden = document.hidden);
    document.addEventListener("visibilitychange", onVis);
    fx = new SkinFx(canvas!);
    const size = () => fx?.resize(window.innerWidth, window.innerHeight);
    size();
    window.addEventListener("resize", size);
    fx.set(KIND[world], KIND[world] === "none" ? "" : ink(), !still);
    (window as unknown as { __cgSkinFx: unknown }).__cgSkinFx = () => fx?.stats() ?? null;
    return () => {
      mq.removeEventListener("change", onMq);
      document.removeEventListener("visibilitychange", onVis);
      window.removeEventListener("resize", size);
      fx?.destroy();
      fx = null;
    };
  });
</script>

<div class="skin-bg" data-world={world} data-sweep={SWEEP[world]} class:still aria-hidden="true">
  <div class="static"></div>
  <div class="sweep"></div>
  <canvas bind:this={canvas} class="fx" hidden={KIND[world] === "none"}></canvas>
</div>

<style>
  /* below every screen (z -1 in the root stacking context), above the body's ground */
  .skin-bg {
    position: fixed;
    inset: 0;
    z-index: -1;
    pointer-events: none;
    overflow: hidden;
    contain: strict;
  }
  .static {
    position: absolute;
    inset: 0;
    background: var(--fx-static);
  }
  .skin-bg[data-world="beach"] .static {
    /* the swell lines only on the lower water */
    mask-image: linear-gradient(180deg, transparent 50%, black 100%);
    -webkit-mask-image: linear-gradient(180deg, transparent 50%, black 100%);
  }
  .sweep {
    position: absolute;
    left: 0;
    right: 0;
    top: 0;
    height: 34%;
    background: var(--fx-sweep);
    will-change: transform;
  }
  .skin-bg:not([data-sweep]) .sweep,
  .skin-bg[data-sweep=""] .sweep {
    display: none;
  }
  /* Forerunner: a scan band sweeps down the construct */
  .skin-bg[data-sweep="scan"] .sweep {
    animation: skin-scan 11s linear infinite;
  }
  /* Matrix: the CRT's slow refresh roll */
  .skin-bg[data-sweep="roll"] .sweep {
    height: 22%;
    animation: skin-scan 7s linear infinite;
  }
  /* Beach: the sun's glitter drifts along the water */
  .skin-bg[data-sweep="drift"] .sweep {
    top: auto;
    bottom: 0;
    height: 55%;
    left: -30%;
    right: -30%;
    animation: skin-drift 38s var(--ease-in-out) infinite alternate;
  }
  .fx {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    opacity: var(--fx-alpha);
  }
  @keyframes skin-scan {
    from {
      transform: translateY(-100%);
    }
    to {
      transform: translateY(400%);
    }
  }
  @keyframes skin-drift {
    from {
      transform: translateX(-18%);
    }
    to {
      transform: translateX(18%);
    }
  }
  /* reduced motion, a hidden window, or covered by the Graph screen: nothing moves */
  .skin-bg.still .sweep {
    animation-play-state: paused;
  }
  :global(:root[data-reduced-motion="true"]) .sweep {
    display: none;
  }
  @media (prefers-reduced-motion: reduce) {
    .sweep {
      display: none !important;
    }
  }
</style>
