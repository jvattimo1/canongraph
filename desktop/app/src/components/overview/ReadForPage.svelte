<script lang="ts">
  // cg242 — "What was read for this page": one closed line under Key documents that opens a table: per
  // document its kind, what was read ("6 of 6 sheets · 212 of 240 answered rows"), the facts it gave by
  // section and, for a document that fed nothing, the reason. Names and phrases are text, never markup.
  import { docShort, factsLine, readLine, type ReadForPage } from "../../lib/overview";
  import { ui } from "../../lib/stores/ui.svelte";
  import { library } from "../../lib/stores/library.svelte";
  let { read }: { read: ReadForPage } = $props();
  function open(id: string) {
    ui.go("library", id);
    void library.openDetail(id);
  }
</script>

<details class="read" data-testid="read-for-page">
  <summary data-testid="read-for-page-line">{readLine(read)}</summary>
  <table>
    <thead><tr><th>Document</th><th>Kind</th><th>What was read</th><th>Facts found</th></tr></thead>
    <tbody>
      {#each read.rows as r, ki (r.doc_id + "#" + ki)}
        <tr data-testid="read-row">
          <td><button type="button" class="nm" title={r.name} onclick={() => open(r.doc_id)}>{docShort(r.name)}</button></td>
          <td>{r.kind_label}</td>
          <td>{r.read || "-"}</td>
          <td>{#if r.n_facts}{factsLine(r.facts)}{:else}<span class="why" data-testid="read-reason">{r.reason ?? "nothing stated"}</span>{/if}</td>
        </tr>
      {/each}
    </tbody>
  </table>
  {#if read.more > 0}<p class="more">{read.more} more documents not listed</p>{/if}
</details>

<style>
  .read { margin-top: 8px; font-size: var(--fs-12); color: var(--text-1); }
  summary { cursor: pointer; color: var(--text-2); }
  summary:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
  table { border-collapse: collapse; margin-top: 6px; width: 100%; }
  th, td { text-align: left; padding: 3px 8px 3px 0; vertical-align: top; overflow-wrap: anywhere; }
  th { color: var(--text-2); font-weight: 500; }
  .why { color: var(--text-2); font-style: italic; }
  .more { margin: 6px 0 0; color: var(--text-2); }
  .nm { all: unset; cursor: pointer; color: var(--text-0); }
  .nm:hover { color: var(--accent); }
  .nm:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
</style>
