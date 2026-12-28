<script lang="ts">
  // cg375 — the People tab of a client account: organisation > person > reports, as an indented tree you can fold.
  // Portfolio companies are named so. A name is a button that opens the person's detail beside the tree (never a
  // modal). Keyboard: Up and Down move between rows, Right opens a fold, Left closes it, Enter opens the detail,
  // Escape closes it. A long list folds by organisation and gets a filter box by name. The chart's bar may filter it.
  import Icon from "../Icon.svelte";
  import SentimentMark from "./SentimentMark.svelte";
  import PersonDetail from "./PersonDetail.svelte";
  import AccountEmpty from "./AccountEmpty.svelte";
  import Unplaced from "./Unplaced.svelte";
  import { EMPTY_WORDS, FILTER_FROM, filterTree, orgName, sentimentWord, type PeopleTreeData, type TreeNode, type TreeOrg } from "../../lib/account";
  import { accountUi as ui } from "../../lib/stores/account.svelte";
  import type { Fact } from "../../lib/overview";

  interface Props {
    data: PeopleTreeData | null | undefined;
    readingOff?: boolean;
    canEdit?: boolean;
    oncorrect?: (f: Fact, value: string) => Promise<boolean>;
    onundo?: (factId: string) => Promise<void>;
  }
  let { data, readingOff = false, canEdit = true, oncorrect, onundo }: Props = $props();
  /** with no one's view stated anywhere, "Not stated" on every line says nothing: a person's own detail still says it */
  const anyStated = $derived((data?.people ?? []).some((p) => p.sentiment.value !== "unknown"));
  const byId = $derived(new Map((data?.people ?? []).map((p) => [p.id, p])));
  const filtering = $derived(!!ui.sentiment || !!ui.nameFilter.trim());
  const view = $derived(filterTree(data?.organisations ?? [], { sentiment: ui.sentiment, text: ui.nameFilter }));
  const person = $derived(ui.selected ? byId.get(ui.selected) ?? null : null);
  const open = (id: string) => filtering || !ui.isFolded(id);
  let root = $state<HTMLElement | null>(null);

  function keyNav(e: KeyboardEvent) {
    const t = e.target as HTMLElement;
    if (e.key === "Escape" && ui.selected) {
      e.stopPropagation();
      const was = ui.selected;
      ui.close();
      queueMicrotask(() => root?.querySelector<HTMLElement>(`[data-nav="${CSS.escape(was)}"]`)?.focus());
      return;
    }
    if (!root || !["ArrowDown", "ArrowUp", "ArrowRight", "ArrowLeft", "Home", "End"].includes(e.key)) return;
    if (t.tagName === "INPUT") return;
    const navs = [...root.querySelectorAll<HTMLElement>("[data-nav]")];
    const i = navs.indexOf(t.closest<HTMLElement>("[data-nav]") ?? t);
    if (i < 0) return;
    const row = navs[i];
    const fold = row.dataset.fold;
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      if (!fold || filtering) return;
      e.preventDefault();
      if ((e.key === "ArrowRight") === ui.isFolded(fold)) ui.toggleFold(fold);
      return;
    }
    e.preventDefault();
    const j = e.key === "Home" ? 0 : e.key === "End" ? navs.length - 1 : Math.max(0, Math.min(navs.length - 1, i + (e.key === "ArrowDown" ? 1 : -1)));
    navs[j]?.focus();
  }
</script>

