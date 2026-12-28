<script lang="ts">
  // Graph 2.0 K1 — Settings → Projects → Source authority: which kind of document wins when two
  // disagree about the same figure for the same period and basis. The higher one stands and the
  // disagreement is "resolved by authority" (shown under Conflicts → "explained differences", one click to
  // send it to you) — unless the figures are materially apart, which always comes to you.
  import { untrack } from "svelte";
  import { sourceAuthority } from "../lib/api";
  import { add, basisLine, dirty, gapLine, labelOf, move, remove, unranked } from "../lib/authority";
  import { bus, EVENTS } from "../lib/bus";
  import { errorMessage } from "../lib/errors";
  import { memory } from "../lib/stores/memory.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import type { SourceAuthoritySetting } from "../lib/types";

  let setting = $state<SourceAuthoritySetting | null>(null);
  let order = $state<string[]>([]);
  let gapPct = $state(5);
  let error = $state<string | null>(null);
  let busy = $state(false);
  let adding = $state("");

  function take(s: SourceAuthoritySetting) {
    setting = s;
    order = s.order.slice();
    gapPct = Math.round((s.material_gap ?? 0.05) * 1000) / 10;
  }

  async function load() {
    try {
      take(await sourceAuthority.get());
      error = null;
    } catch (e) {
      error = errorMessage(e);
    }
  }

  $effect(() => {
    void memory.active;           // reload when the project changes
    untrack(() => void load());
  });

  async function save(reset = false) {
    busy = true;
    try {
      take(reset ? await sourceAuthority.reset() : await sourceAuthority.set(order, gapPct / 100));
      error = null;
      ui.toast("ok", reset ? "Source authority back to the default" : "Source authority saved", "Every disagreement was classified again.");
      await Promise.all(bus.emit(EVENTS.DOCUMENTS_CHANGED, { reason: "source-authority" }));
    } catch (e) {
      error = errorMessage(e);
    } finally {
      busy = false;
    }
  }
</script>

<h2>Source authority</h2>
<p class="hint">When two documents disagree about the same figure for the same period and basis, the one higher in this list stands; the other is kept, marked “resolved by authority”, under Conflicts, in the “explained differences” line. {gapLine(gapPct / 100)}</p>
{#if setting}
  <ol class="ranked" aria-label="Source authority, most authoritative first" data-testid="authority-list">
    {#each order as k, i (k)}
      <li>
        <span class="n mono num">{i + 1}</span>
        <span class="lab">{labelOf(setting, k)}</span>
        <button type="button" class="btn btn--ghost btn--sm" disabled={busy || i === 0} aria-label="Move {labelOf(setting, k)} up" onclick={() => (order = move(order, k, -1))}>↑</button>
        <button type="button" class="btn btn--ghost btn--sm" disabled={busy || i === order.length - 1} aria-label="Move {labelOf(setting, k)} down" onclick={() => (order = move(order, k, 1))}>↓</button>
        <button type="button" class="btn btn--ghost btn--sm" disabled={busy} aria-label="Remove {labelOf(setting, k)}" title="Not ranked: such documents never settle a disagreement by authority" onclick={() => (order = remove(order, k))}>×</button>
      </li>
    {/each}
  </ol>
  <div class="row">
    {#if unranked({ ...setting, order }).length}
      <select class="input sm" aria-label="Add a kind of document" bind:value={adding} disabled={busy}>
        <option value="">Add a kind of document…</option>
        {#each unranked({ ...setting, order }) as c (c.key)}<option value={c.key}>{c.label}</option>{/each}
      </select>
      <button type="button" class="btn btn--sm" disabled={busy || !adding} onclick={() => { order = add(order, adding); adding = ""; }}>Add</button>
    {/if}
    <label class="gap"><span class="label">Material gap</span>
      <input class="input sm num" type="number" min="0" max="100" step="0.5" bind:value={gapPct} disabled={busy} aria-label="Material gap in percent" />%</label>
  </div>
  <div class="row">
    <button type="button" class="btn btn--primary btn--sm" disabled={busy || !dirty(setting, order, gapPct / 100)} onclick={() => void save()}>Save</button>
    {#if setting.basis === "user"}<button type="button" class="btn btn--ghost btn--sm" disabled={busy} onclick={() => void save(true)}>Use the default</button>{/if}
    <span class="hint inline">{basisLine(setting)}</span>
  </div>
{/if}
{#if error}<p class="err">{error}</p>{/if}

<style>
  h2 { font-size: var(--fs-13); font-weight: 600; margin: 30px 0 12px; }
  .hint { font-size: var(--fs-12); color: var(--text-2); margin-top: 6px; max-width: 64ch; }
  .hint.inline { margin: 0; }
  .ranked { list-style: none; padding: 0; margin: 12px 0 0; display: grid; gap: 4px; max-width: 460px; }
  .ranked li { display: flex; align-items: center; gap: 6px; font-size: var(--fs-12); }
  .ranked .n { width: 1.6em; color: var(--text-2); text-align: right; }
  .ranked .lab { flex: 1; }
  .row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-top: 12px; }
  .gap { display: flex; align-items: center; gap: 6px; font-size: var(--fs-12); }
  .gap input { width: 64px; height: 28px; }
  select.sm { height: 28px; font-size: var(--fs-12); }
  .err { margin-top: 10px; color: var(--danger); font-size: var(--fs-12); }
</style>
