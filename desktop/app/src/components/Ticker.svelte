<script lang="ts">
  // A number that counts to its new value (ease-out, ~600 ms) instead of jumping. Tabular figures,
  // so the width does not wobble. Reduced motion: it just changes.
  import { ui } from "../lib/stores/ui.svelte";

  let { value, format = (n: number) => Math.round(n).toLocaleString() }: { value: number; format?: (n: number) => string } = $props();

  let shown = $state(0);
  let first = true;
  let raf = 0;

  $effect(() => {
    const target = Number(value) || 0;
    cancelAnimationFrame(raf);
    if (first || ui.motionReduced) {
      first = false;
      shown = target;
      return;
    }
    const from = shown;
    const t0 = performance.now();
    const D = Math.min(900, 300 + Math.abs(target - from) * 8);
    const step = () => {
      const k = Math.min(1, (performance.now() - t0) / D);
      const e = 1 - Math.pow(1 - k, 3);
      shown = from + (target - from) * e;
      if (k < 1) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  });
</script>

<span class="ticker num" aria-live="off">{format(shown)}</span>

<style>
  .ticker {
    font-variant-numeric: tabular-nums;
  }
</style>
