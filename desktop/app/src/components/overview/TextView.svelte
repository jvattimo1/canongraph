<script lang="ts">
  // cg324 — a written section, drawn. Headings, paragraphs, lists, one table. Every word is text (no raw markup); a
  // citation is a button that opens the document it cites; a citation to a document that was forgotten is gone and
  // says so, the words stay.
  import type { Cite, Run, TextDoc } from "../../lib/workspace";
  import { ui } from "../../lib/stores/ui.svelte";
  import { library } from "../../lib/stores/library.svelte";

  let { doc }: { doc: TextDoc } = $props();

  function open(c: Cite) {
    ui.go("library", c.doc_id);
    void library.openDetail(c.doc_id, c.start ?? undefined, c.end ?? undefined);
  }
  const label = (c: Cite) => `Open the source: ${c.name ?? c.doc_id}${c.locator ? `, ${c.locator}` : ""}${c.changed ? " (this document changed since)" : ""}`;
</script>

{#snippet runs(rs: Run[])}
  {#each rs as r, i (i)}
    {#if r.cite}<button type="button" class="cite" class:b={r.b} class:i={r.i} class:changed={r.cite.changed} title={label(r.cite)} aria-label={label(r.cite)} onclick={() => open(r.cite!)} data-testid="cite">{r.text}</button>{:else}<span class:b={r.b} class:i={r.i}>{r.text}</span>{/if}{#if r.gap}<span class="gap" data-testid="cite-gap" title="The document cited here was removed from this project. Your words are kept.">[source removed]</span>{/if}
  {/each}
{/snippet}

<div class="doc" data-testid="text-view">
  {#each doc.blocks as e, k (k)}
    {#if e.t === "h"}
      <h3>{e.text}</h3>
    {:else if e.t === "p"}
      <p>{@render runs(e.runs)}</p>
    {:else if e.t === "ul"}
      <ul>{#each e.items as it, j (j)}<li>{@render runs(it)}</li>{/each}</ul>
    {:else if e.t === "ol"}
      <ol>{#each e.items as it, j (j)}<li>{@render runs(it)}</li>{/each}</ol>
    {:else if e.t === "table"}
      <div class="tw"><table>
        <thead><tr>{#each e.head as h, j (j)}<th scope="col">{h}</th>{/each}</tr></thead>
        <tbody>{#each e.rows as row, r (r)}<tr>{#each row as cell, j (j)}<td>{@render runs(cell)}</td>{/each}</tr>{/each}</tbody>
      </table></div>
    {/if}
  {/each}
</div>

<style>
  .doc { display: grid; gap: 8px; min-width: 0; font-size: var(--fs-13); line-height: 1.55; color: var(--text-0); overflow-wrap: anywhere; }
  h3 { margin: 6px 0 0; font-size: var(--fs-15); font-weight: 600; }
  p { margin: 0; }
  ul, ol { margin: 0; padding-left: 22px; display: grid; gap: 3px; }
  ul { list-style: disc; }
  ol { list-style: decimal; }
  .b { font-weight: 600; }
  .i { font-style: italic; }
  .cite { border: 0; background: var(--evidence-softer); color: var(--evidence-text); border-radius: var(--r-small); padding: 0 3px; font: inherit; cursor: pointer; text-align: left; }
  .cite:hover { background: var(--evidence-soft); }
  .cite:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 1px; }
  .cite.changed { box-shadow: inset 0 -2px 0 var(--warn); }
  .gap { margin-left: 4px; font-size: var(--fs-12); color: var(--text-2); font-style: italic; }
  .tw { overflow-x: auto; }
  table { border-collapse: collapse; min-width: 50%; }
  th, td { border: 1px solid var(--line); padding: 5px 9px; text-align: left; vertical-align: top; }
  th { background: var(--bg-2); font-weight: 600; font-size: var(--fs-12); }
</style>
