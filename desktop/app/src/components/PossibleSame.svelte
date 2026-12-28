<script lang="ts">
  // cg83 — "Possibly the same as <other>" on the selected entity: the quote that hinted at it, the
  // document it came from, and two quiet buttons. Merge accepts the proposal; Keep apart rejects it
  // (and the pair is not offered again). Everything shown is user data and goes in as text.
  import { untrack } from "svelte";
  import Icon from "./Icon.svelte";
  import { api } from "../lib/api";
  import { bus, EVENTS } from "../lib/bus";
  import { errorMessage } from "../lib/errors";
  import { notesOf, possibleSameApi, type PossibleSameNote } from "../lib/possibleSame";
  import { graph } from "../lib/stores/graph.svelte";
  import { library } from "../lib/stores/library.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { docDisplayName } from "../lib/format";

  let { id }: { id: string } = $props();

  let notes = $state<PossibleSameNote[]>([]);
  let busy = $state<string | null>(null);
  let seq = 0;

  async function load(target: string) {
    const mine = ++seq;
    try {
      const r = await possibleSameApi.forEntity(target);
      if (mine === seq) notes = notesOf(r);
    } catch {
      // an engine without the route, or a busy memory: no note, nothing to say
      if (mine === seq) notes = [];
    }
  }

  $effect(() => {
    const target = id;
    untrack(() => {
      notes = [];
      if (target && !target.startsWith("doc::")) void load(target);
    });
  });
  // a merge or a decision elsewhere changes what is offered
  $effect(() => {
    const off = bus.on(EVENTS.PROPOSALS_CHANGED, () => void load(id));
    return off;
  });

  const docName = (n: PossibleSameNote) => {
    const r = n.doc_id ? library.docs.find((d) => d.doc_id === n.doc_id) : null;
    return r ? docDisplayName(r) : n.document || n.doc_id || "a document";
  };

  async function decide(n: PossibleSameNote, merge: boolean) {
    busy = n.proposal_id;
    try {
      if (merge) await api.accept(n.proposal_id);
      else await api.reject(n.proposal_id);
      notes = notes.filter((x) => x.proposal_id !== n.proposal_id);
      ui.toast("ok", merge ? `Merged with ${n.other}` : `Kept apart from ${n.other}`, merge ? "Undo it from Activity." : "It will not be suggested again.");
      graph.dossiers = {};
      bus.emit(EVENTS.PROPOSALS_CHANGED);
      bus.emit(EVENTS.GRAPH_CHANGED);
      bus.emit(EVENTS.ACTIVITY_CHANGED);
      void load(id);
    } catch (e) {
      ui.toast("danger", "Could not record that", errorMessage(e));
    } finally {
      busy = null;
    }
  }
</script>

{#if notes.length}
  <div class="same" data-testid="possible-same" aria-label="Possibly the same">
    {#each notes as n (n.proposal_id)}
      <div class="note" data-testid="possible-same-note">
        <div class="line">
          <Icon name="split" size={12} />
          <span>Possibly the same as <button type="button" class="other" data-testid="possible-same-other" onclick={() => graph.select(n.other_id)}>{n.other}</button></span>
        </div>
        {#if n.quote}<blockquote class="q selectable">{n.quote}</blockquote>{/if}
        <div class="meta faint">
          <Icon name="file" size={11} /><span class="truncate" title={docName(n)}>{docName(n)}</span>
        </div>
        {#if n.why}<div class="why faint">{n.why}</div>{/if}
        <div class="acts">
          <button type="button" class="btn btn--sm" disabled={busy === n.proposal_id} onclick={() => decide(n, true)} data-testid="possible-same-merge">Merge</button>
          <button type="button" class="btn btn--ghost btn--sm" disabled={busy === n.proposal_id} onclick={() => decide(n, false)} data-testid="possible-same-apart">Keep apart</button>
        </div>
      </div>
    {/each}
  </div>
{/if}

<style>
  .same {
    display: grid;
    gap: 8px;
    margin: 12px 18px 0;
  }
  .note {
    display: grid;
    gap: 6px;
    padding: 10px 12px;
    border-radius: calc(10px * var(--radius-scale));
    border: 1px solid var(--line);
    background: var(--bg-2);
    min-width: 0;
  }
  .line {
    display: flex;
    align-items: center;
    gap: 7px;
    font-size: var(--fs-13);
    color: var(--text-1);
  }
  .line :global(svg) {
    flex: none;
    color: var(--text-2);
  }
  .other {
    font-weight: 600;
    color: var(--text-0);
  }
  .other:hover {
    color: var(--accent);
  }
  .q {
    margin: 0;
    padding-left: 10px;
    border-left: 2px solid var(--line-strong, var(--line));
    font-size: var(--fs-12);
    line-height: 1.5;
    color: var(--text-1);
    overflow-wrap: anywhere;
  }
  .meta {
    display: flex;
    align-items: center;
    gap: 5px;
    font-size: var(--fs-11, 11px);
    min-width: 0;
  }
  .why {
    font-size: var(--fs-11, 11px);
  }
  .acts {
    display: flex;
    gap: 6px;
  }
</style>
