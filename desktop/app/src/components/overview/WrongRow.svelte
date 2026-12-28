<script lang="ts">
  // cg318 — "Wrong" on a row: ONE question with fixed choices (worded for the table), what the choice would
  // also do (said before it is applied), then one click more. Every word is text; nothing is HTML.
  import { previewLines, wrongChoices, WRONG_KIND, type RowTable, type WrongPreview, type WrongReason } from "../../lib/overview";

  let { table, rowId, name, editing = false, onpreview, onconfirm }: {
    table: RowTable;
    rowId: string;
    name: string;
    editing?: boolean;
    onpreview: (reason: WrongReason, note: string) => Promise<WrongPreview | null>;
    onconfirm: (reason: WrongReason, note: string, expect: WrongPreview) => Promise<boolean>;
  } = $props();

  let open = $state(false);
  let reason = $state<WrongReason | null>(null);
  let note = $state("");
  let preview = $state<WrongPreview | null>(null);
  let busy = $state(false);
  let asked = 0;                // cg319: the answer to an older pick never shows under a newer one
  const choices = $derived(wrongChoices(table));
  const lines = $derived(previewLines(preview));
  const needsNote = $derived(reason === "other" && !note.trim());
  // cg319: nothing is confirmed before the person has seen what it would also do
  const ready = $derived(!!reason && !!preview && !needsNote && !busy);

  function toggle() {
    open = !open;
    reason = null;
    note = "";
    preview = null;
  }
  async function pick(r: WrongReason) {
    reason = r;
    preview = null;
    const n = ++asked;
    const p = await onpreview(r, note);
    if (n === asked && reason === r) preview = p;
  }
  async function confirm() {
    if (!ready || !reason || !preview) return;
    busy = true;
    const ok = await onconfirm(reason, note, preview);
    busy = false;
    if (ok) toggle();
    else void pick(reason);        // cg319: refused (the effects changed, or an error): show them as they are now
  }
</script>

<span class="wr" class:on={editing || open}>
  <button type="button" class="wb" data-testid="wrong-open" aria-expanded={open} aria-label="Wrong: {name}" onclick={toggle}>Wrong</button>
  {#if open}
    <span class="pick" role="group" aria-label="What is wrong with this {WRONG_KIND[table].kind}?" data-testid="wrong-picker">
      <span class="q">What is wrong with this {WRONG_KIND[table].kind}?</span>
      {#each choices as c (c.id)}
        <button type="button" class="ch" class:sel={reason === c.id} aria-pressed={reason === c.id} data-testid="wrong-reason" data-reason={c.id} onclick={() => void pick(c.id)}>{c.label}</button>
      {/each}
      {#if reason === "other"}
        <label class="nt"><span class="sr">A short note</span><input type="text" maxlength="300" placeholder="A short note" bind:value={note} data-testid="wrong-note" /></label>
      {/if}
      {#each lines as l, i (i)}<span class="eff" data-testid="wrong-effect">{l}</span>{/each}
      {#if reason}
        <span class="go">
          <button type="button" class="btn btn--sm btn--primary" disabled={!ready} data-testid="wrong-confirm" onclick={() => void confirm()}>Remove this row</button>
          <button type="button" class="btn btn--sm btn--ghost" onclick={toggle}>Cancel</button>
        </span>
      {/if}
    </span>
  {/if}
</span>

<style>
  .wr { display: block; font-weight: 400; }
  .wb { border: 0; background: transparent; padding: 0; font: inherit; font-size: var(--fs-11); color: var(--text-2); cursor: pointer; opacity: 0; }
  .wr.on .wb, .wb:focus-visible { opacity: 1; }
  :global(tr:hover) .wb, :global(tr:focus-within) .wb { opacity: 1; }
  .wb:hover { color: var(--text-0); text-decoration: underline; }
  .wb:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
  .pick { max-width: 26rem; display: flex; flex-wrap: wrap; gap: 4px 6px; align-items: center; margin-top: 4px; padding: 6px 8px; border: 1px solid var(--line); border-radius: var(--r-small); background: var(--bg-2); font-size: var(--fs-12); }
  .q { flex-basis: 100%; color: var(--text-1); }
  .ch { border: 1px solid var(--line-strong); background: var(--bg-1); color: var(--text-0); border-radius: var(--r-small); padding: 2px 8px; font: inherit; font-size: var(--fs-12); cursor: pointer; }
  .ch.sel { border-color: var(--accent); background: var(--bg-3); }
  .ch:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
  .nt { flex-basis: 100%; }
  .nt input { width: 100%; font: inherit; font-size: var(--fs-12); }
  .eff { flex-basis: 100%; color: var(--text-1); }
  .go { flex-basis: 100%; display: flex; gap: 6px; }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
</style>
