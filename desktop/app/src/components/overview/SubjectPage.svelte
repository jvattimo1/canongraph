<script lang="ts">
  // cg255 — the page of one vendor, contract or system, in a side panel: facts with their source chips,
  // documents (a click opens the document), verbatim quotes with their place, what is yours, and the
  // questions asked before (a click opens that session in Activity). Empty sections are absent.
  // Everything is text: no HTML is built from a document, a question or a note.
  import SourceChip from "./SourceChip.svelte";
  import { clearPoll, pollTimeout } from "../../lib/visibleTimer";
  import { factGroups, KIND_LABEL, nextPollMs, pagesApi, placesWord, POLL_MAX_ATTEMPTS, sections, STATE_LABEL, type SubjectPage } from "../../lib/pages";
  import { sourceLabel } from "../../lib/overview";
  import { ui } from "../../lib/stores/ui.svelte";
  import { library } from "../../lib/stores/library.svelte";

  let { id, onclose, onopen }: { id: string; onclose: () => void; onopen?: (id: string) => void } = $props();
  let page = $state<SubjectPage | null>(null);
  let error = $state<string | null>(null);
  /** cg277: the first build of the pages is still running: there is no page to show yet. */
  let preparing = $state(false);

  // cg277: while the reply says "updating" (or the pages are being prepared) the page asks again, 3 s apart at first
  // and never more than 30 s apart, at most POLL_MAX_ATTEMPTS times; the words go when the build is done.
  $effect(() => {
    const want = id;
    page = null;
    error = null;
    preparing = false;
    let alive = true;
    let attempt = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const ask = () => {
      pagesApi.one(want).then(
        (p) => {
          if (!alive || want !== id) return;
          preparing = !!p.preparing;
          page = p.preparing ? null : p;
          if ((p.updating || p.preparing) && attempt < POLL_MAX_ATTEMPTS) timer = pollTimeout(ask, nextPollMs(attempt++));
        },
        () => { if (alive && want === id && !page && !preparing) error = "This page could not be opened. It may have been removed with a document."; },
      );
    };
    ask();
    return () => { alive = false; clearPoll(timer); };
  });

  const secs = $derived(page ? sections(page) : []);
  const has = (k: string) => secs.some((s) => s.key === k);

  function openDoc(docId: string) {
    ui.go("library", docId);
    void library.openDetail(docId);
  }
  function key(e: KeyboardEvent) {
    if (e.key === "Escape") { e.stopPropagation(); onclose(); }
  }
</script>

<svelte:window onkeydown={key} />

