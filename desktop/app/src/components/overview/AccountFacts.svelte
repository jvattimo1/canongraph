<script lang="ts">
  // cg375 — "At a glance" of a client account: the answered facts (what the account is, the relationship, the plan
  // period, our leads, the goals), each with its source one click away, and the counts the page carries.
  import FactButton from "./FactButton.svelte";
  import SourceChip from "./SourceChip.svelte";
  import AccountEmpty from "./AccountEmpty.svelte";
  import { countTiles, EMPTY_WORDS, hasAccountFacts, type AccountCounts, type AccountFactsData } from "../../lib/account";
  import type { Fact } from "../../lib/overview";

  let { data, counts, readingOff = false }: { data: AccountFactsData | null | undefined; counts?: Partial<AccountCounts>; readingOff?: boolean } = $props();
  const tiles = $derived(countTiles({ ...(data?.counts ?? {}), ...(counts ?? {}) }));
  /** goals of one plan say so once, not after every line (each goal still opens its own words) */
  const oneDoc = $derived((data?.goals?.length ?? 0) > 1 && new Set(data!.goals.map((g) => g.source.doc_id)).size === 1);
  const rows = $derived(
    ([["Account", data?.account_name], ["What it is", data?.account_what], ["Relationship", data?.relationship], ["Plan period", data?.plan_period]] as [string, Fact | null | undefined][]).filter(([, f]) => !!f && !!f.value),
  );
</script>

<div class="af" data-testid="account-facts">
  {#if !hasAccountFacts(data)}
    <AccountEmpty text={readingOff ? EMPTY_WORDS.readingOff : EMPTY_WORDS.noPlan} />
  {:else}
    <div class="cards">
    {#if rows.length}
      <dl class="rows card">
        {#each rows as [label, f], ki (label + "#" + ki)}
          <div class="r"><dt>{label}</dt><dd><FactButton fact={f!} size="line" name={label} /><SourceChip source={f!.source} /></dd></div>
        {/each}
      </dl>
    {/if}
    {#if data?.our_leads?.length || data?.goals?.length}
    <div class="card side">
    {#if data?.our_leads?.length}
      <section class="grp" aria-label="Our leads"><h4>Our leads</h4>
        <ul>{#each data.our_leads as l (l.id)}<li data-testid="account-lead"><FactButton fact={l} size="line" name="Our lead" />{#if l.role || l.organisation}<span class="faint lr">{[l.role, l.organisation].filter(Boolean).join(", ")}</span>{/if}</li>{/each}</ul>
      </section>
    {/if}
    {#if data?.goals?.length}
      <section class="grp" aria-label="Account goals"><h4>Account goals</h4>
        <ul>{#each data.goals as g (g.id)}<li data-testid="account-goal"><FactButton fact={g} size="line" name="Goal" />{#if !oneDoc}<SourceChip source={g.source} />{/if}</li>{/each}</ul>
        {#if oneDoc}<p class="faint from"><SourceChip source={data.goals[0].source} /></p>{/if}
      </section>
    {/if}
    </div>
    {/if}
    </div>
  {/if}
  {#if tiles.length}
    <ul class="counts" data-testid="account-counts">
      {#each tiles as t (t.key)}<li data-count={t.key}><span class="n">{t.n.toLocaleString()}</span><span class="l">{t.label}</span></li>{/each}
    </ul>
  {/if}
</div>

<style>
  .af { display: grid; gap: 14px; min-width: 0; }
  .cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(340px, 100%), 1fr)); gap: 12px; min-width: 0; }
  .card { min-width: 0; padding: 12px 16px; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); }
  .side { display: grid; gap: 14px; align-content: start; }
  .rows { margin: 0; display: grid; gap: 8px; align-content: start; }
  .r { display: grid; grid-template-columns: minmax(96px, 150px) minmax(0, 1fr); gap: 10px; align-items: baseline; }
  dt { font-size: var(--fs-12); color: var(--text-2); }
  dd { margin: 0; display: flex; flex-wrap: wrap; gap: 4px 8px; align-items: baseline; font-size: var(--fs-13); color: var(--text-0); min-width: 0; }
  .grp h4 { margin: 0 0 6px; font-size: var(--fs-12); font-weight: 600; color: var(--text-1); }
  .grp ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 6px; font-size: var(--fs-13); }
  .faint { color: var(--text-2); font-size: var(--fs-12); }
  .from { margin: 6px 0 0; }
  .lr { margin-left: 8px; }
  .counts { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap: 8px; }
  .counts li { display: grid; gap: 2px; padding: 10px 12px; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); }
  .n { font-size: 22px; line-height: 1.1; color: var(--text-0); font-variant-numeric: tabular-nums; }
  .l { font-size: var(--fs-12); color: var(--text-1); }
</style>