{#snippet node(n: TreeNode & { matched?: boolean }, depth: number)}
  <li class="n" style="--d:{depth}">
    <div class="prow" class:dim={n.matched === false} class:sel={ui.selected === n.id}>
      {#if n.reports.length}
        <button type="button" class="fold" aria-expanded={open(n.id)} aria-label="{open(n.id) ? 'Fold' : 'Open'} the people who report to {n.name}" disabled={filtering} onclick={() => ui.toggleFold(n.id)}><Icon name={open(n.id) ? "chevron-down" : "chevron-right"} size={12} /></button>
      {:else}<span class="fold sp" aria-hidden="true"></span>{/if}
      <button type="button" class="who" data-nav={n.id} data-fold={n.reports.length ? n.id : undefined} data-testid="person-row" aria-pressed={ui.selected === n.id} onclick={() => ui.select(ui.selected === n.id ? null : n.id)}>
        <span class="nm">{n.name}</span>{#if n.role}<span class="role">{n.role}</span>{/if}
      </button>
      {#if anyStated}<SentimentMark value={n.sentiment} />{/if}
    </div>
    {#if n.reports.length && open(n.id)}
      <ul class="lvl">{#each n.reports as r (r.id)}{@render node(r, depth + 1)}{/each}</ul>
    {/if}
  </li>
{/snippet}

<div class="pt" data-testid="people-tree" bind:this={root}>
  {#if !data || !data.people.length}
    <AccountEmpty text={readingOff ? EMPTY_WORDS.readingOff : EMPTY_WORDS.noPeople} />
  {:else}
    {#if data.count > FILTER_FROM}
      <label class="flt">Filter by name<input type="text" bind:value={ui.nameFilter} placeholder="Part of a name" data-testid="tree-filter" /></label>
    {/if}
    {#if ui.sentiment}
      <p class="chip" data-testid="tree-sentiment-filter">Showing only people who are {sentimentWord(ui.sentiment)}. <button type="button" class="lnk" onclick={() => (ui.sentiment = null)}>Clear</button></p>
    {/if}
    <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
    <div class="split" class:two={!!person} onkeydown={keyNav} role="presentation">
      <div class="tree">
        {#if filtering && !view.orgs.length}
          <p class="none" data-testid="tree-nomatch">{EMPTY_WORDS.noMatch}</p>
        {/if}
        {#each view.orgs as o (o.id)}
          {@const org = o as TreeOrg}
          <section class="org" aria-label={orgName(org)} data-testid="org" data-org={org.id}>
            <h4>
              <button type="button" class="fold" aria-expanded={open(org.id)} aria-label="{open(org.id) ? 'Fold' : 'Open'} {orgName(org)}" disabled={filtering} onclick={() => ui.toggleFold(org.id)}><Icon name={open(org.id) ? "chevron-down" : "chevron-right"} size={12} /></button>
              <span class="on" data-nav={org.id} data-fold={org.id} tabindex="0" role="button" aria-label="{orgName(org)}, {org.count} {org.count === 1 ? 'person' : 'people'}" onkeydown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); ui.toggleFold(org.id); } }} onclick={() => ui.toggleFold(org.id)}>{orgName(org)}</span>
              {#if org.is_firm}<span class="tag" data-testid="org-firm">the client</span>{:else if org.company_id}<span class="tag" data-testid="org-portfolio">portfolio company</span>{/if}
              <span class="cnt faint">{org.count}</span>
            </h4>
            {#if open(org.id)}<ul class="lvl root">{#each org.people as n (n.id)}{@render node(n, 0)}{/each}</ul>{/if}
          </section>
        {/each}
      </div>
      {#if person}
        <PersonDetail {person} {canEdit} {oncorrect} {onundo} onclose={() => ui.close()} />
      {/if}
    </div>
    {#if !person && !filtering}<p class="hint faint">Choose a name to see what is known about them.</p>{/if}
  {/if}
  <Unplaced n={data?.unplaced_corrections} />
</div>

<style>
  .pt { display: grid; gap: 10px; min-width: 0; }
  .flt { display: grid; gap: 3px; font-size: var(--fs-12); color: var(--text-1); max-width: 320px; }
  .flt input { height: 30px; padding: 0 9px; border: 1px solid var(--line-strong); border-radius: var(--r-control); background: var(--bg-1); color: var(--text-0); font: inherit; font-size: var(--fs-13); }
  .chip, .hint, .none { margin: 0; font-size: var(--fs-12); color: var(--text-1); }
  .faint { color: var(--text-2); }
  .lnk { border: 0; background: transparent; padding: 0; font: inherit; color: var(--evidence-text); cursor: pointer; text-decoration: underline; }
  .split { display: grid; grid-template-columns: minmax(0, 1fr); gap: 14px; align-items: start; }
  .split.two { grid-template-columns: minmax(0, 1.1fr) minmax(0, 1fr); }
  @container (max-width: 640px) { .split.two { grid-template-columns: minmax(0, 1fr); } }
  .tree { display: grid; gap: 10px; min-width: 0; max-height: min(70vh, 40rem); overflow: auto; }
  .org h4 { display: flex; align-items: center; gap: 6px; margin: 0 0 4px; font-size: var(--fs-13); font-weight: 600; color: var(--text-0); }
  .org .on { cursor: pointer; overflow-wrap: anywhere; border-radius: var(--r-small); }
  .org .on:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
  .tag { font-size: var(--fs-11); font-weight: 500; color: var(--text-1); border: 1px solid var(--line-strong); border-radius: 999px; padding: 0 7px; white-space: nowrap; }
  .cnt { font-size: var(--fs-12); font-weight: 400; }
  .lvl { list-style: none; margin: 0; padding: 0; display: grid; gap: 1px; }
  .lvl .lvl { padding-left: 18px; }
  .prow { display: flex; align-items: center; gap: 6px; padding: 2px 4px; border-radius: var(--r-small); min-width: 0; }
  .prow.sel { background: var(--accent-soft); }
  .prow.dim .nm { color: var(--text-2); }
  .fold { all: unset; box-sizing: border-box; width: 18px; height: 18px; display: inline-flex; align-items: center; justify-content: center; flex: none; cursor: pointer; color: var(--text-2); border-radius: var(--r-small); }
  .fold.sp { cursor: default; }
  .fold:disabled { opacity: 0.4; cursor: default; }
  .fold:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 1px; }
  .who { all: unset; box-sizing: border-box; flex: 1 1 auto; min-width: 0; display: flex; flex-wrap: wrap; gap: 0 8px; align-items: baseline; padding: 3px 6px; cursor: pointer; border-radius: var(--r-small); font-size: var(--fs-13); }
  .who:hover { background: var(--accent-soft); }
  .who:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 1px; }
  .nm { font-weight: 600; color: var(--text-0); overflow-wrap: anywhere; }
  .role { font-size: var(--fs-12); color: var(--text-2); overflow-wrap: anywhere; }
</style>
