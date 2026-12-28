<script lang="ts">
  // cg324 — "Add a citation": search this project's documents, pick a passage, and the words of that passage become the
  // quote (cut it shorter if you like). The engine checks the quote is in the document when the section is saved.
  import Icon from "../Icon.svelte";
  import { api } from "../../lib/api";
  import { baseName } from "../../lib/format";
  import { errorMessage } from "../../lib/errors";
  import { citeFromPassage, QUOTE_MAX } from "../../lib/citePick";
  import type { Passage } from "../../lib/types";
  import type { Cite } from "../../lib/workspace";

  let { onpick, onclose }: { onpick: (c: Cite) => void; onclose: () => void } = $props();
  let q = $state("");
  let rows = $state<Passage[] | null>(null);
  let busy = $state(false);
  let err = $state<string | null>(null);
  let picked = $state<Passage | null>(null);
  let quote = $state("");
  let locator = $state("");

  async function find(e?: Event) {
    e?.preventDefault();
    if (!q.trim()) return;
    busy = true;
    err = null;
    picked = null;
    try {
      rows = (await api.search(q.trim(), 8)).passages.filter((p) => p.doc_id);
    } catch (x) {
      err = errorMessage(x);
      rows = null;
    } finally {
      busy = false;
    }
  }
  function choose(p: Passage) {
    picked = p;
    const c = citeFromPassage(p);
    quote = c.quote ?? "";
    locator = c.locator ?? "";
  }
  function add() {
    if (!picked?.doc_id) return;
    const c: Cite = { doc_id: picked.doc_id, ...(locator.trim() ? { locator: locator.trim() } : {}), ...(quote.trim() ? { quote: quote.trim().slice(0, QUOTE_MAX) } : {}) };
    onpick(c);
  }
</script>

<section class="cp" aria-label="Add a citation" data-testid="cite-picker">
  <form class="find" onsubmit={find}>
    <label class="sr" for="cp-q">Search your documents</label>
    <input id="cp-q" type="text" bind:value={q} placeholder="Search your documents for the passage" data-testid="cite-search" />
    <button type="submit" class="btn btn--sm" disabled={busy || !q.trim()}><Icon name="search" size={13} />Search</button>
    <button type="button" class="btn btn--sm btn--ghost" onclick={onclose}>Close</button>
  </form>
  {#if err}<p class="err" role="alert">{err}</p>{/if}
  {#if rows && !picked}
    {#if !rows.length}<p class="faint">Nothing found. Try other words.</p>
    {:else}
      <ul class="rs">
        {#each rows as p, i (i)}
          <li><button type="button" class="r" onclick={() => choose(p)} data-testid="cite-result"><b>{baseName(String(p.source ?? p.doc_id))}</b><span>{p.text.replace(/\s+/g, " ").slice(0, 200)}</span></button></li>
        {/each}
      </ul>
    {/if}
  {/if}
  {#if picked}
    <div class="pk">
      <p class="faint">From <b>{baseName(String(picked.source ?? picked.doc_id))}</b></p>
      <label>The words you are citing<textarea rows="3" bind:value={quote} maxlength={QUOTE_MAX} data-testid="cite-quote"></textarea></label>
      <label>Where in the document (optional)<input type="text" bind:value={locator} maxlength="120" placeholder="Page 4, Customers" /></label>
      <div class="bt"><button type="button" class="btn btn--sm btn--primary" onclick={add} data-testid="cite-add">Add the citation</button><button type="button" class="btn btn--sm btn--ghost" onclick={() => (picked = null)}>Pick another</button></div>
    </div>
  {/if}
</section>

<style>
  .cp { display: grid; gap: 8px; padding: 10px 12px; border: 1px solid var(--line-strong); border-radius: var(--r-panel); background: var(--bg-1); }
  .find { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
  .find input { flex: 1 1 220px; }
  input, textarea { padding: 6px 9px; border: 1px solid var(--line-strong); border-radius: var(--r-control); background: var(--bg-1); color: var(--text-0); font: inherit; font-size: var(--fs-13); box-sizing: border-box; width: 100%; }
  label { display: grid; gap: 3px; font-size: var(--fs-12); color: var(--text-1); }
  .rs { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; max-height: 240px; overflow: auto; }
  .r { display: grid; gap: 2px; width: 100%; text-align: left; padding: 7px 9px; border: 1px solid var(--line); border-radius: var(--r-control); background: var(--bg-0); color: var(--text-1); font: inherit; font-size: var(--fs-12); cursor: pointer; }
  .r:hover { border-color: var(--line-hover); }
  .r:focus-visible { outline: 2px solid var(--accent-ring); }
  .r b { color: var(--text-0); font-weight: 600; }
  .pk { display: grid; gap: 8px; }
  .bt { display: flex; gap: 6px; }
  .err { margin: 0; font-size: var(--fs-12); color: var(--danger); }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
</style>
