<script lang="ts">
  // cg375 — "Portfolio companies" of a client account: company, what it is, working with (a word), key stakeholders
  // (a name opens that person), the opportunities tied to it (a count that opens to their names and stages) and any
  // linked project. "Working with" sorts. Each row has its source chip.
  import SourceChip from "./SourceChip.svelte";
  import AccountEmpty from "./AccountEmpty.svelte";
  import Unplaced from "./Unplaced.svelte";
  import { EMPTY_WORDS, FILTER_FROM, filterCompanies, sortCompanies, workingWord, type CompaniesData } from "../../lib/account";
  import { accountUi as ui } from "../../lib/stores/account.svelte";

  interface Props {
    data: CompaniesData | null | undefined;
    readingOff?: boolean;
    /** a stakeholder was chosen: the page opens that person (in the People tab when it can switch tabs) */
    onperson?: (id: string) => void;
  }
  let { data, readingOff = false, onperson }: Props = $props();
  const found = $derived(sortCompanies(filterCompanies(data?.items ?? [], ui.companyFilter), ui.workingSort));
  // a client can hold hundreds of companies: the page draws the first ones, and all of them when asked
  const FIRST = 60;
  let all = $state(false);
  const rows = $derived(all ? found : found.slice(0, FIRST));
  // a column with nothing in any row is not drawn
  const has = $derived({
    work: (data?.items ?? []).some((c) => c.work),
    people: (data?.items ?? []).some((c) => c.stakeholders.length),
    opps: (data?.items ?? []).some((c) => c.opportunities.length),
    linked: (data?.items ?? []).some((c) => c.engagements.length),
  });
  const sortWords = $derived(ui.workingSort === "working" ? "Yes first" : ui.workingSort === "working-desc" ? "Not stated first" : "");
</script>

