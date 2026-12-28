<script lang="ts">
  // Settings → Project → Fiscal year (cg27): when this memory's fiscal year starts. A person's choice
  // wins over what the documents state; "Use automatic" goes back to the documents (else the
  // calendar year). Changing it re-dates every document dated by an FY label (FY26, Q3 FY26).
  import { untrack } from "svelte";
  import { fiscalYear } from "../lib/api";
  import { bus, EVENTS } from "../lib/bus";
  import { errorMessage } from "../lib/errors";
  import { canReset, disagreement, fyExample, monthName, monthOptions, sourceLine } from "../lib/fiscal";
  import { memory } from "../lib/stores/memory.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import type { FiscalYearSetting } from "../lib/types";

  let setting = $state<FiscalYearSetting | null>(null);
  let error = $state<string | null>(null);
  let busy = $state(false);
  const options = monthOptions();

  async function load() {
    try {
      setting = await fiscalYear.get();
      error = null;
    } catch (e) {
      error = errorMessage(e);
    }
  }

  $effect(() => {
    void memory.active;           // reload when the project changes
    untrack(() => void load());
  });

  async function save(start: number | null) {
    busy = true;
    try {
      setting = await fiscalYear.set(start);
      error = null;
      ui.toast("ok", start == null ? "Fiscal year back to automatic" : `Fiscal year starts in ${monthName(start)}`, "Documents dated by an FY label were re-dated.");
      await Promise.all(bus.emit(EVENTS.DOCUMENTS_CHANGED, { reason: "fiscal-year" }));
    } catch (e) {
      error = errorMessage(e);
    } finally {
      busy = false;
    }
  }
</script>

<h2>Fiscal year</h2>
<div class="fy">
  <label class="field fy-field">
    <span class="label">Fiscal year starts in</span>
    <select class="input" aria-label="Fiscal year starts in" disabled={busy || !setting}
      value={setting?.start_month ?? 1}
      onchange={(e) => void save(Number((e.target as HTMLSelectElement).value))}>
      {#each options as o, ki (o.value + "#" + ki)}<option value={o.value}>{o.label}</option>{/each}
    </select>
  </label>
  {#if canReset(setting)}
    <button type="button" class="btn btn--ghost btn--sm" disabled={busy} onclick={() => void save(null)}>Use automatic</button>
  {/if}
</div>
{#if setting}
  <p class="hint fy-src">{sourceLine(setting)}{#if disagreement(setting)} {disagreement(setting)}{/if}</p>
  <p class="hint">{fyExample(setting.start_month)} — labels like FY26 and Q3 FY26 name the fiscal year by the year it ends. Changing this re-dates the documents dated by such a label; dates you corrected yourself stay as you set them.</p>
{/if}
{#if error}<p class="err">{error}</p>{/if}

<style>
  /* Settings' own rules are scoped to it; this panel carries the few it uses. */
  h2 { font-size: var(--fs-13); font-weight: 600; margin: 30px 0 12px; }
  .fy { display: flex; align-items: flex-end; gap: 10px; flex-wrap: wrap; }
  .fy-field { display: grid; gap: 6px; min-width: 220px; max-width: 340px; }
  .fy-field select { height: 30px; font-size: var(--fs-12); }
  .hint { font-size: var(--fs-12); color: var(--text-2); margin-top: 10px; max-width: 64ch; }
  .fy-src { margin-top: 12px; color: var(--text-1); }
  .err { margin-top: 10px; color: var(--danger); font-size: var(--fs-12); }
</style>
