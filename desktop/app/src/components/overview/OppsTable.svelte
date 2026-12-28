<script lang="ts">
  // cg375 — "Opportunities" of a client account: name, company, owner, stage, notes (a long note is clamped, with
  // "more") and the next step; each row has its source chip.
  import SourceChip from "./SourceChip.svelte";
  import AccountEmpty from "./AccountEmpty.svelte";
  import Unplaced from "./Unplaced.svelte";
  import { clampText, EMPTY_WORDS, type OppsData } from "../../lib/account";
  import { accountUi as ui } from "../../lib/stores/account.svelte";

  let { data, readingOff = false }: { data: OppsData | null | undefined; readingOff?: boolean } = $props();
  const rows = $derived(data?.items ?? []);
</script>

<div class="op" data-testid="opps-table">
  {#if !rows.length}
    <AccountEmpty text={readingOff ? EMPTY_WORDS.readingOff : EMPTY_WORDS.noOpportunities} />
  {:else}
    <div class="wrap">
      <table>
        <caption class="sr">Opportunities</caption>
        <thead><tr><th scope="col">Opportunity</th><th scope="col">Company</th><th scope="col">Owner</th><th scope="col">Stage</th><th scope="col">Notes</th><th scope="col">Next step</th><th scope="col" class="srcc">Source</th></tr></thead>
        <tbody>
          {#each rows as r (r.id)}
            {@const open = ui.opened.includes(r.id)}
            {@const note = clampText(r.notes, open)}
            <tr data-row={r.id}>
              <th scope="row" class="name">{r.name}</th>
              <td>{r.company}</td>
              <td>{r.owner}</td>
              <td>{r.stage}</td>
              <td class="notes"><span data-testid="opp-notes">{note.text}</span>{#if note.clipped}<button type="button" class="lnk" data-testid="opp-more" aria-expanded="false" aria-label="Show all of the notes for {r.name}" onclick={() => ui.toggleOpen(r.id)}>more</button>{:else if open && r.notes.length > 160}<button type="button" class="lnk" aria-expanded="true" aria-label="Show less of the notes for {r.name}" onclick={() => ui.toggleOpen(r.id)}>less</button>{/if}</td>
              <td>{r.next_step}</td>
              <td>{#if r.source}<SourceChip source={r.source} />{/if}</td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  {/if}
  <Unplaced n={data?.unplaced_corrections} />
</div>

<style>
  .op { min-width: 0; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); overflow: hidden; }
  .wrap { overflow: auto; max-height: min(70vh, 40rem); }
  table { border-collapse: collapse; width: 100%; font-size: var(--fs-13); }
  th, td { padding: 9px 14px; text-align: left; border-bottom: 1px solid var(--line); vertical-align: top; overflow-wrap: anywhere; }
  thead th { position: sticky; top: 0; z-index: 1; font-size: var(--fs-12); color: var(--text-1); font-weight: 600; background: var(--bg-2); white-space: nowrap; }
  tbody tr:last-child > * { border-bottom: 0; }
  th.name { font-weight: 600; color: var(--text-0); }
  .notes { max-width: 320px; }
  .lnk { border: 0; background: transparent; padding: 0; margin-left: 6px; font: inherit; color: var(--evidence-text); cursor: pointer; text-decoration: underline; }
  .lnk:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
  .srcc { min-width: 180px; }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
</style>
