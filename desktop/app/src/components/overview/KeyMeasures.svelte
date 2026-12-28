<script lang="ts">
  // cg227 — the business's own key measures under the P&L: the same table as the P&L, a source on every
  // value, a mark where two documents differ, and, for the person, "Not a key measure" on a row (it stays
  // out across rebuilds) with a way back. Every word comes from the engine as text; nothing is HTML.
  import DataTable from "./DataTable.svelte";
  import { keyMeasuresTable, KEY_MEASURES_NOTE, KEY_MEASURES_TITLE, type KeyMeasures, type RowWrong } from "../../lib/overview";
  let { km, building = false, onhide, wrong }: { km: KeyMeasures; building?: boolean; onhide?: (id: string, hidden: boolean) => void; wrong?: RowWrong } = $props();
</script>

<section class="km" data-testid="key-measures">
  <h4>{KEY_MEASURES_TITLE}</h4>
  <p class="kn">{KEY_MEASURES_NOTE}</p>
  {#if km.rows.length}
    <DataTable model={keyMeasuresTable(km)} {building} {wrong} />
    {#if onhide}
      <details class="edit">
        <summary>Not a key measure?</summary>
        <ul role="list">
          {#each km.rows as r (r.id)}
            <li><span>{r.label}</span><button type="button" class="btn btn--ghost btn--sm" data-testid="km-hide" aria-label="Not a key measure: {r.label}" onclick={() => onhide(r.id, true)}>Not a key measure</button></li>
          {/each}
        </ul>
      </details>
    {/if}
  {/if}
  {#if km.hidden?.length && onhide}
    <p class="back" data-testid="km-hidden">{km.hidden.length} {km.hidden.length === 1 ? "measure" : "measures"} left out:
      {#each km.hidden as h (h.id)}<button type="button" class="btn btn--ghost btn--sm" data-testid="km-show" aria-label="Show again: {h.label}" onclick={() => onhide(h.id, false)}>{h.label}: show again</button>{/each}
    </p>
  {/if}
</section>

<style>
  .km { margin-top: 16px; }
  h4 { margin: 0 0 2px; font-size: var(--fs-13); font-weight: 600; color: var(--text-1); }
  .kn { margin: 0 0 8px; font-size: var(--fs-12); color: var(--text-2); }
  .edit { margin-top: 8px; font-size: var(--fs-12); color: var(--text-2); }
  summary { cursor: pointer; }
  summary:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
  ul { list-style: none; margin: 6px 0 0; padding: 0; display: grid; gap: 4px; }
  li { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; color: var(--text-0); }
  .back { margin: 8px 0 0; font-size: var(--fs-12); color: var(--text-2); display: flex; flex-wrap: wrap; gap: 4px 8px; align-items: center; }
</style>
