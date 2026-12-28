<script lang="ts">
  // cg318 — "Rows you removed" at the foot of a tab: what the person called wrong, the reason, what else it
  // took out, and an Undo that brings all of it back. Text only.
  import { REMOVED_TITLE, type RemovedRow } from "../../lib/overview";
  let { rows, onundo, busy }: { rows: RemovedRow[]; onundo: (rid: string) => void; busy?: (rid: string) => boolean } = $props();
</script>

{#if rows.length}
  <section class="rr" aria-label={REMOVED_TITLE} data-testid="removed-rows">
    <h4>{REMOVED_TITLE}</h4>
    <ul role="list">
      {#each rows as r (r.rid)}
        <li data-testid="removed-row">
          <span class="nm">{r.name}</span> <span class="faint">({r.kind}) &middot; {r.reason_label}{r.note ? `: ${r.note}` : ""}</span>
          {#if r.also.length}<span class="faint" data-testid="removed-also">Also removed: {r.also.map((a) => `${a.name} (${a.how})`).join("; ")}.</span>{/if}
          {#if r.earlier}<span class="faint">{r.earlier} {r.earlier === 1 ? "row" : "rows"} marked from an earlier version.</span>{/if}
          <button type="button" class="btn btn--sm btn--ghost" data-testid="removed-undo" aria-label="Undo: {r.name}" disabled={busy?.(r.rid)} onclick={() => onundo(r.rid)}>Undo</button>
        </li>
      {/each}
    </ul>
  </section>
{/if}

<style>
  .rr { margin-top: 18px; }
  h4 { margin: 0 0 6px; font-size: var(--fs-12); font-weight: 600; color: var(--text-2); }
  ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; font-size: var(--fs-12); }
  li { display: flex; flex-wrap: wrap; align-items: baseline; gap: 2px 8px; }
  .nm { color: var(--text-0); font-weight: 600; }
  .faint { color: var(--text-2); }
</style>
