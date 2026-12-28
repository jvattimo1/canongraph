<script lang="ts">
  // A table extracted from a document, as a table: sortable, and every cell cites the exact spot
  // in the source it came from — click one to see it, then open the document at that span.
  import Icon from "./Icon.svelte";
  import { tablesStore as T, sortRows, cellText, rowKind, citationPlace, TABLE_PAGE, rowsToDraw, mustShowIndexes } from "../lib/stores/tables.svelte";
  import { library } from "../lib/stores/library.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { docDisplayName, plural } from "../lib/format";

  const t = $derived(T.open);
  const r = $derived(T.result);
  const cols = $derived(r?.columns ?? []);
  // `_kind` (CG 3.0) marks the sheet's own total and section rows; it styles the row, it is not a column
  const showCols = $derived(cols.map((c, i) => ({ c, i })).filter((x) => x.c !== "_row" && x.c !== "_kind"));
  const rows = $derived.by(() => {
    const base = (r?.rows ?? []).map((row, ri) => ({ ...row, ri }));
    return T.sort ? sortRows(base, T.sort.col, T.sort.dir) : base;
  });
  // s8: the first TABLE_PAGE rows, "Show more" for the rest; an emphasised row or the selected cell's row is always drawn
  let limit = $state(TABLE_PAGE);
  $effect(() => { void r; limit = TABLE_PAGE; });
  const drawnCount = $derived.by(() => {
    const must = mustShowIndexes(rows, cols.indexOf("_row"), T.focusRows, T.cell);
    return rowsToDraw(rows.length, limit, must);
  });
  const drawn = $derived(rows.slice(0, drawnCount));
  const numeric = $derived(new Set(showCols.filter(({ i }) => (r?.rows ?? []).every((row) => row.values[i] == null || typeof row.values[i] === "number")).map(({ i }) => i)));
  const cite = $derived(T.cell ? T.citationAt(T.cell[0], T.cell[1]) : null);
  const colMeta = (name: string) => t?.columns.find((c) => c.name === name);

  function sortBy(i: number) {
    T.sort = T.sort?.col === i ? (T.sort.dir === 1 ? { col: i, dir: -1 } : null) : { col: i, dir: 1 };
  }

  function docName(id: string) {
    const d = library.docs.find((x) => x.doc_id === id);
    return d ? docDisplayName(d) : id;
  }

  function showInSource() {
    if (!cite) return;
    // read everything first: closing the viewer clears the selected cell `cite` derives from
    const { doc_id: doc, char_start: s, char_end: e } = cite;
    T.close();
    ui.go("library", doc);
    void library.openDetail(doc, s ?? undefined, e ?? undefined);
  }

  function onKey(e: KeyboardEvent) {
    if (!t) return;
    if (e.key === "Escape") {
      e.preventDefault();
      if (T.cell) T.cell = null;
      else T.close();
    }
  }
</script>

<svelte:window onkeydown={onKey} />

