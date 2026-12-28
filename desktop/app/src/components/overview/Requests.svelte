<script lang="ts">
  // cg320 — the Requests tab: the project's request list(s) kept live. A header line (counts, as of), a filter by
  // status and by category, the table (reference, request, status, response in short, documents), what changed since
  // the previous version of the list, and "Copy outstanding as a follow-up" (plain text, no model, nothing sent).
  // A row opens the list at its row; a document opens the document. All text is set as text, never as markup.
  import Icon from "../Icon.svelte";
  import { ui } from "../../lib/stores/ui.svelte";
  import { library } from "../../lib/stores/library.svelte";
  import { memory } from "../../lib/stores/memory.svelte";
  import { changeGroups, changeLine, copiedNote, docsLine, filterRows, followUpText, hasChanges, headerLine, requestsApi, ROWS_SHOWN, shortResponse, STATUS_LABEL, statusChoices, type RequestFilter, type RequestRow, type RequestsView } from "../../lib/requests";

  import { untrack } from "svelte";

  let { view: initial }: { view: RequestsView } = $props();
  // the Overview's copy is what is drawn first; the tab asks the engine for its own read when it opens (and when the
  // Overview's copy changes) so a document that has just arrived shows at once. A failed read keeps what is shown.
  let fresh = $state<RequestsView | null>(null);
  let freshFor: string | null = null;
  const view = $derived(fresh ?? initial);
  $effect(() => {
    void initial.counts.total;
    void initial.rows.length;
    const project = memory.active; // s2: another project's own read is never shown under this one
    let alive = true;
    untrack(() => {
      if (freshFor !== project) {
        fresh = null;
        freshFor = project;
      }
      requestsApi.get().then((v) => { if (alive && v && Array.isArray(v.rows)) fresh = { ...initial, ...v }; }, () => {});
    });
    return () => { alive = false; };
  });
  let status = $state<RequestFilter>("all");
  let category = $state<string>("all");
  let note = $state("");

  const choices = $derived(statusChoices(view.rows, category));
  const shown = $derived(filterRows(view.rows, status, category));
  const outstanding = $derived(filterRows(view.rows, "outstanding", category).length);
  let showAll = $state(false);
  const drawn = $derived(showAll ? shown : shown.slice(0, ROWS_SHOWN));

  function openList(r: RequestRow) {
    ui.go("library", r.doc_id);
    void library.openDetail(r.doc_id, r.char_start ?? undefined, r.char_end ?? undefined);
  }
  function openDoc(id: string) {
    ui.go("library", id);
    void library.openDetail(id);
  }
  async function copy() {
    try {
      await navigator.clipboard.writeText(followUpText(view, new Date(), category));
      note = copiedNote(view, category);
    } catch {
      note = "The clipboard refused. Nothing was copied.";
    }
  }
</script>

