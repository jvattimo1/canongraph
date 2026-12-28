<script lang="ts">
  // cg171 — one table of the Overview. The first column is the row's name; numbers are right-aligned
  // on tabular figures with each row's decimals made equal, so they line up on the point; every
  // value is a button for its source; a cell two key documents state differently shows both values,
  // each with its document; a fact the documents do not state says so in words.
  import SourceChip from "./SourceChip.svelte";
  import FactButton from "./FactButton.svelte";
  import WrongRow from "./WrongRow.svelte";
  import { docShort, NOT_STATED, NOT_STATED_SHORT, ONE_SOURCE_WORDS, STILL_READING, type RowWrong, type TableCell, type TableModel } from "../../lib/overview";

  let { model, building = false, labelKey = "", canOpen, onopen, wrong }: { model: TableModel; building?: boolean; labelKey?: string; canOpen?: (rowId: string) => boolean; onopen?: (rowId: string) => void; wrong?: RowWrong } = $props();
  const rows = $derived(wrong?.only ? model.rows.filter((r) => wrong.marks[r.id]?.one_source) : model.rows);
  const first = $derived(model.columns[0]?.key);
  const rowName = (r: { cells: Record<string, TableCell> }) => {
    const c = r.cells[first];
    return c?.kind === "text" ? c.text : "";
  };
</script>

