<script lang="ts">
  // cg324 — the simple editor for a written section: headings, paragraphs, lists, one table, citations. Buttons and plain
  // keyboard use; a paste is plain text. Save sends it (the engine checks the caps, each citation and each quote and
  // answers in one sentence); Cancel puts back what was saved; Undo puts back what was saved before the last Save.
  // Heavy writing belongs in your AI app or in Word.
  import Icon from "../Icon.svelte";
  import CitePicker from "./CitePicker.svelte";
  import type { Draft } from "../../lib/stores/draft.svelte";
  import { addEl, addItem, CAPS, citeRange, docChars, EL_LABEL, hasTable, moveEl, pastePlain, reflow, removeEl, removeItem, runsText, setEl, tableAddCol, tableAddRow, tableRemoveCol, tableRemoveRow, toggleMark, uncite, type Cite, type ElKind, type Run, type TextDoc, type TextEl } from "../../lib/workspace";

  let { draft, onsave, onundo, onclose }: { draft: Draft<TextDoc>; onsave: (d: TextDoc) => Promise<unknown>; onundo: (d: TextDoc) => Promise<unknown>; onclose: () => void } = $props();

  // where the cursor or selection is: a paragraph (`item` undefined) or a list item
  let sel = $state<{ el: number; item?: number; s: number; e: number } | null>(null);
  let citing = $state<{ el: number; item?: number; s: number; e: number } | null>(null);
  const doc = $derived(draft.doc);

  const KINDS: ElKind[] = ["h", "p", "ul", "ol", "table"];
  function add(kind: ElKind) {
    const next = addEl(draft.doc, kind, sel?.el);
    if (next) draft.doc = next;
    else draft.error = kind === "table" && hasTable(draft.doc) ? "A written section can hold one table. Put the second in its own section." : `A written section can hold at most ${CAPS.elements} parts.`;
  }
  const put = (i: number, el: TextEl) => (draft.doc = setEl(draft.doc, i, el));
  const runsAt = (el: TextEl, item?: number): Run[] => (el.t === "p" ? el.runs : (el.t === "ul" || el.t === "ol") && item !== undefined ? el.items[item] : []);
  function setRuns(i: number, item: number | undefined, rs: Run[]) {
    const el = draft.doc.blocks[i];
    if (el.t === "p") put(i, { ...el, runs: rs });
    else if ((el.t === "ul" || el.t === "ol") && item !== undefined) put(i, { ...el, items: el.items.map((x, k) => (k === item ? rs : x)) });
  }
  function typed(i: number, item: number | undefined, e: Event) {
    const t = e.currentTarget as HTMLInputElement | HTMLTextAreaElement;
    setRuns(i, item, reflow(runsAt(draft.doc.blocks[i], item), t.value));
    note(i, item, t);
  }
  function note(i: number, item: number | undefined, t: HTMLInputElement | HTMLTextAreaElement) {
    sel = { el: i, item, s: t.selectionStart ?? 0, e: t.selectionEnd ?? 0 };
  }
  /** a paste is plain text: the words go in at the cursor; a blank line starts a new paragraph below */
  function paste(i: number, item: number | undefined, e: ClipboardEvent) {
    e.preventDefault();
    const parts = pastePlain(e.clipboardData?.getData("text/plain") ?? "");
    if (!parts.length) return;
    const t = e.currentTarget as HTMLInputElement | HTMLTextAreaElement;
    const s = t.selectionStart ?? 0;
    const en = t.selectionEnd ?? s;
    const cur = runsAt(draft.doc.blocks[i], item);
    const text = runsText(cur);
    const first = parts[0];
    setRuns(i, item, reflow(cur, text.slice(0, s) + first + text.slice(en)));
    const rest = parts.slice(1);
    if (rest.length && draft.doc.blocks[i].t === "p") {
      let d = draft.doc;
      rest.forEach((p, k) => {
        const n = addEl(d, "p", i + k);
        if (n) d = setEl(n, i + k + 1, { t: "p", runs: [{ text: p }] });
      });
      draft.doc = d;
    }
  }
  function mark(m: "b" | "i") {
    if (!sel || sel.e <= sel.s) return;
    setRuns(sel.el, sel.item, toggleMark(runsAt(draft.doc.blocks[sel.el], sel.item), sel.s, sel.e, m));
  }
  function openCite() {
    if (sel) citing = { ...sel };
  }
  function cited(c: Cite) {
    if (!citing) return;
    setRuns(citing.el, citing.item, citeRange(runsAt(draft.doc.blocks[citing.el], citing.item), citing.s, citing.e, c));
    citing = null;
  }
  const citesIn = (rs: Run[]) => rs.map((r, k) => ({ r, k })).filter((x) => x.r.cite);
  function key(e: KeyboardEvent) {
    if ((e.metaKey || e.ctrlKey) && e.key === "s") {
      e.preventDefault();
      void onsave(draft.doc);
    }
  }
  const chars = $derived(docChars(draft.doc));
</script>

