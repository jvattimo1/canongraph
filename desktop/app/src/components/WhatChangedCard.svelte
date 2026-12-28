<script lang="ts">
  // cg49 — one import's "What changed" card (Activity: one per import; Home: the latest, compact).
  // The engine writes every sentence; each citation in it is a button that opens the document.
  import Icon from "./Icon.svelte";
  import { conflictsStore } from "../lib/stores/conflicts.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { conflictsShown } from "../lib/features";
  import { callsStore } from "../lib/stores/calls.svelte";
  import { isCallId } from "../lib/calls";
  import { relativeTime } from "../lib/format";
  import {
    KIND_ICON, KIND_TONE, conflictDoc, headline, hiddenCount, segments, shownLines,
    type ChangeCitation, type ChangeSet,
  } from "../lib/whatChanged";

  let { cs, compact = false, fresh = false, checked = true }:
    { cs: ChangeSet; compact?: boolean; fresh?: boolean; checked?: boolean } = $props();

  const cap = $derived(compact ? 5 : 12);
  const lines = $derived(shownLines(cs, cap));
  const hidden = $derived(hiddenCount(cs, cap));
  const reviewDoc = $derived(conflictDoc(cs));

  // a call's citation opens the call (at its transcript), anything else opens the document
  let opening = $state<string | null>(null);
  async function open(c: ChangeCitation) {
    if (opening) return;
    opening = c.doc_id;
    try {
      await callsStore.ensureList(); // s8: not read at launch; the first click waits for it (and says so)
    } finally {
      opening = null;
    }
    if (isCallId(c.doc_id, callsStore.calls)) ui.go("calls", c.doc_id);
    else ui.go("library", c.doc_id);
  }

  const TONE: Record<string, string> = {
    danger: "var(--danger)", warn: "var(--warn)", accent: "var(--accent)", ok: "var(--ok)", neutral: "var(--text-1)",
  };
</script>

<section class="wc" class:compact aria-label="What changed">
  <div class="head">
    <Icon name="history" size={14} />
    <b class="title">What changed</b>
    {#if fresh}<span class="chip tiny chip--info">new</span>{/if}
    <span class="faint small when">{relativeTime(cs.at ?? null)}</span>
  </div>
  <p class="headline">{headline(cs)}</p>
  {#if lines.length}
    <ul class="lines">
      {#each lines as l, i (i)}
        <li data-kind={l.kind}>
          <span class="ic" style:color={TONE[KIND_TONE[l.kind]]}><Icon name={KIND_ICON[l.kind]} size={13} /></span>
          <span class="txt">
            {#each segments(l) as s, si (si)}
              {#if "cite" in s}
                <button type="button" class="cite" title={s.cite.quote ? `“${s.cite.quote}”` : `Open ${s.cite.document}`} onclick={() => open(s.cite)} aria-busy={opening === s.cite.doc_id} disabled={opening !== null}>{#if opening === s.cite.doc_id}<span class="spinner"></span> {/if}{s.text}</button>
              {:else}{s.text}{/if}
            {/each}
          </span>
        </li>
      {/each}
    </ul>
  {/if}
  <div class="foot">
    {#if hidden > 0}
      <span class="faint small">and {hidden} more</span>
    {/if}
    {#if conflictsShown() && (!checked || !cs.conflicts_checked)}
      <span class="faint small"><Icon name="info" size={11} /> Still checking these documents for conflicts</span>
    {/if}
    <span class="push"></span>
    {#if reviewDoc}
      {@const d = reviewDoc}
      <button type="button" class="btn btn--sm" onclick={() => conflictsStore.showForDocument(d)}>Review the conflicts <Icon name="arrow-right" size={11} /></button>
    {/if}
    {#if compact}
      <button type="button" class="btn btn--sm btn--ghost" onclick={() => ui.go("activity")}>Activity <Icon name="arrow-right" size={11} /></button>
    {/if}
  </div>
</section>

<style>
  .wc { border: 1px solid var(--line); border-radius: var(--r-panel); padding: 10px 12px; background: var(--bg-1); margin: 8px 0; display: grid; gap: 6px; text-align: left; }
  .head { display: flex; align-items: center; gap: 8px; min-width: 0; }
  .title { font-size: var(--fs-13); }
  .when { margin-left: auto; }
  .headline { margin: 0; font-size: var(--fs-13); color: var(--text-0); }
  .lines { list-style: none; margin: 0; padding: 0; display: grid; gap: 5px; }
  .lines li { display: grid; grid-template-columns: 16px minmax(0, 1fr); gap: 6px; align-items: start; font-size: var(--fs-12); line-height: 1.45; color: var(--text-1); }
  .ic { padding-top: 2px; }
  .txt { min-width: 0; overflow-wrap: anywhere; }
  .cite { border: 0; background: transparent; padding: 0; margin: 0; font: inherit; color: var(--accent); cursor: pointer; text-decoration: underline dotted; text-underline-offset: 2px; }
  .cite:hover { text-decoration-style: solid; }
  .foot { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .push { margin-left: auto; }
  .small { font-size: 12px; display: inline-flex; gap: 4px; align-items: center; }
  .compact .lines li { font-size: var(--fs-12); }
</style>
