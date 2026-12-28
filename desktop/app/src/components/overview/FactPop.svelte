<script lang="ts">
  // cg171 — the source popover, drawn once for the screen. Shows the value, where it came from
  // (document, place, the checked quote), any other key document's value, and what the person
  // changed. Click pins it; then Correct, Undo and Open are reachable by keyboard. Escape closes.
  import { tick } from "svelte";
  import Icon from "../Icon.svelte";
  import MarkLabel from "./MarkLabel.svelte";
  import { factText, markOfFact, sourceLabel, type Source } from "../../lib/overview";
  import { peek } from "../../lib/stores/peek.svelte";
  import { overviewStore as S } from "../../lib/stores/overview.svelte";
  import { ui } from "../../lib/stores/ui.svelte";
  import { library } from "../../lib/stores/library.svelte";

  const f = $derived(peek.fact);
  const isAlt = $derived(!!f && f.id.endsWith("#alt"));
  let box = $state<HTMLElement | null>(null);
  let draft = $state("");
  let note = $state("");
  let busy = $state(false);
  let pos = $state({ left: 0, top: 0, up: false });

  $effect(() => {
    const r = peek.rect;
    if (!r || !f) return;
    const w = 360;
    const left = Math.max(8, Math.min(r.left, window.innerWidth - w - 8));
    const up = r.bottom + 230 > window.innerHeight && r.top > 240;
    pos = { left, top: up ? r.top - 6 : r.bottom + 6, up };
  });
  $effect(() => {
    if (peek.pinned && f) void tick().then(() => box?.querySelector<HTMLElement>("button, input")?.focus());
  });
  function open(s: Source) {
    peek.close(false);
    ui.go("library", s.doc_id);
    void library.openDetail(s.doc_id, s.char_start ?? undefined, s.char_end ?? undefined);
  }
  function startEdit() {
    draft = f?.value ?? "";
    note = "";
    peek.editing = true;
    void tick().then(() => box?.querySelector<HTMLInputElement>("input")?.focus());
  }
  async function save() {
    if (!f || busy) return;
    busy = true;
    const ok = await S.correct(f, draft, note.trim() || undefined);
    busy = false;
    if (ok) peek.close(true);
  }
  async function undo() {
    if (!f) return;
    const id = f.id;
    peek.close(true);
    await S.undoCorrection(id);
  }
  function key(e: KeyboardEvent) {
    if (e.key === "Escape") {
      e.stopPropagation();
      peek.close(true);
    }
  }
</script>

{#if f}
  <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
  <div
    class="pop"
    class:pinned={peek.pinned}
    style="left:{pos.left}px; top:{pos.top}px; transform:{pos.up ? 'translateY(-100%)' : 'none'}"
    role="dialog"
    aria-label="Source of {factText(f)}"
    tabindex="-1"
    bind:this={box}
    onmouseenter={() => peek.keep()}
    onmouseleave={() => peek.hideSoon()}
    onkeydown={key}
    data-testid="fact-pop"
  >
    <div class="p-head">
      <b class="p-val">{factText(f)}</b>
      <MarkLabel mark={markOfFact(f)} />
    </div>
    <div class="p-src">
      <button type="button" class="doc" onclick={() => open(f.source)} title="Open this document">{sourceLabel(f.source)}<Icon name="external" size={11} /></button>
      <blockquote class="q">“{f.source.quote}”</blockquote>
    </div>
    {#if f.corrected}
      <div class="p-note" data-testid="pop-original">
        <b>You corrected this.</b> The documents said <b class="t">{f.corrected.original.value}</b> ({sourceLabel(f.corrected.original.source)}).
        {#if f.corrected.note}<span class="faint"> {f.corrected.note}</span>{/if}
      </div>
      {#if f.corrected.newer}
        <div class="p-note flag" data-testid="pop-newer"><b>A later document says something else:</b> <b class="t">{f.corrected.newer.value}</b> ({sourceLabel(f.corrected.newer.source)}). Your value is kept.</div>
      {/if}
    {/if}
    {#if f.also?.length}
      <div class="p-note" data-testid="pop-also">
        <b>Another key document says:</b>
        {#each f.also as a, ki (a.value + a.source.doc_id + "#" + ki)}
          <button type="button" class="doc" onclick={() => open(a.source)}><span class="t">{a.value}</span>{sourceLabel(a.source)}<Icon name="external" size={11} /></button>
        {/each}
      </div>
    {/if}
    {#if !isAlt}
      {#if peek.editing}
        <form class="edit" onsubmit={(e) => { e.preventDefault(); void save(); }}>
          <label>Your value<input type="text" bind:value={draft} /></label>
          <label>Why (optional)<input type="text" bind:value={note} /></label>
          <div class="btns"><button type="submit" class="btn btn--sm btn--primary" disabled={busy || !draft.trim()}>Save</button><button type="button" class="btn btn--sm btn--ghost" onclick={() => (peek.editing = false)}>Cancel</button></div>
        </form>
      {:else}
        <div class="btns">
          <button type="button" class="btn btn--sm" onclick={startEdit}><Icon name="edit" size={12} />Correct</button>
          {#if f.corrected}<button type="button" class="btn btn--sm btn--ghost" onclick={() => void undo()}><Icon name="undo" size={12} />Undo correction</button>{/if}
        </div>
      {/if}
    {/if}
  </div>
{/if}

<style>
  .pop { position: fixed; z-index: 60; width: 360px; max-width: calc(100vw - 16px); display: grid; gap: 10px; padding: 12px 14px; border: 1px solid var(--line-strong); border-radius: var(--r-panel); background: var(--bg-glass-strong); backdrop-filter: blur(14px); box-shadow: var(--shadow-3); font-size: var(--fs-12); color: var(--text-1); }
  .pop.pinned { border-color: var(--accent-ring); }
  .p-head { display: flex; justify-content: space-between; align-items: baseline; gap: 10px; }
  .p-val { font-size: var(--fs-15); color: var(--text-0); font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
  .p-src { display: grid; gap: 6px; }
  .doc { display: inline-flex; align-items: center; gap: 5px; max-width: 100%; text-align: left; font-size: var(--fs-12); color: var(--evidence-text); background: transparent; border: 0; padding: 0; cursor: pointer; overflow-wrap: anywhere; }
  .doc:hover { text-decoration: underline; }
  .doc:focus-visible, .btn:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
  .q { margin: 0; padding: 7px 10px; border-left: 2px solid var(--evidence-line); background: var(--evidence-softer); color: var(--text-0); font-size: var(--fs-12); line-height: 1.5; overflow-wrap: anywhere; }
  .p-note { display: grid; gap: 3px; padding: 7px 10px; border-radius: var(--r-small); background: var(--bg-2); line-height: 1.45; }
  .p-note.flag { border: 1px solid var(--warn); }
  .t { color: var(--text-0); font-variant-numeric: tabular-nums; margin-right: 5px; }
  .btns { display: flex; gap: 6px; flex-wrap: wrap; }
  .edit { display: grid; gap: 8px; }
  .edit label { display: grid; gap: 3px; font-size: var(--fs-12); color: var(--text-1); }
  .edit input { height: 30px; padding: 0 9px; border: 1px solid var(--line-strong); border-radius: var(--r-control); background: var(--bg-1); color: var(--text-0); font: inherit; font-size: var(--fs-13); }
</style>