<div class="rq" data-testid="requests">
  <p class="head" data-testid="requests-header">{headerLine(view)}</p>

  <div class="bar">
    <div class="seg" role="group" aria-label="Filter by status">
      {#each choices as c (c.key)}
        <button type="button" class="chip" aria-pressed={status === c.key} data-testid="requests-status-{c.key}" onclick={() => (status = c.key)}>{c.label} <span class="n">{c.count}</span></button>
      {/each}
    </div>
    {#if view.categories.length > 1}
      <label class="cat">
        <span class="faint">Category</span>
        <select bind:value={category} data-testid="requests-category">
          <option value="all">All categories</option>
          {#each view.categories as c, ki (c + "#" + ki)}<option value={c}>{c}</option>{/each}
        </select>
      </label>
    {/if}
    <button type="button" class="btn btn--sm" disabled={!outstanding} onclick={() => void copy()} data-testid="requests-copy"><Icon name="copy" size={13} />Copy outstanding{category === "all" ? "" : ` in ${category || "Other"}`} as a follow-up</button>
  </div>
  <p class="note faint" role="status" data-testid="requests-copied">{note}</p>

  {#if shown.length === 0}
    <p class="faint" data-testid="requests-none">No request matches this filter.</p>
  {:else}
    <div class="wrap">
      <table class="tbl" data-testid="requests-table">
        <thead>
          <tr><th scope="col">Ref</th><th scope="col">Request</th><th scope="col">Status</th><th scope="col">Response</th><th scope="col">Documents</th></tr>
        </thead>
        <tbody>
          {#each drawn as r (r.id)}
            <tr data-testid="request-row" data-status={r.status}>
              <td class="ref"><button type="button" class="lnk" title="Open {r.list} at this row" aria-label="Open {r.list} at row {r.row}" onclick={() => openList(r)}>{r.ref || "Open"}</button></td>
              <td class="req">{r.request}</td>
              <td><div class="st"><span class="badge" data-status={r.status}>{STATUS_LABEL[r.status]}</span>{#if r.note}<span class="why faint" data-testid="request-note">{r.note}</span>{/if}</div></td>
              <td class="resp faint" title={r.response}>{shortResponse(r.response)}</td>
              <td>
                <div class="docs">
                  {#each r.docs as d, ki (d.doc_id + "#" + ki)}<button type="button" class="lnk" title={d.why} data-testid="request-doc" onclick={() => openDoc(d.doc_id)}>{d.name}</button>{/each}
                  {#if r.docs_more}<span class="faint">and {r.docs_more} more</span>{/if}
                </div>
              </td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
    {#if drawn.length < shown.length}
      <p class="faint" data-testid="requests-more">Showing {drawn.length.toLocaleString("en-US")} of {shown.length.toLocaleString("en-US")}. <button type="button" class="lnk" onclick={() => (showAll = true)}>Show all {shown.length.toLocaleString("en-US")}</button></p>
    {/if}
  {/if}

  {#each view.changes.filter((c) => c.previous) as c, ki (c.doc_id + "#" + ki)}
    <section class="chg" data-testid="requests-changes">
      <h4>Changed since the previous version</h4>
      <p class="faint">{c.list} against {c.previous}: <span data-testid="requests-change-line">{changeLine(c)}</span></p>
      {#if hasChanges(c)}
        {#each changeGroups(c) as g, ki (g.kind + "#" + ki)}
          <h5>{g.label}</h5>
          <ul>
            {#each g.rows as x, i (g.kind + i)}
              <li data-testid="requests-change"><b>{x.ref}</b> {x.request}{#if x.before || x.after}<span class="faint"> {x.before ?? ""}{x.before && x.after ? " → " : ""}{x.after ?? ""}</span>{/if}</li>
            {/each}
          </ul>
        {/each}
      {/if}
    </section>
  {/each}
</div>

<style>
  .rq { display: grid; gap: 10px; }
  .head { margin: 0; font-size: var(--fs-13); color: var(--text-0); font-weight: 600; }
  .bar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; }
  .seg { display: flex; flex-wrap: wrap; gap: 4px; }
  .chip { all: unset; cursor: pointer; padding: 3px 9px; border: 1px solid var(--line); border-radius: 999px; font-size: var(--fs-12); color: var(--text-1); }
  .chip[aria-pressed="true"] { background: var(--accent); border-color: var(--accent); color: var(--bg-0); }
  .chip:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
  .n { opacity: 0.75; margin-left: 2px; }
  .cat { display: inline-flex; align-items: center; gap: 6px; font-size: var(--fs-12); }
  .note { margin: 0; min-height: 1em; font-size: var(--fs-12); }
  .wrap { overflow-x: auto; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); }
  .tbl { width: 100%; border-collapse: collapse; font-size: var(--fs-13); }
  th { text-align: left; padding: 7px 10px; font-size: var(--fs-11); letter-spacing: 0.06em; text-transform: uppercase; color: var(--text-2); border-bottom: 1px solid var(--line); }
  td { padding: 7px 10px; vertical-align: top; border-bottom: 1px solid var(--line); overflow-wrap: anywhere; }
  tr:last-child td { border-bottom: 0; }
  .ref { white-space: nowrap; }
  .req { min-width: 14em; color: var(--text-0); }
  .st { display: grid; gap: 2px; justify-items: start; }
  .why { font-size: var(--fs-12); }
  .badge { font-size: var(--fs-12); padding: 1px 7px; border-radius: 999px; border: 1px solid var(--line); color: var(--text-1); white-space: nowrap; }
  .badge[data-status="outstanding"] { border-color: var(--warn, var(--line)); color: var(--text-0); font-weight: 600; }
  .badge[data-status="received"] { border-color: var(--accent); color: var(--accent); }
  .resp { max-width: 24em; }
  .docs { display: grid; gap: 2px; justify-items: start; }
  .lnk { all: unset; cursor: pointer; color: var(--accent); max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .lnk:hover { text-decoration: underline; }
  .lnk:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
  .chg h4 { margin: 8px 0 2px; font-size: var(--fs-13); }
  .chg h5 { margin: 6px 0 2px; font-size: var(--fs-12); color: var(--text-2); }
  .chg p { margin: 0; font-size: var(--fs-12); }
  .chg ul { margin: 0; padding-left: 18px; font-size: var(--fs-13); }
  .chg li > span { margin-left: 0.5em; }
</style>
