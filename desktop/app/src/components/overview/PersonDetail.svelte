<script lang="ts">
  // cg375 — one person of the account: role, organisation, who they report to, what we know, who on our side knows
  // them, how they feel (in the document's own words, with its source, or "set by you"), the company and the
  // opportunities they are tied to. It sits beside the tree and never hides it. Every fact has its source one click away.
  import FactButton from "./FactButton.svelte";
  import SourceChip from "./SourceChip.svelte";
  import SentimentMark from "./SentimentMark.svelte";
  import Icon from "../Icon.svelte";
  import { EMPTY_WORDS, knowsNothing, SENTIMENTS, sentimentOf, sentimentOrigin, sentimentWord, setSentiment, undoSentiment, type Person } from "../../lib/account";
  import type { Fact } from "../../lib/overview";

  interface Props {
    person: Person;
    /** false for a reader who may not write: the sentiment control is not drawn */
    canEdit?: boolean;
    oncorrect?: (f: Fact, value: string) => Promise<boolean>;
    onundo?: (factId: string) => Promise<void>;
    onclose: () => void;
  }
  let { person: p, canEdit = true, oncorrect, onundo, onclose }: Props = $props();
  let busy = $state(false);
  const origin = $derived(sentimentOrigin(p.sentiment));
  const current = $derived(sentimentOf(p.sentiment.value));
  const facts = $derived(
    ([["Role", "role", p.role], ["Organisation", "organisation", p.organisation], ["Reports to", "reports_to", p.reports_to], ["What we know", "known", p.known], ["Who on our side knows them", "our_contact", p.our_contact]] as [string, string, string][]).filter(([, , t]) => !!t),
  );
  async function choose(v: string) {
    if (busy || !oncorrect) return;
    busy = true;
    try {
      await setSentiment(p, v, oncorrect);
    } finally {
      busy = false;
    }
  }
  async function back() {
    if (busy || !onundo) return;
    busy = true;
    try {
      await undoSentiment(p, onundo);
    } finally {
      busy = false;
    }
  }
  function key(e: KeyboardEvent) {
    if (e.key === "Escape") {
      e.stopPropagation();
      onclose();
    }
  }
</script>

<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
<section class="pd" aria-label="Detail: {p.name}" data-testid="person-detail" data-person={p.id} onkeydown={key}>
  <header>
    <h4>{p.name}</h4>
    <button type="button" class="btn btn--sm btn--ghost" onclick={onclose} aria-label="Close the detail of {p.name}" data-testid="detail-close"><Icon name="x" size={12} />Close</button>
  </header>

  {#if knowsNothing(p)}
    <p class="none" data-testid="person-nothing">{EMPTY_WORDS.nothingKnown}</p>
  {/if}

  <dl>
    {#each facts as [label, col, text], ki (col + "#" + ki)}
      {@const c = p.cells?.[col]}
      <div class="r" data-field={col}>
        <dt>{label}</dt>
        <dd>{#if c && c.value}<FactButton fact={c} size="line" name="{p.name} {label}" />{#if c.source?.document}<SourceChip source={c.source} />{/if}{:else}<span>{text}</span>{#if p.source}<SourceChip source={p.source} />{/if}{/if}</dd>
      </div>
    {/each}

    <div class="r" data-field="sentiment">
      <dt>Sentiment</dt>
      <dd class="sent">
        <span class="line"><SentimentMark value={p.sentiment.value} />
          {#if origin === "yours"}<span class="you" data-testid="sentiment-yours"><Icon name="edit" size={11} />set by you</span>{/if}</span>
        {#if p.sentiment.written}
          <span class="words" data-testid="sentiment-words">In the document&rsquo;s words: &ldquo;{p.sentiment.written}&rdquo;{#if p.sentiment.source}<SourceChip source={p.sentiment.source} />{/if}</span>
        {:else if origin !== "yours"}
          <span class="words faint">No document states how they feel.</span>
        {/if}
        {#if origin === "yours" && p.sentiment.original}
          <span class="words faint" data-testid="sentiment-original">The documents said {sentimentWord(p.sentiment.original.value)}.<SourceChip source={p.sentiment.original.source} /></span>
        {/if}
      </dd>
    </div>
  </dl>

  {#if canEdit && oncorrect}
    <div class="ctl" role="group" aria-label="Set {p.name}&rsquo;s sentiment" data-testid="sentiment-control">
      <span class="faint">Set sentiment</span>
      <span class="opts">
        {#each SENTIMENTS as v (v)}
          <button type="button" class="btn btn--sm" class:btn--primary={origin === "yours" && current === v} aria-pressed={origin === "yours" && current === v} disabled={busy} data-value={v} onclick={() => void choose(v)}>{sentimentWord(v)}</button>
        {/each}
      </span>
      {#if origin === "yours" && onundo}<button type="button" class="btn btn--sm btn--ghost" disabled={busy} onclick={() => void back()} data-testid="sentiment-undo"><Icon name="undo" size={12} />Undo, back to the document</button>{/if}
    </div>
  {/if}

  {#if p.company || p.opportunities.length}
    <div class="ties" data-testid="person-ties">
      {#if p.company}<p><span class="faint">Company</span> {p.company}</p>{/if}
      {#if p.opportunities.length}
        <p class="faint">Opportunities of that company</p>
        <ul>{#each p.opportunities as o (o.id)}<li>{o.name}{#if o.stage}<span class="faint"> ({o.stage})</span>{/if}</li>{/each}</ul>
      {/if}
    </div>
  {/if}
</section>

<style>
  .pd { display: grid; gap: 12px; align-content: start; min-width: 0; padding: 14px 16px; border: 1px solid var(--line-strong); border-radius: var(--r-panel); background: var(--bg-1); }
  header { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
  h4 { margin: 0; font-size: var(--fs-15); font-weight: 600; color: var(--text-0); overflow-wrap: anywhere; }
  dl { margin: 0; display: grid; gap: 8px; }
  .r { display: grid; grid-template-columns: minmax(90px, 130px) minmax(0, 1fr); gap: 8px; align-items: baseline; }
  dt { font-size: var(--fs-12); color: var(--text-2); }
  dd { margin: 0; display: flex; flex-wrap: wrap; gap: 4px 8px; align-items: baseline; font-size: var(--fs-13); color: var(--text-0); min-width: 0; overflow-wrap: anywhere; }
  .sent { display: grid; gap: 4px; justify-items: start; }
  .line { display: inline-flex; gap: 8px; align-items: center; }
  .you { display: inline-flex; gap: 4px; align-items: center; font-size: var(--fs-11); color: var(--text-2); }
  .words { font-size: var(--fs-12); color: var(--text-1); display: inline-flex; flex-wrap: wrap; gap: 4px 6px; align-items: baseline; }
  .faint { color: var(--text-2); }
  .none { margin: 0; font-size: var(--fs-13); color: var(--text-1); }
  .ctl { display: grid; gap: 6px; font-size: var(--fs-12); }
  .opts { display: flex; flex-wrap: wrap; gap: 4px; }
  .ties { display: grid; gap: 4px; font-size: var(--fs-13); }
  .ties p { margin: 0; }
  .ties ul { margin: 0; padding-left: 18px; display: grid; gap: 2px; }
</style>
