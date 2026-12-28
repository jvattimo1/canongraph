<script lang="ts">
  // cg321 — Findings: the ONE list of things worth a look. Open actions and questions of calls, outstanding requests,
  // Overview rows on one source, figures said on a call that the documents contradict, and changes waiting for your
  // approval. Grouped by kind, newest first, filtered by person and kind; each item opens at its source; "Not needed",
  // "Done" and "Undo" are yours. Everything from a document or a call is set as text, never as markup.
  import { untrack } from "svelte";
  import Icon from "../components/Icon.svelte";
  import QuietNote from "../components/QuietNote.svelte";
  import { NOTE_UPDATING } from "../lib/calm";
  import { findingsStore as F } from "../lib/stores/findings.svelte";
  import { library } from "../lib/stores/library.svelte";
  import { memory } from "../lib/stores/memory.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { claimText, countLine, emptyText, filterItems, FINDINGS_PAGE, groupItems, pageItems, KIND_HEAD, metaLine, peopleOf, targetOf, type Finding, visibleKinds } from "../lib/findings";

  $effect(() => {
    void memory.active;
    untrack(() => void F.load());
    return () => F.stop();
  });

  const all = $derived(F.items);
  const shown = $derived(filterItems(all, F.filters));
  const groups = $derived(groupItems(shown));
  const people = $derived(peopleOf(all));
  const marked = $derived(all.filter((i) => i.state !== "open").length);
  const line = $derived(countLine(all));

  // s8: each kind draws FINDINGS_PAGE items, then "Show more" adds that many again (filters apply first, order is kept)
  let extra = $state<Record<string, number>>({});
  const limitOf = (kind: string) => FINDINGS_PAGE + (extra[kind] ?? 0);

  function jumpTo(ts: string) {
    let tries = 0;
    const go = () => {
      const el = document.querySelector<HTMLElement>(`[data-ts="${CSS.escape(ts)}"]`);
      if (el) {
        el.scrollIntoView({ block: "center", behavior: "smooth" });
        el.classList.add("flash");
        setTimeout(() => el.classList.remove("flash"), 1600);
      } else if (++tries < 12) setTimeout(go, 150);
    };
    setTimeout(go, 150);
  }

  function open(i: Finding, n = 0) {
    const t = targetOf(i.where[n]);
    if (!t) return;
    if (t.kind === "call") {
      ui.go("calls", t.id);
      if (t.ts) jumpTo(t.ts);
    } else if (t.kind === "document") {
      ui.go("library", t.id);
      void library.openDetail(t.id, t.start ?? undefined, t.end ?? undefined);
    } else ui.go(t.screen as never);
  }
</script>

