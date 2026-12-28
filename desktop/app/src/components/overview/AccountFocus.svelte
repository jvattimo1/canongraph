<script lang="ts">
  // 24 Dec: the short lists a person opens a client account for: the opportunities to move (what, for whom, when,
  // the next step) and the companies with work. Each row has its source chip; each list opens its own tab.
  import SourceChip from "./SourceChip.svelte";
  import { clampText, type FocusData } from "../../lib/account";
  let { data, onopen, onperson }: { data: FocusData | null | undefined; onopen?: (kind: "account_opps" | "companies" | "people_tree") => void; onperson?: (id: string) => void } = $props();
  const more = (n: number) => (n > 0 ? `See all, ${n} more` : "See all");
</script>

<div class="fo" data-testid="account-focus">
  {#if data?.opportunities.length}
    <section aria-label="Opportunities to move">
      <header><h4>Opportunities to move</h4>{#if onopen}<button type="button" class="lnk" onclick={() => onopen?.("account_opps")} data-testid="focus-opps">{more(data.opportunities_more)}</button>{/if}</header>
      <ul>
        {#each data.opportunities as o (o.id)}
          <li><p class="t"><b>{o.company || o.name}</b>{#if o.company && o.name !== o.company}<span>{o.name}</span>{/if}</p>
            <p class="s">{[o.stage, clampText(o.next_step || o.notes, false).text].filter(Boolean).join(" · ")} {#if o.source}<SourceChip source={o.source} />{/if}</p></li>
        {/each}
      </ul>
    </section>
  {/if}
  {#if data?.companies.length}
    <section aria-label="Companies we work with">
      <header><h4>Companies we work with</h4>{#if onopen}<button type="button" class="lnk" onclick={() => onopen?.("companies")} data-testid="focus-companies">{more(data.companies_more)}</button>{/if}</header>
      <ul>
        {#each data.companies as c (c.id)}
          <li><p class="t"><b>{c.name}</b></p><p class="s">{c.work} {#if c.source}<SourceChip source={c.source} />{/if}</p></li>
        {/each}
      </ul>
    </section>
  {/if}
  {#if data?.people?.length}
    <section aria-label="Relationships to build">
      <header><h4>Relationships to build</h4>{#if onopen}<button type="button" class="lnk" onclick={() => onopen?.("people_tree")}>{more(data.people_more ?? 0)}</button>{/if}</header>
      <ul>
        {#each data.people as p (p.id)}
          <li><p class="t"><button type="button" class="lnk who" onclick={() => onperson?.(p.id)} data-testid="focus-person">{p.name}</button><span>{p.role}</span></p><p class="s">{clampText(p.goal, false).text} {#if p.source}<SourceChip source={p.source} />{/if}</p></li>
        {/each}
      </ul>
    </section>
  {/if}
</div>

<style>
  .fo { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(340px, 100%), 1fr)); gap: 12px; min-width: 0; }
  section { min-width: 0; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); padding: 12px 16px; }
  header { display: flex; justify-content: space-between; align-items: baseline; gap: 10px; }
  h4 { margin: 0; font-size: var(--fs-12); font-weight: 600; color: var(--text-1); }
  ul { list-style: none; margin: 6px 0 0; padding: 0; }
  li { padding: 9px 0; border-top: 1px solid var(--line); }
  p { margin: 0; overflow-wrap: anywhere; }
  .t { font-size: var(--fs-13); color: var(--text-0); display: flex; flex-wrap: wrap; gap: 2px 8px; }
  .t span { color: var(--text-1); }
  .s { margin-top: 3px; font-size: var(--fs-12); color: var(--text-2); }
  .lnk { border: 0; background: transparent; padding: 0; font: inherit; font-size: var(--fs-12); color: var(--evidence-text); cursor: pointer; }
  .who { font-size: var(--fs-13); font-weight: 600; }
  .lnk:hover { text-decoration: underline; }
  .lnk:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
</style>