<aside class="side" aria-label={page ? `Page: ${page.title}` : "Page"} data-testid="subject-page">
  <header>
    <div>
      <p class="kind">{page ? KIND_LABEL[page.kind] : ""}</p>
      <h3>{page?.title ?? "Opening…"}</h3>
      {#if page?.org}<p class="faint" data-testid="page-org">{page.org}</p>{/if}
      {#if page && page.names.length > 1}<p class="faint">Also written: {page.names.filter((n) => n !== page?.title).join(", ")}</p>{/if}
      {#if page?.state}<p class="faint" data-testid="page-state">{STATE_LABEL[page.state.value] ?? page.state.value}{page.state.text ? ` (${page.state.text})` : ""}{#if page.state.by_model} · read by a model{/if}{#if page.state.source} <SourceChip source={page.state.source} />{/if}{#if page.state.differs} · the documents differ: {(page.state.also ?? []).map((a) => `${STATE_LABEL[a.value] ?? a.value}${a.text ? ` (${a.text})` : ""}`).join(", ")}{/if}</p>{/if}
      {#if page?.vendor}<p class="faint">With <button type="button" class="link" onclick={() => onopen?.(page!.vendor!.id)}>{page.vendor.title}</button></p>{/if}
    </div>
    <button type="button" class="x" aria-label="Close the page" onclick={onclose}>×</button>
  </header>
  {#if page?.updating}<p class="faint" data-testid="page-updating">Being updated: your documents changed since this page was built, so it may be a little behind.</p>{/if}
  {#if preparing}<p class="faint" data-testid="page-preparing">Being prepared: your pages are being built for the first time. This one opens as soon as they are ready.</p>{/if}
  {#if error}<p class="err" role="alert">{error}</p>{/if}
  {#if page}
    {#if has("facts")}
      <section data-testid="page-facts">
        <h4>Facts</h4>
        {#each factGroups(page) as g, gi (gi)}
          {#if g.row}<p class="faint" data-testid="page-row">Register row {g.row.where ?? g.row.id}{g.row.document ? `, ${g.row.document}` : ""}</p>{/if}
          <ul class:row={!!g.row}>
            {#each g.facts as f (f.id)}
              <li class:differs={f.differs}>
                <span class="l">{f.label}</span>
                <span class="v">{f.value}{f.unit ? ` ${f.unit}` : ""}</span>
                {#if f.by_model}<span class="df" title="A model read this in a document; the quote is the document's own words">read by a model</span>{/if}
                {#if f.differs}<span class="df" title="The documents give different values: all are shown">differs</span>{/if}
                <SourceChip source={f.source} />
              </li>
            {/each}
          </ul>
        {/each}
      </section>
    {/if}
    {#if has("contracts") && page.contracts}
      <section data-testid="page-contracts">
        <h4>Contracts</h4>
        <ul>{#each page.contracts as c (c.id)}<li><button type="button" class="link" onclick={() => onopen?.(c.id)}>{c.title}</button></li>{/each}</ul>
      </section>
    {/if}
    {#if has("links")}
      <section data-testid="page-links">
        <h4>{page.vendors?.length ? "Vendor" : "Systems"}</h4>
        <ul>
          {#each page.vendors ?? [] as v (v.id)}<li><button type="button" class="link" onclick={() => onopen?.(v.id)}>{v.title}</button></li>{/each}
          {#each page.systems ?? [] as v (v.id)}<li><button type="button" class="link" onclick={() => onopen?.(v.id)}>{v.title}</button></li>{/each}
        </ul>
      </section>
    {/if}
    {#if has("documents")}
      <section data-testid="page-documents">
        <h4>Documents</h4>
        <ul>
          {#each page.documents as d, ki (d.doc_id + "#" + ki)}
            <li><button type="button" class="link" onclick={() => openDoc(d.doc_id)}>{d.name}</button><span class="faint"> {d.role === "contract" ? "contract" : d.role === "register" ? "register" : d.role === "report" ? "report" : d.role === "names them" ? "names them" : "names it"}, {placesWord(d.places)}</span></li>
          {/each}
        </ul>
      </section>
    {/if}
    {#if has("calls") && page.calls}
      <section data-testid="page-calls">
        <h4>Calls attended</h4>
        <ul>{#each page.calls as c (c.id)}<li><button type="button" class="link" onclick={() => openDoc(c.id)}>{c.title || c.id}</button><span class="faint"> {c.date || "undated"}</span></li>{/each}</ul>
      </section>
    {/if}
    {#if has("quotes")}
      <section data-testid="page-quotes">
        <h4>Quotes</h4>
        {#each page.quotes as q (q.id)}
          <figure>
            <blockquote>{q.text}</blockquote>
            <figcaption><span class="faint">{q.clause}</span> <SourceChip source={q.source} label={sourceLabel(q.source)} /></figcaption>
          </figure>
        {/each}
      </section>
    {/if}
    {#if has("yours")}
      <section data-testid="page-yours">
        <h4>Yours</h4>
        <ul>
          {#each page.yours.corrections ?? [] as c, i (i)}
            <li>You corrected {c.label} to <b>{c.value}</b>{c.was ? ` (the documents said ${c.was})` : ""}{c.note ? `: ${c.note}` : ""}</li>
          {/each}
          {#each page.yours.notes ?? [] as n (n.id)}
            <li><button type="button" class="link" onclick={() => openDoc(n.id)}>{n.first_line || n.id}</button><span class="faint"> your note</span></li>
          {/each}
        </ul>
      </section>
    {/if}
    {#if has("asked")}
      <section data-testid="page-asked">
        <h4>Asked before</h4>
        <ul>
          {#each page.asked ?? [] as a, i (i)}
            <li><button type="button" class="link" onclick={() => ui.go("activity", a.session)}>{a.question}</button><span class="faint"> {a.when}, {a.app}</span></li>
          {/each}
        </ul>
      </section>
    {/if}
  {/if}
</aside>

<style>
  .side { position: fixed; top: 0; right: 0; bottom: 0; z-index: 50; width: min(440px, 100vw); overflow: auto; padding: 16px 18px; background: var(--bg-glass-strong); border-left: 1px solid var(--line-strong); box-shadow: var(--shadow-3); display: grid; align-content: start; gap: 14px; font-size: var(--fs-13); color: var(--text-1); }
  header { display: flex; justify-content: space-between; gap: 10px; }
  h3 { margin: 0; font-size: var(--fs-18); color: var(--text-0); overflow-wrap: anywhere; }
  h4 { margin: 0 0 6px; font-size: var(--fs-12); text-transform: uppercase; letter-spacing: 0.04em; color: var(--text-2); }
  .kind { margin: 0; font-size: var(--fs-12); color: var(--text-2); }
  .faint { color: var(--text-2); font-size: var(--fs-12); }
  .err { color: var(--danger-text, var(--text-1)); }
  ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 6px; }
  ul.row { margin: 2px 0 10px; padding-left: 10px; border-left: 2px solid var(--line-strong); }
  li { display: flex; flex-wrap: wrap; gap: 4px 8px; align-items: baseline; overflow-wrap: anywhere; }
  .l { color: var(--text-2); }
  .v { color: var(--text-0); font-variant-numeric: tabular-nums; }
  .df { font-size: var(--fs-12); color: var(--warn-text, var(--text-1)); }
  figure { margin: 0 0 10px; }
  blockquote { margin: 0; padding: 6px 10px; border-left: 2px solid var(--evidence-soft); white-space: pre-wrap; overflow-wrap: anywhere; color: var(--text-0); }
  figcaption { margin-top: 4px; }
  .link { border: 0; background: transparent; padding: 0; color: var(--evidence-text); cursor: pointer; text-align: left; overflow-wrap: anywhere; font: inherit; }
  .link:hover { text-decoration: underline; }
  .x { border: 0; background: transparent; font-size: 22px; line-height: 1; cursor: pointer; color: var(--text-2); align-self: start; }
  .link:focus-visible, .x:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
</style>