<div class="fnd">
  <div class="page">
    <header class="head">
      <h1>Findings</h1>
      {#if all.some((i) => i.state === "open")}<p class="line" role="status" data-testid="count-line">{line}</p>{/if}
    </header>

    <QuietNote text={F.updating ? NOTE_UPDATING : null} testid="findings-updating" />
    {#if F.error && F.status === "loaded"}<p class="note" role="alert">{F.error}</p>{/if}

    {#if F.status === "loading" && !F.view}
      <p class="faint">Looking…</p>
    {:else if F.status === "error"}
      <p class="faint">Could not read the list. {F.error ?? ""} <button type="button" class="btn btn--sm" onclick={() => void F.load()}>Try again</button></p>
    {:else if F.view}
      {#if all.length}
        <div class="filters" role="group" aria-label="Filter the list">
          <label>Kind
            <select value={F.filters.kind} onchange={(e) => F.setFilter({ kind: e.currentTarget.value as never })} data-testid="kind-filter">
              <option value="all">All kinds</option>
              {#each visibleKinds() as k}<option value={k}>{KIND_HEAD[k]}</option>{/each}
            </select>
          </label>
          {#if people.length}
            <label>Person
              <select value={F.filters.person} onchange={(e) => F.setFilter({ person: e.currentTarget.value })} data-testid="person-filter">
                <option value="all">Everyone</option>
                {#each people as p}<option value={p}>{p}</option>{/each}
              </select>
            </label>
          {/if}
          {#if marked}
            <label class="chk"><input type="checkbox" checked={F.filters.marked} onchange={(e) => F.setFilter({ marked: e.currentTarget.checked })} data-testid="marked-toggle" /> Show {marked} marked</label>
          {/if}
        </div>
      {/if}

      {#if !groups.length}
        <p class="empty" data-testid="empty">{emptyText(F.view, F.filters)}</p>
      {/if}

      {#each groups as g (g.kind)}
        <section class="group" aria-label={g.head} data-testid="group-{g.kind}">
          <h2>{g.head} <span class="n">{g.open}</span></h2>
          <ul>
            {#each pageItems(g.items, limitOf(g.kind)).shown as i (i.id)}
              <li class:marked={i.state !== "open"} data-testid="finding">
                <div class="body">
                  <p class="title">{i.title}</p>
                  {#if i.detail && !metaLine(i).includes(i.detail)}<p class="detail">{i.detail}</p>{/if}
                  <p class="meta">{metaLine(i)}{#if i.state !== "open"} · {i.state === "done" ? "done" : "not needed"}{/if}</p>
                  {#if claimText(i)}<p class="meta" data-testid="claimed">{claimText(i)}</p>{/if}
                  <p class="where">
                    {#each i.where as w, n}
                      <button type="button" class="src" disabled={!targetOf(w)} onclick={() => open(i, n)} data-testid="open-at">{w.label}{w.locator ? ` · ${w.locator}` : ""} <Icon name="arrow-right" size={11} /></button>
                    {/each}
                  </p>
                </div>
                <div class="acts">
                  {#if i.state === "open"}
                    <button type="button" class="btn btn--sm" disabled={F.busy.includes(i.id)} onclick={() => void F.mark(i.id, "done")} data-testid="done">Done</button>
                    <button type="button" class="btn btn--sm btn--ghost" disabled={F.busy.includes(i.id)} onclick={() => void F.mark(i.id, "dismissed")} data-testid="dismiss">Not needed</button>
                  {:else}
                    <button type="button" class="btn btn--sm" disabled={F.busy.includes(i.id)} onclick={() => void F.mark(i.id, "open")} data-testid="undo">Undo</button>
                  {/if}
                </div>
              </li>
            {/each}
          </ul>
          {#if pageItems(g.items, limitOf(g.kind)).hidden > 0}
            <button type="button" class="btn btn--sm" data-testid="show-more-{g.kind}" onclick={() => (extra[g.kind] = (extra[g.kind] ?? 0) + FINDINGS_PAGE)}>Show {Math.min(FINDINGS_PAGE, pageItems(g.items, limitOf(g.kind)).hidden)} more ({pageItems(g.items, limitOf(g.kind)).hidden} not shown)</button>
          {/if}
        </section>
      {/each}

      {#if F.view.skipped.length && all.length}<p class="faint small">Could not read: {F.view.skipped.join(", ")}. The list may be missing items.</p>{/if}
    {/if}
  </div>
</div>

<style>
  .fnd { height: 100%; overflow-y: auto; }
  .page { max-width: 880px; margin: 0 auto; padding: 24px 24px 48px; display: flex; flex-direction: column; gap: 16px; }
  h1 { margin: 0; font-size: var(--fs-20, 20px); }
  .line { margin: 4px 0 0; color: var(--text-2); font-size: var(--fs-13, 13px); }
  .filters { display: flex; gap: 14px; flex-wrap: wrap; align-items: center; font-size: var(--fs-12, 12px); color: var(--text-2); }
  .filters label { display: inline-flex; gap: 6px; align-items: center; }
  .group h2 { font-size: var(--fs-13, 13px); margin: 8px 0; color: var(--text-1); }
  .n { color: var(--text-2); font-weight: 400; margin-left: 4px; }
  ul { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
  li { display: flex; justify-content: space-between; gap: 12px; padding: 10px 12px; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); }
  li.marked { opacity: 0.6; }
  .body { min-width: 0; flex: 1; }
  .title { margin: 0; overflow-wrap: anywhere; }
  .detail, .meta { margin: 2px 0 0; color: var(--text-2); font-size: var(--fs-12, 12px); }
  .where { margin: 6px 0 0; display: flex; gap: 6px; flex-wrap: wrap; }
  .src { display: inline-flex; gap: 4px; align-items: center; background: none; border: 0; padding: 0; color: var(--accent, inherit); cursor: pointer; font-size: var(--fs-12, 12px); text-align: left; }
  .src:disabled { cursor: default; color: var(--text-2); }
  .acts { display: flex; gap: 6px; align-items: flex-start; flex: none; }
  .empty { color: var(--text-2); }
  .note { color: var(--danger, inherit); font-size: var(--fs-12, 12px); }
</style>