<div class="ed" role="group" aria-label="Edit this written section" data-testid="text-editor" onkeydown={key}>
  <div class="bar" role="toolbar" aria-label="Add to this section">
    {#each KINDS as k (k)}
      <button type="button" class="btn btn--sm" onclick={() => add(k)} disabled={k === "table" && hasTable(doc)} data-add={k}><Icon name="plus" size={12} />{EL_LABEL[k]}</button>
    {/each}
    <span class="sp"></span>
    <button type="button" class="btn btn--sm" disabled={!sel || sel.e <= sel.s} onclick={() => mark("b")} aria-label="Bold" data-testid="mark-b"><b>B</b></button>
    <button type="button" class="btn btn--sm" disabled={!sel || sel.e <= sel.s} onclick={() => mark("i")} aria-label="Italic" data-testid="mark-i"><i>I</i></button>
    <button type="button" class="btn btn--sm" disabled={!sel || !(doc.blocks[sel.el]?.t === "p" || doc.blocks[sel.el]?.t === "ul" || doc.blocks[sel.el]?.t === "ol")} onclick={openCite} data-testid="add-citation"><Icon name="quote" size={12} />Add a citation</button>
  </div>

  {#if citing}<CitePicker onpick={cited} onclose={() => (citing = null)} />{/if}

  {#if !doc.blocks.length}<p class="faint">Nothing yet. Add a heading, a paragraph, a list or a table.</p>{/if}

  {#each doc.blocks as el, i (i)}
    <section class="el" aria-label="{EL_LABEL[el.t]} {i + 1}">
      <header>
        <span class="k">{EL_LABEL[el.t]}</span>
        <span class="sp"></span>
        <button type="button" class="btn btn--sm btn--ghost" aria-label="Move this {EL_LABEL[el.t].toLowerCase()} up" disabled={i === 0} onclick={() => (draft.doc = moveEl(draft.doc, i, -1))}><Icon name="chevron-up" size={12} /></button>
        <button type="button" class="btn btn--sm btn--ghost" aria-label="Move this {EL_LABEL[el.t].toLowerCase()} down" disabled={i === doc.blocks.length - 1} onclick={() => (draft.doc = moveEl(draft.doc, i, 1))}><Icon name="chevron-down" size={12} /></button>
        <button type="button" class="btn btn--sm btn--ghost" aria-label="Remove this {EL_LABEL[el.t].toLowerCase()}" onclick={() => (draft.doc = removeEl(draft.doc, i))}><Icon name="trash" size={12} /></button>
      </header>
      {#if el.t === "h"}
        <input type="text" class="h" value={el.text} maxlength="200" aria-label="Heading" oninput={(e) => put(i, { t: "h", text: e.currentTarget.value })} onfocus={() => (sel = { el: i, s: 0, e: 0 })} />
      {:else if el.t === "p"}
        <textarea rows="3" value={runsText(el.runs)} aria-label="Paragraph" oninput={(e) => typed(i, undefined, e)} onselect={(e) => note(i, undefined, e.currentTarget)} onkeyup={(e) => note(i, undefined, e.currentTarget)} onmouseup={(e) => note(i, undefined, e.currentTarget)} onfocus={(e) => note(i, undefined, e.currentTarget)} onpaste={(e) => paste(i, undefined, e)}></textarea>
        {#each citesIn(el.runs) as c, ki (c.k + "#" + ki)}<span class="chip">{c.r.cite?.name ?? c.r.cite?.doc_id}{c.r.cite?.locator ? `, ${c.r.cite.locator}` : ""}<button type="button" aria-label="Take this citation off" onclick={() => setRuns(i, undefined, uncite(el.runs, c.k))}><Icon name="x" size={10} /></button></span>{/each}
      {:else if el.t === "ul" || el.t === "ol"}
        <ul class="items">
          {#each el.items as it, j (j)}
            <li>
              <input type="text" value={runsText(it)} aria-label="Item {j + 1}" oninput={(e) => typed(i, j, e)} onselect={(e) => note(i, j, e.currentTarget)} onkeyup={(e) => note(i, j, e.currentTarget)} onfocus={(e) => note(i, j, e.currentTarget)} onpaste={(e) => paste(i, j, e)} />
              <button type="button" class="btn btn--sm btn--ghost" aria-label="Remove item {j + 1}" onclick={() => put(i, removeItem(el, j))}><Icon name="x" size={12} /></button>
              {#each citesIn(it) as c, ki (c.k + "#" + ki)}<span class="chip">{c.r.cite?.name ?? c.r.cite?.doc_id}<button type="button" aria-label="Take this citation off" onclick={() => setRuns(i, j, uncite(it, c.k))}><Icon name="x" size={10} /></button></span>{/each}
            </li>
          {/each}
        </ul>
        <div><button type="button" class="btn btn--sm btn--ghost" onclick={() => { const n = addItem(el, el.items.length - 1); if (n) put(i, n); }} disabled={el.items.length >= CAPS.listItems}><Icon name="plus" size={12} />Add an item</button></div>
      {:else if el.t === "table"}
        <div class="tw"><table>
          <thead><tr>{#each el.head as h, j (j)}<th><input type="text" value={h} aria-label="Column {j + 1}" maxlength="80" oninput={(e) => put(i, { ...el, head: el.head.map((x, k) => (k === j ? e.currentTarget.value : x)) })} />{#if el.head.length > 1}<button type="button" class="btn btn--sm btn--ghost" aria-label="Remove column {j + 1}" onclick={() => put(i, tableRemoveCol(el, j))}><Icon name="x" size={11} /></button>{/if}</th>{/each}<th></th></tr></thead>
          <tbody>{#each el.rows as row, r (r)}<tr>{#each row as cell, j (j)}<td><input type="text" value={runsText(cell)} aria-label="Row {r + 1}, column {j + 1}" oninput={(e) => put(i, { ...el, rows: el.rows.map((rw, a) => (a === r ? rw.map((c, b) => (b === j ? reflow(c, e.currentTarget.value) : c)) : rw)) })} onpaste={(e) => { e.preventDefault(); const t = pastePlain(e.clipboardData?.getData("text/plain") ?? "").join(" "); const inp = e.currentTarget; inp.setRangeText(t, inp.selectionStart ?? 0, inp.selectionEnd ?? 0, "end"); inp.dispatchEvent(new Event("input", { bubbles: true })); }} /></td>{/each}<td><button type="button" class="btn btn--sm btn--ghost" aria-label="Remove row {r + 1}" onclick={() => put(i, tableRemoveRow(el, r))}><Icon name="x" size={11} /></button></td></tr>{/each}</tbody>
        </table></div>
        <div class="tb">
          <button type="button" class="btn btn--sm btn--ghost" disabled={el.rows.length >= CAPS.tableRows} onclick={() => { const n = tableAddRow(el); if (n) put(i, n); }}><Icon name="plus" size={12} />Add a row</button>
          <button type="button" class="btn btn--sm btn--ghost" disabled={el.head.length >= CAPS.tableCols} onclick={() => { const n = tableAddCol(el); if (n) put(i, n); }}><Icon name="plus" size={12} />Add a column</button>
        </div>
      {/if}
    </section>
  {/each}

  {#if draft.error}<p class="err" role="alert" data-testid="editor-error">{draft.error}</p>{/if}
  <div class="foot">
    <span class="faint small" class:over={chars > CAPS.chars}>{chars.toLocaleString("en-US")} of {CAPS.chars.toLocaleString("en-US")} characters</span>
    <span class="sp"></span>
    {#if draft.canUndo}<button type="button" class="btn btn--sm btn--ghost" disabled={draft.saving} onclick={() => void onundo(draft.doc)} data-testid="undo-save"><Icon name="undo" size={12} />Undo the last save</button>{/if}
    <button type="button" class="btn btn--sm btn--ghost" onclick={() => { draft.cancel(); onclose(); }} data-testid="cancel">Cancel</button>
    <button type="button" class="btn btn--sm btn--primary" disabled={draft.saving} onclick={() => void onsave(draft.doc)} data-testid="save">{draft.saving ? "Saving…" : "Save"}</button>
  </div>
</div>

<style>
  .ed { display: grid; gap: 10px; min-width: 0; }
  .bar { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
  .sp { flex: 1 1 auto; }
  .el { display: grid; gap: 6px; padding: 8px 10px; border: 1px solid var(--line); border-radius: var(--r-control); background: var(--bg-0); min-width: 0; }
  .el header { display: flex; gap: 4px; align-items: center; }
  .k { font-size: var(--fs-12); font-weight: 600; color: var(--text-2); }
  input[type="text"], textarea { padding: 6px 9px; border: 1px solid var(--line-strong); border-radius: var(--r-control); background: var(--bg-1); color: var(--text-0); font: inherit; font-size: var(--fs-13); box-sizing: border-box; width: 100%; min-width: 0; }
  textarea { resize: vertical; line-height: 1.5; }
  .h { font-weight: 600; font-size: var(--fs-15); }
  .items { list-style: none; margin: 0; padding: 0; display: grid; gap: 6px; }
  .items li { display: flex; flex-wrap: wrap; gap: 4px; align-items: center; }
  .items li input { flex: 1 1 200px; }
  .chip { display: inline-flex; gap: 4px; align-items: center; padding: 1px 4px 1px 8px; border-radius: 999px; background: var(--evidence-softer); color: var(--evidence-text); font-size: var(--fs-12); }
  .chip button { border: 0; background: transparent; color: inherit; cursor: pointer; display: grid; padding: 2px; }
  .tw { overflow-x: auto; }
  table { border-collapse: collapse; }
  th, td { padding: 2px; }
  td input, th input { min-width: 90px; }
  .tb { display: flex; gap: 6px; }
  .err { margin: 0; padding: 8px 10px; border: 1px solid var(--danger); border-radius: var(--r-control); font-size: var(--fs-13); }
  .foot { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
  .small { font-size: var(--fs-12); }
  .over { color: var(--danger); }
</style>