<div class="co" data-testid="companies-table">
  {#if (data?.items.length ?? 0) > FILTER_FROM}
    <div class="find"><input type="search" placeholder="Find a company" aria-label="Find a company" bind:value={ui.companyFilter} data-testid="company-filter" /><span class="sub" role="status">{found.length === data?.items.length ? `${found.length} companies` : `${found.length} of ${data?.items.length}`}</span></div>
  {/if}
  {#if data?.items.length && !found.length}
    <p class="none">{EMPTY_WORDS.noMatch}</p>
  {:else if !rows.length}
    <AccountEmpty text={readingOff ? EMPTY_WORDS.readingOff : EMPTY_WORDS.noCompanies} />
  {:else}
    <div class="wrap">
      <table>
        <caption class="sr">Portfolio companies</caption>
        <thead>
          <tr>
            <th scope="col">Company</th>
            <th scope="col">What it is</th>
            <th scope="col" aria-sort={ui.workingSort === "working" ? "ascending" : ui.workingSort === "working-desc" ? "descending" : "none"}>
              <button type="button" class="sort" onclick={() => ui.nextWorkingSort()} data-testid="sort-working" aria-label="Working with. Sort. {sortWords || 'Not sorted'}">Working with{#if sortWords}<span class="sub"> {sortWords}</span>{/if}</button>
            </th>
            {#if has.work}<th scope="col">Work won</th>{/if}
            {#if has.people}<th scope="col">Key stakeholders</th>{/if}
            {#if has.opps}<th scope="col">Opportunities</th>{/if}
            {#if has.linked}<th scope="col">Linked project</th>{/if}
            <th scope="col" class="srcc">Source</th>
          </tr>
        </thead>
        <tbody>
          {#each rows as c (c.id)}
            <tr data-row={c.id}>
              <th scope="row" class="name">{c.name}</th>
              <td>{c.what_it_is}</td>
              <td data-testid="working-with" data-working={c.working_with}>{workingWord(c.working_with)}{#if c.working && c.working_with !== "yes"}<span class="sub"> through a linked project</span>{/if}</td>
              {#if has.work}<td class="wk" data-testid="company-work">{c.work}</td>{/if}
              {#if has.people}<td class="op-c">
                {#if c.stakeholders.length}
                  <ul class="st">
                    {#each c.stakeholders as s (s.id)}
                      <li>{#if onperson}<button type="button" class="lnk" data-testid="stakeholder" onclick={() => onperson?.(s.id)}>{s.name}</button>{:else}<span data-testid="stakeholder">{s.name}</span>{/if}{#if s.role}<span class="sub"> {s.role}</span>{/if}</li>
                    {/each}
                    {#if c.stakeholders_more > 0}<li class="sub">and {c.stakeholders_more} more</li>{/if}
                  </ul>
                {/if}
              </td>{/if}
              {#if has.opps}<td class="op-c">
                {#if c.opportunities.length}
                  <details class="op"><summary data-testid="opp-count">{c.opportunities.length} {c.opportunities.length === 1 ? "opportunity" : "opportunities"}</summary>
                    <ul>{#each c.opportunities as o (o.id)}<li>{o.name}{#if o.stage}<span class="sub"> {o.stage}</span>{/if}</li>{/each}</ul>
                  </details>
                {/if}
              </td>{/if}
              {#if has.linked}<td class="op-c">
                {#if c.engagements.length}<ul class="st">{#each c.engagements as e (e.id)}<li data-testid="engagement">{e.name}{#if e.status}<span class="sub"> {e.status === "closed" ? "Closed" : "Active"}</span>{/if}</li>{/each}</ul>{/if}
              </td>{/if}
              <td>{#if c.source}<SourceChip source={c.source} />{/if}</td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
    {#if found.length > rows.length}<button type="button" class="lnk more" onclick={() => (all = true)} data-testid="companies-all">Show all {found.length}</button>{/if}
  {/if}
  <Unplaced n={data?.unplaced_corrections} />
</div>

<style>
  .co { min-width: 0; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); overflow: hidden; }
  .wrap { overflow: auto; max-height: min(70vh, 40rem); }
  table { border-collapse: collapse; width: 100%; font-size: var(--fs-13); }
  th, td { padding: 9px 14px; text-align: left; border-bottom: 1px solid var(--line); vertical-align: top; overflow-wrap: anywhere; }
  thead th { white-space: nowrap; position: sticky; top: 0; z-index: 1; font-size: var(--fs-12); color: var(--text-1); font-weight: 600; background: var(--bg-2); }
  tbody tr:last-child > * { border-bottom: 0; }
  th.name { font-weight: 600; color: var(--text-0); }
  .sub { font-size: var(--fs-11); color: var(--text-2); font-weight: 400; }
  .sort { all: unset; cursor: pointer; font-weight: 600; border-bottom: 1px dashed var(--text-2); }
  .sort:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
  .st { list-style: none; margin: 0; padding: 0; display: grid; gap: 2px; }
  .lnk { border: 0; background: transparent; padding: 0; font: inherit; color: var(--evidence-text); cursor: pointer; text-align: left; }
  .lnk:hover { text-decoration: underline; }
  .lnk:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
  .op summary { cursor: pointer; }
  .op ul { margin: 4px 0 0; padding-left: 16px; display: grid; gap: 2px; }
  .find { display: flex; align-items: center; gap: 10px; padding: 9px 14px; border-bottom: 1px solid var(--line); }
  .find input { width: min(280px, 100%); padding: 5px 9px; font: inherit; font-size: var(--fs-13); color: var(--text-0); background: var(--bg-0); border: 1px solid var(--line); border-radius: var(--r-small); }
  .find input:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 1px; }
  .none { margin: 0; padding: 14px; font-size: var(--fs-13); color: var(--text-2); }
  .wk { min-width: 220px; }
  .op-c { min-width: 120px; }
  th.name { min-width: 130px; }
  .more { padding: 9px 14px; font-size: var(--fs-13); }
  .srcc { min-width: 180px; }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
</style>
