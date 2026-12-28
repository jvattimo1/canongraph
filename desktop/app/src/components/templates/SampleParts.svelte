<script lang="ts">
  // Templates, step 3: what the open project has for each part of the sample. A quick look for
  // matching words, said as such; every part can be left out. Engine text is only shown as text.
  import { makeStore as M } from "../../lib/stores/make.svelte";
  import { ui } from "../../lib/stores/ui.svelte";
  import { library } from "../../lib/stores/library.svelte";
  import { groupParts, lookSummary, type SamplePart } from "../../lib/templates";
  import { plural } from "../../lib/format";

  const FIRST = 8;
  const g = $derived(groupParts(M.look?.parts ?? []));
  const groups = $derived(
    [
      { id: "found", title: "Found passages to use", note: "", rows: g.found },
      { id: "none", title: "Nothing found yet", note: "Add documents on these, leave them out, or let your AI app say what is missing.", rows: g.none },
      { id: "skipped", title: "Not looked up", note: "Their names do not say what to look for, such as a cover or a date. Your AI app works them out from the sample.", rows: g.skipped },
      { id: "later", title: "Not looked up yet", note: "", rows: g.later },
    ].filter((x) => x.rows.length),
  );
  let all = $state<Record<string, boolean>>({});
  $effect(() => {
    void M.sample;
    all = {};
  });

  function openDoc(p: SamplePart) {
    if (!p.doc) return;
    ui.go("library", p.doc.doc_id);
    void library.openDetail(p.doc.doc_id);
  }
</script>

{#if M.look}
  {#if M.look.empty}
    <p class="say" data-testid="look-empty">This project has no documents yet, so there is nothing to fill the sample with. Add documents first, or choose another project.</p>
  {:else if lookSummary(M.look)}
    <p class="say" data-testid="look-summary"><b>{lookSummary(M.look)}</b> This is a quick look for matching words. Your AI app reads the documents and decides what fits.</p>
  {/if}
  {#if M.look.parts.length}<p class="faint small">Untick a part to leave it out.</p>{/if}

  {#each groups as gr (gr.id)}
    <section class="group" aria-label={gr.title} data-testid="group-{gr.id}">
      <h3>{gr.title} <span class="faint num">{gr.rows.length}</span></h3>
      {#if gr.note}<p class="faint small">{gr.note}</p>{/if}
      <ul>
        {#each all[gr.id] ? gr.rows : gr.rows.slice(0, FIRST) as p (p.id)}
          {@const on = !M.leftOut.has(p.id)}
          <li class:off={!on}>
            <label>
              <input type="checkbox" checked={on} onchange={(e) => M.setIncluded(p.id, e.currentTarget.checked)} />
              <span class="what"><span class="name">{p.label}</span>{#if p.place}<span class="faint small">{p.place}</span>{/if}</span>
            </label>
            {#if p.doc}
              <button type="button" class="doc" title="Open {p.doc.name}" onclick={() => openDoc(p)}>{p.doc.name}{#if p.doc.place}<span class="faint">{" · "}{p.doc.place}</span>{/if}</button>
            {/if}
          </li>
        {/each}
      </ul>
      {#if gr.rows.length > FIRST}
        <button type="button" class="link" aria-expanded={!!all[gr.id]} onclick={() => (all[gr.id] = !all[gr.id])}>{all[gr.id] ? "Show fewer" : `Show all ${gr.rows.length}`}</button>
      {/if}
    </section>
  {/each}
  {#if !M.look.parts.length}
    <p class="say">CanonGraph could not tell this sample's parts apart. Your AI app reads the whole file.</p>
  {/if}
  {#if M.look.more}
    <p class="faint small">The sample has {plural(M.look.more, "more part")} not listed here. Your AI app sees all of them.</p>
  {/if}
{/if}

<style>
  .say { margin: 0; font-size: var(--fs-13); line-height: 1.55; color: var(--text-1); max-width: 68ch; }
  .say b { color: var(--text-0); font-weight: 600; }
  .small { margin: 0; font-size: var(--fs-12); line-height: 1.5; }
  .group { display: grid; gap: 4px; padding-top: 12px; border-top: 1px solid var(--line); min-width: 0; }
  h3 { margin: 0; font-size: var(--fs-13); font-weight: 600; color: var(--text-0); }
  h3 .num { font-weight: 400; margin-left: 4px; }
  ul { list-style: none; margin: 4px 0 0; padding: 0; display: grid; gap: 1px; }
  li { display: grid; grid-template-columns: minmax(0, 1.1fr) minmax(0, 1fr); gap: 4px 16px; align-items: center; min-height: 30px; }
  li.off .name, li.off .doc { color: var(--text-2); text-decoration: line-through; }
  label { display: flex; gap: 10px; align-items: baseline; min-width: 0; padding: 4px 0; cursor: pointer; }
  input { flex: none; margin: 0; accent-color: var(--accent); position: relative; top: 2px; }
  .what { display: flex; flex-wrap: wrap; gap: 0 8px; align-items: baseline; min-width: 0; }
  .name { font-size: var(--fs-13); color: var(--text-0); overflow-wrap: anywhere; }
  .doc { min-width: 0; text-align: left; font-size: var(--fs-12); color: var(--text-1); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; padding: 4px 0; }
  .doc:hover { color: var(--accent); text-decoration: underline; text-underline-offset: 2px; }
  .link { justify-self: start; padding: 2px 0; font-size: var(--fs-12); color: var(--accent); text-decoration: underline dotted; text-underline-offset: 2px; }
  @media (max-width: 860px) {
    li { grid-template-columns: 1fr; gap: 0; padding: 4px 0; }
    .doc { padding: 0 0 4px 23px; }
  }
</style>