<div class="wrap" data-testid="data-table">
  <table>
    <caption class="sr">{model.label}</caption>
    {#if model.columns.some((c) => c.width)}<colgroup>{#each model.columns as c (c.key)}<col style={c.width ? `width:${c.width}` : ""} />{/each}</colgroup>{/if}
    <thead>
      <tr>
        {#each model.columns as c (c.key)}<th scope="col" class:r={c.align === "right"}>{c.label}{#if c.sub}<span class="sub">{c.sub}</span>{/if}</th>{/each}
      </tr>
    </thead>
    <tbody>
      {#each rows as r, i (r.id)}
        {#if r.group && r.group !== rows[i - 1]?.group}
          <tr class="grp"><th scope="rowgroup" colspan={model.columns.length}>{r.group}</th></tr>
        {/if}
        <tr data-row={r.id}>
          {#each model.columns as c, ci (c.key)}
            {@const cell = r.cells[c.key]}
            {#if ci === 0}
              <th scope="row" class="name">{#if onopen && canOpen?.(r.id)}<button type="button" class="open" data-testid="open-page" onclick={() => onopen?.(r.id)}>{cell?.kind === "text" ? cell.text : ""}</button>{:else}{cell?.kind === "text" ? cell.text : ""}{/if}{#if r.note}<span class="sub" data-testid="row-note">{r.note}</span>{/if}
                {#if wrong?.marks[r.id]?.earlier}<span class="sub" data-testid="row-earlier">{wrong.marks[r.id].earlier}</span>{/if}
                {#if wrong?.marks[r.id]?.one_source}<span class="sub" data-testid="row-one-source">{ONE_SOURCE_WORDS(wrong.marks[r.id].one_source?.document ?? "")}</span>{/if}
                {#if wrong}<WrongRow table={wrong.table} rowId={r.id} name={rowName(r)} editing={wrong.editing} onpreview={(re, n) => wrong.onpreview(r.id, re, n)} onconfirm={(re, n, ex) => wrong.onconfirm(r.id, re, n, ex)} />{/if}</th>
            {:else}
              <td class:r={c.align === "right"} class:n={cell?.kind === "fact" || cell?.kind === "bar"}>
                {#if !cell}
                  <!-- nothing -->
                {:else if cell.kind === "text"}
                  {#if cell.text}<span class:strong={cell.strong} class:ns={cell.title === NOT_STATED} title={cell.title}>{cell.text}{#if cell.title === NOT_STATED}<span class="sr"> in the key documents</span>{/if}</span>{/if}
                {:else if cell.kind === "fact"}
                  {#if cell.missing || !cell.fact}
                    <span class="ns" title={building ? STILL_READING : NOT_STATED}>{building ? STILL_READING : NOT_STATED_SHORT}<span class="sr">{building ? "" : " in the key documents"}</span></span>
                  {:else if cell.also.length}
                    <span class="two" data-testid="two-values">
                      <span class="ln"><FactButton fact={cell.fact} text={cell.text ?? undefined} name="{rowName(r)} {c.label}" /><span class="dn" title={cell.fact.source.document}>{docShort(cell.fact.source.document)}, {cell.fact.source.where ?? ""}</span></span>
                      {#each cell.also as a, ki (a.alt.value + a.alt.source.doc_id + "#" + ki)}
                        <span class="ln alt"><FactButton fact={cell.fact} alt={a.alt} text={a.text} size="line" name="{rowName(r)} {c.label}, other document" /><span class="dn" title={a.alt.source.document}>{docShort(a.alt.source.document)}, {a.alt.source.where ?? ""}</span></span>
                      {/each}
                      <span class="note">Two documents differ</span>
                    </span>
                  {:else}
                    <FactButton fact={cell.fact} text={cell.text ?? undefined} name="{rowName(r)} {c.label}" />{#if cell.differs}<span class="df" data-testid="differs" title={cell.differs} role="img" aria-label={cell.differs}>&#8800;</span>{/if}{#if cell.computed}<span class="df" data-testid="computed" title={cell.computed} role="img" aria-label={cell.computed}>=</span>{/if}{#if cell.filled}<span class="df" data-testid="filled" title="From another table, not from the statement (its source names the document)" role="img" aria-label="From another table, not from the statement">+</span>{/if}{#if cell.mark}<span class="df mk" data-testid="cell-mark">{cell.mark}</span>{/if}{#if cell.star}<span class="df" data-testid="cell-star" title={cell.starNote ?? undefined}>*</span>{/if}{#if cell.yoy}<span class="yoy" data-testid="yoy" title="Worked out by CanonGraph from the two years; no document states it{cell.yoyNote ? ` (${cell.yoyNote})` : ''}">{cell.yoy}{#if cell.yoyNote}<span class="yb"> {cell.yoyNote}</span>{/if}</span>{/if}
                  {/if}
                {:else if cell.kind === "bar"}
                  {#if cell.fact}
                    <span class="barcell"><span class="bn"><FactButton fact={cell.fact} text={cell.text ?? undefined} name={rowName(r)} />{#if cell.fact.unit === "%"}<span class="u">%</span>{/if}</span><span class="track" aria-hidden="true"><span class="fill" style="width:{Math.max(2, cell.pct ?? 0)}%"></span></span></span>
                  {:else}
                    <span class="ns" title={building ? STILL_READING : NOT_STATED}>{building ? STILL_READING : NOT_STATED_SHORT}<span class="sr"> in the key documents</span></span>
                  {/if}
                {:else if cell.kind === "source"}
                  <SourceChip source={cell.source} />
                {:else if cell.kind === "sources"}
                  <span class="chips">
                    {#each cell.items as a, ki (a.label + "#" + ki)}
                      {#if a.source}<SourceChip source={a.source} label={a.label} />{:else}<span class="call" title="Said on a call">{a.label}</span>{/if}
                    {/each}
                  </span>
                {/if}
              </td>
            {/if}
          {/each}
        </tr>
      {/each}
    </tbody>
  </table>
  {#if wrong?.only && !rows.length}<p class="foot" data-testid="none-one-source">No row here rests on one source.</p>{/if}
  {#if model.footer}<p class="foot" data-testid="table-footer">{model.footer}</p>{/if}
</div>

<style>
  .open { border: 0; background: transparent; padding: 0; font: inherit; color: var(--evidence-text); cursor: pointer; text-align: left; }
  .open:hover { text-decoration: underline; }
  .open:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
  .wrap { overflow: auto; max-height: min(70vh, 40rem); /* cg204: a long table scrolls, it is never cut */ border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); }
  table { border-collapse: collapse; width: 100%; font-size: var(--fs-13); }
  th, td { padding: 9px 14px; text-align: left; border-bottom: 1px solid var(--line); vertical-align: top; overflow-wrap: anywhere; }
  thead th { position: sticky; top: 0; z-index: 1; font-size: var(--fs-12); color: var(--text-1); font-weight: 600; background: var(--bg-2); white-space: nowrap; }
  tbody tr:last-child > * { border-bottom: 0; }
  th.name { font-weight: 600; color: var(--text-0); }
  .grp th { padding: 6px 14px; background: var(--bg-2); font-size: var(--fs-11); font-weight: 650; letter-spacing: 0.08em; text-transform: uppercase; color: var(--text-1); }
  .r { text-align: right; font-variant-numeric: tabular-nums; }
  th .sub { display: block; font-weight: 400; font-size: var(--fs-11); color: var(--text-2); white-space: normal; }
  .yoy { display: block; font-size: var(--fs-11); font-weight: 400; color: var(--text-2); font-variant-numeric: tabular-nums; }
  .yb { font-size: var(--fs-11); }
  .df { margin-left: 4px; font-size: var(--fs-11); color: var(--text-2); cursor: help; }
  .mk { cursor: default; font-style: italic; }
  .foot { margin: 0; padding: 8px 14px; font-size: var(--fs-12); color: var(--text-2); border-top: 1px solid var(--line); background: var(--bg-2); }
  td.r :global(.fv) { justify-content: flex-end; }
  .strong { font-weight: 600; color: var(--text-0); }
  .ns { color: var(--text-2); font-style: italic; font-size: var(--fs-12); white-space: nowrap; }
  .two { display: inline-grid; gap: 2px; justify-items: end; }
  td:not(.r) .two { justify-items: start; }
  .ln { display: inline-flex; flex-wrap: wrap; align-items: baseline; justify-content: flex-end; gap: 0 8px; max-width: 100%; }
  .alt { color: var(--text-1); }
  .dn { font-size: var(--fs-11); color: var(--text-2); white-space: normal; overflow-wrap: anywhere; max-width: 100%; }
  .note { font-size: var(--fs-11); color: var(--text-2); }
  .barcell { display: grid; grid-template-columns: 64px minmax(60px, 1fr); align-items: center; gap: 10px; min-width: 160px; }
  .bn { display: inline-flex; align-items: baseline; justify-content: flex-end; gap: 2px; font-variant-numeric: tabular-nums; }
  .u { font-size: var(--fs-12); color: var(--text-1); }
  .track { display: block; height: 8px; border-radius: 4px; background: var(--bg-3); overflow: hidden; }
  .fill { display: block; height: 100%; border-radius: 4px; background: var(--accent); }
  .chips { display: flex; flex-wrap: wrap; gap: 4px; }
  .call { font-size: var(--fs-12); color: var(--text-1); padding: 2px 7px; border: 1px dashed var(--line-strong); border-radius: var(--r-small); white-space: nowrap; }
  td:last-child { max-width: 300px; }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
</style>