{#if t}
  <div class="scrim" role="presentation" onclick={() => T.close()}></div>
  <div class="tv" data-tour="table-viewer" role="dialog" aria-modal="true" aria-labelledby="tv-title">
    <header>
      <span class="ic"><Icon name="table" size={16} /></span>
      <div class="ht">
        <h2 id="tv-title">{t.title}</h2>
        <span class="meta">
          {#if t.doc_id}<button type="button" class="doclink" onclick={() => { T.close(); ui.go("library", t.doc_id); }}><Icon name="file" size={11} /> {docName(t.doc_id)}</button>{/if}
          {#if t.sheet}<span>· sheet {t.sheet}{#if t.hidden} (hidden){/if}</span>{/if}
          {#if t.range}<span class="mono">· {t.range}</span>{/if}
          {#if t.page}<span>· page {t.page}</span>{/if}
          <span>· {plural(t.row_count || r?.rows.length || 0, "row")} × {plural(showCols.length || t.columns.length, "column")}</span>
        </span>
      </div>
      <span class="hint faint">Click a cell to see where it came from</span>
      <button type="button" class="btn btn--ghost btn--icon btn--sm" aria-label="Close" onclick={() => T.close()}><Icon name="x" size={14} /></button>
    </header>

    <div class="body">
      {#if T.viewStatus === "loading"}
        <div class="sk">{#each Array(8) as _, i (i)}<span class="skeleton" style="height:14px;width:{96 - (i % 3) * 8}%"></span>{/each}</div>
      {:else if T.viewStatus === "error"}
        <p class="err"><Icon name="alert" size={14} /> {T.viewError}</p>
      {:else if r}
        <div class="grid-wrap">
          <table>
            <thead>
              <tr>
                <th class="rn">#</th>
                {#each showCols as { c, i } (c)}
                  {@const m = colMeta(c)}
                  <th class:num={numeric.has(i)} aria-sort={T.sort?.col === i ? (T.sort.dir === 1 ? "ascending" : "descending") : "none"}>
                    <button type="button" onclick={() => sortBy(i)}>
                      <span>{m?.label ?? c}</span>{#if m?.unit}<span class="unit">{m.unit}</span>{/if}
                      <span class="sort" class:on={T.sort?.col === i}>{T.sort?.col === i ? (T.sort.dir === 1 ? "↑" : "↓") : "↕"}</span>
                    </button>
                  </th>
                {/each}
              </tr>
            </thead>
            <tbody>
              {#each drawn as row (row.ri)}
                {@const rowNo = Number(row.values[cols.indexOf("_row")] ?? row.ri + 1)}
                {@const kind = rowKind(cols, row.values)}
                <tr class:focus={T.focusRows.has(rowNo)} class:total={kind === "total"} class:section={kind === "section"} title={kind === "total" ? "The sheet's own total — sums leave it out" : kind === "section" ? "A section label" : undefined}>
                  <td class="rn mono">{rowNo}</td>
                  {#each showCols as { i } (i)}
                    {@const hasCite = !!row.citations?.some((c) => c.column === cols[i])}
                    <td class:num={numeric.has(i)} class:sel={T.cell?.[0] === row.ri && T.cell?.[1] === i} class:cited={hasCite}>
                      <button type="button" disabled={!hasCite} onclick={() => (T.cell = [row.ri, i])} title={hasCite ? "Show where this came from" : "Computed — no single source cell"}>{cellText(row.values[i])}</button>
                    </td>
                  {/each}
                </tr>
              {/each}
            </tbody>
          </table>
          {#if drawnCount < rows.length}
            <button type="button" class="btn btn--sm more" data-testid="table-show-more" onclick={() => (limit = drawnCount + TABLE_PAGE)}>Show {Math.min(TABLE_PAGE, rows.length - drawnCount)} more rows ({rows.length - drawnCount} not shown)</button>
          {/if}
        </div>
      {/if}
    </div>

    <footer class:open={!!cite}>
      {#if cite}
        <Icon name="quote" size={14} />
        <div class="ct">
          <b class="mono">{cite.raw}</b>
          <span>{docName(cite.doc_id)} · <b class="mono">{citationPlace(cite)}</b>{cite.page ? ` · page ${cite.page}` : ""}{typeof cite.char_start === "number" ? ` · chars ${cite.char_start}–${cite.char_end}` : " · this cell is in the table, not in the document's search text"}</span>
        </div>
        <button type="button" class="btn btn--sm btn--primary" disabled={typeof cite.char_start !== "number"} onclick={showInSource}>Show in the source <Icon name="arrow-right" size={12} /></button>
      {:else}
        <span class="faint">SQLite holds this table; every number in an answer about it is computed there and cites its cells.{#if t.totals} Rows shaded as totals are the sheet's own and are left out of sums.{/if}{#if t.truncated} This table was cut at the cell budget — sums over it are incomplete.{/if}</span>
        <code class="sql mono">{r?.sql ?? ""}</code>
      {/if}
    </footer>
  </div>
{/if}

<style>
  .scrim {
    position: fixed;
    inset: 0;
    background: var(--bg-scrim);
    z-index: 80;
  }
  .tv {
    position: fixed;
    top: 50%;
    left: 50%;
    transform: translate(-50%, -50%);
    width: min(1120px, calc(100vw - 128px));
    max-height: calc(100vh - 96px);
    z-index: 81;
    display: grid;
    grid-template-rows: auto minmax(0, 1fr) auto;
    background: var(--bg-1);
    border: 1px solid var(--line-strong);
    border-radius: calc(16px * var(--radius-scale));
    box-shadow: var(--shadow-3);
    overflow: hidden;
    animation: pop-in-center var(--dur-4) var(--ease-spring) both;
  }
  header {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 14px 16px;
    border-bottom: 1px solid var(--line);
  }
  .ic {
    width: 32px;
    height: 32px;
    border-radius: calc(9px * var(--radius-scale));
    display: grid;
    place-items: center;
    background: var(--accent-soft);
    color: var(--accent);
  }
  .ht {
    display: grid;
    gap: 2px;
    min-width: 0;
    flex: 1;
  }
  h2 {
    margin: 0;
    font-size: var(--fs-15);
    font-weight: 600;
  }
  .meta {
    display: flex;
    gap: 6px;
    align-items: center;
    font-size: var(--fs-12);
    color: var(--text-2);
    flex-wrap: wrap;
  }
  .doclink {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    border: 0;
    background: none;
    padding: 0;
    color: var(--text-1);
    font: inherit;
    cursor: pointer;
  }
  .doclink:hover {
    color: var(--accent);
  }
  .hint {
    font-size: var(--fs-12);
  }
  .body {
    min-height: 0;
    overflow: auto;
  }
  .sk {
    display: grid;
    gap: 10px;
    padding: 20px;
  }
  .err {
    padding: 20px;
    color: var(--danger);
    display: flex;
    gap: 8px;
    align-items: center;
  }
  .grid-wrap {
    min-width: 100%;
  }
  table {
    border-collapse: separate;
    border-spacing: 0;
    width: 100%;
    font-size: var(--fs-13);
  }
  th {
    position: sticky;
    top: 0;
    z-index: 1;
    background: var(--bg-2);
    border-bottom: 1px solid var(--line-strong);
    text-align: left;
    padding: 0;
    font-weight: 500;
    white-space: nowrap;
  }
  th button {
    width: 100%;
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 9px 12px;
    border: 0;
    background: none;
    color: var(--text-1);
    font: inherit;
    cursor: pointer;
    text-align: inherit;
  }
  th.num button {
    justify-content: flex-end;
  }
  th button:hover {
    color: var(--text-0);
  }
  .unit {
    font-size: 10px;
    color: var(--text-2);
    font-family: var(--font-mono);
  }
  .sort {
    color: var(--text-3);
    font-size: 11px;
  }
  .sort.on {
    color: var(--accent);
  }
  td {
    padding: 0;
    border-bottom: 1px solid var(--line);
    white-space: nowrap;
  }
  td button {
    width: 100%;
    padding: 8px 12px;
    border: 0;
    background: none;
    color: var(--text-0);
    font: inherit;
    text-align: inherit;
    cursor: pointer;
    border-radius: 0;
  }
  td button:disabled {
    cursor: default;
    color: var(--text-1);
  }
  td.num button {
    text-align: right;
    font-variant-numeric: tabular-nums;
  }
  td.cited button:hover {
    background: var(--evidence-softer);
  }
  td.sel button {
    background: var(--evidence-soft);
    box-shadow: inset 0 0 0 1px var(--evidence-line);
    color: var(--evidence-text);
  }
  .rn {
    width: 44px;
    color: var(--text-3);
    font-size: var(--fs-11);
    text-align: right;
    padding: 0 10px 0 0;
  }
  th.rn {
    padding: 9px 10px 9px 0;
  }
  tr:hover td {
    background: var(--bg-2);
  }
  tr.total td {
    font-weight: 600;
    background: var(--bg-2);
  }
  tr.section td {
    color: var(--text-2);
    font-style: italic;
  }
  tr.focus td {
    background: var(--accent-softer);
  }
  tr.focus td.rn {
    color: var(--accent);
    box-shadow: inset 2px 0 0 var(--accent);
  }
  footer {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 12px 16px;
    border-top: 1px solid var(--line);
    font-size: var(--fs-12);
    min-height: 56px;
  }
  footer.open {
    background: var(--evidence-softer);
    color: var(--evidence);
  }
  .ct {
    display: grid;
    gap: 2px;
    flex: 1;
    min-width: 0;
  }
  .ct b {
    color: var(--text-0);
    font-size: var(--fs-13);
  }
  .ct span {
    color: var(--text-1);
  }
  .sql {
    margin-left: auto;
    font-size: var(--fs-11);
    color: var(--text-2);
    background: var(--bg-2);
    border: 1px solid var(--line);
    padding: 4px 8px;
    border-radius: calc(6px * var(--radius-scale));
    max-width: 50%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
</style>
