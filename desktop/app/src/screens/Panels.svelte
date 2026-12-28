<script lang="ts">
  // Panels (cg137) — views your AI app added to this project: a table of renewal dates, a chart, a
  // checklist. A panel is a saved script plus a display; CanonGraph runs it on this Mac and draws it.
  // A panel an AI app PROPOSED waits at the top until you approve it here. Everything that came from
  // a document or an AI app is shown as text only.
  import { untrack } from "svelte";
  import Icon from "../components/Icon.svelte";
  import PanelSendTo from "../components/panels/PanelSendTo.svelte";
  import PanelView from "../components/panels/PanelView.svelte";
  import { panelsStore as P } from "../lib/stores/panels.svelte";
  import { memory } from "../lib/stores/memory.svelte";
  import { displayWord, EMPTY_EXAMPLE, EMPTY_LINE, proposalLine, stateText, stateTone } from "../lib/panels";

  $effect(() => {
    void memory.active;
    untrack(() => P.start());
  });

  const sel = $derived(P.panels.find((p) => p.name === P.selected) ?? null);
  const when = (iso: string | null | undefined) => (iso ? new Date(iso).toLocaleString() : "");
</script>

<div class="pnl">
  <div class="page">
    <header class="head">
      <h1>Panels</h1>
      <p class="sub">Views your AI app added to <b>{memory.active ?? "this project"}</b>. Each one runs a saved script on this Mac and shows where every row came from.</p>
    </header>

    {#if P.actionError}<div class="notice danger" role="alert"><Icon name="alert" size={15} /><div><b>That did not go through</b><span>{P.actionError}</span></div></div>{/if}

    {#if P.proposals.length}
      <section class="props" aria-label="Panels waiting for your approval" data-testid="proposals">
        {#each P.proposals as p (p.id)}
          {@const pv = P.previews[p.id]}
          {@const busy = P.answering.includes(p.id)}
          <article class="prop">
            <p class="p-line" data-testid="proposal-line">{proposalLine(p)}</p>
            {#if p.description && !p.withheld}<p class="p-desc faint">{p.description}</p>{/if}
            {#if p.replaces_existing && !p.withheld}<p class="p-desc faint">It replaces the panel already named “{p.name}”.</p>{/if}
            <div class="p-btns">
              <button type="button" class="btn btn--sm" disabled={busy || p.withheld || pv?.status === "loading"} onclick={() => (pv ? P.closePreview(p.id) : void P.preview(p.id))} aria-expanded={!!pv}>{pv ? "Hide preview" : "Preview"}</button>
              <button type="button" class="btn btn--sm btn--primary" disabled={busy || p.withheld} onclick={() => void P.approve(p)} aria-label="Approve the panel {p.title}">Approve</button>
              <button type="button" class="btn btn--sm btn--ghost" disabled={busy} onclick={() => void P.decline(p)} aria-label="Decline the panel {p.title}">Decline</button>
            </div>
            {#if pv}
              <div class="p-prev" aria-live="polite">
                {#if pv.status === "loading"}<span class="skeleton" style="height:60px"></span>
                {:else if pv.status === "error"}<p class="err small">{pv.error}</p>
                {:else if pv.run}<PanelView run={pv.run} />{/if}
              </div>
            {/if}
          </article>
        {/each}
      </section>
    {/if}

    {#if P.supported === false}
      <p class="faint">This version of the engine has no panels.</p>
    {:else if P.status === "error"}
      <div class="notice danger"><Icon name="alert" size={15} /><div><b>Could not load the panels</b><span>{P.error}</span></div><button type="button" class="btn btn--sm" onclick={() => void P.load()}>Retry</button></div>
    {:else if P.status === "loading" && !P.panels.length}
      <span class="skeleton" style="height:48px"></span>
    {:else if !P.panels.length}
      <p class="empty-line" data-testid="panels-empty"><span class="faint">{EMPTY_LINE}</span> <span class="ex">{EMPTY_EXAMPLE}</span></p>
    {:else}
      <div class="cols">
        <section class="list" aria-label="Your panels">
          <ul class="rows">
            {#each P.panels as p, ki (p.name + "#" + ki)}
              <li>
                <button type="button" class="row" class:on={P.selected === p.name} aria-pressed={P.selected === p.name} onclick={() => void P.open(p.name)}>
                  <span class="r-name truncate">{p.title}</span>
                  <span class="r-meta"><span class="tone {stateTone(p.state)}" aria-hidden="true"></span>{stateText(p.state, p.withheld)}</span>
                  <span class="r-kind faint">{displayWord(p.display)}</span>
                </button>
              </li>
            {/each}
          </ul>
        </section>

        <section class="detail" aria-label="Panel">
          {#if !sel}
            <p class="faint">Pick a panel to open it.</p>
          {:else}
            <div class="d-head">
              <div>
                <h2>{sel.title}</h2>
                <p class="faint small">{stateText(P.run?.state ?? sel.state, sel.withheld)}{#if P.run?.ran_at} · refreshed {when(P.run.ran_at)}{/if}</p>
                {#if sel.description}<p class="d-desc">{sel.description}</p>{/if}
              </div>
              <div class="d-btns">
                <button type="button" class="btn btn--sm" disabled={P.runStatus === "loading"} onclick={() => void P.refresh()} aria-label="Refresh {sel.title}"><Icon name="refresh" size={13} /> Refresh</button>
                <PanelSendTo title={sel.title} />
                <button type="button" class="btn btn--sm btn--ghost" disabled={P.removing} onclick={() => void P.remove(sel.name)} aria-label="Remove {sel.title}"><Icon name="trash" size={13} /> Remove</button>
              </div>
            </div>
            <div aria-live="polite" class="body">
              {#if P.runStatus === "loading" && !P.run}
                <span class="skeleton" style="height:120px"></span>
              {:else if P.runStatus === "error"}
                <div class="notice danger"><Icon name="alert" size={15} /><div><b>Could not run this panel</b><span>{P.runError}</span></div></div>
              {:else if P.run}
                <PanelView run={P.run} />
              {/if}
            </div>
          {/if}
        </section>
      </div>
    {/if}
  </div>
</div>

<style>
  .pnl { position: absolute; inset: 0; overflow: auto; }
  .page { max-width: 1120px; margin: 0 auto; padding: 28px 32px 64px; display: grid; gap: 16px; align-content: start; }
  h1 { margin: 0; font-size: var(--fs-20, 20px); font-weight: 600; letter-spacing: -0.02em; }
  .sub { margin: 4px 0 0; font-size: var(--fs-13); color: var(--text-1); max-width: 620px; }
  .small { font-size: 12px; margin: 3px 0 0; }
  .empty-line { margin: 0; font-size: var(--fs-13); line-height: 1.6; }
  .ex { color: var(--text-1); }
  .notice { display: flex; gap: 10px; align-items: flex-start; padding: 12px 14px; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); font-size: var(--fs-13); }
  .notice div { display: grid; gap: 2px; flex: 1; min-width: 0; }
  .notice span { color: var(--text-1); font-size: var(--fs-12); overflow-wrap: anywhere; }
  .notice.danger { border-color: var(--danger); }
  .props { display: grid; gap: 10px; }
  .prop { display: grid; gap: 8px; padding: 14px 16px; border: 1px solid var(--accent-ring); border-radius: var(--r-panel); background: var(--accent-softer); }
  .p-line { margin: 0; font-size: var(--fs-13); color: var(--text-0); line-height: 1.5; overflow-wrap: anywhere; }
  .p-desc { margin: 0; font-size: var(--fs-12); }
  .p-btns, .d-btns { display: flex; gap: 6px; flex-wrap: wrap; }
  .p-prev { display: grid; gap: 6px; }
  .cols { display: grid; grid-template-columns: minmax(240px, 320px) minmax(0, 1fr); gap: 20px; align-items: start; }
  .rows { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; }
  .row { display: grid; gap: 2px; width: 100%; text-align: left; padding: 10px; border-radius: calc(10px * var(--radius-scale)); border: 1px solid transparent; background: transparent; color: var(--text-1); cursor: pointer; min-width: 0; }
  .row:hover { background: var(--bg-1); }
  .row.on { background: var(--bg-2); border-color: var(--line); }
  .row:focus-visible { outline: 2px solid var(--accent-ring); }
  .r-name { font-size: var(--fs-13); font-weight: 600; color: var(--text-0); }
  .r-meta { font-size: var(--fs-12); display: inline-flex; gap: 6px; align-items: center; }
  .r-kind { font-size: var(--fs-12); }
  .tone { width: 7px; height: 7px; border-radius: 50%; background: var(--text-3); display: inline-block; flex: none; }
  .tone.ok { background: var(--ok); }
  .tone.warn { background: var(--warn); }
  .detail { border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); padding: 18px 20px; display: grid; gap: 14px; min-width: 0; align-content: start; }
  .d-head { display: flex; justify-content: space-between; gap: 12px; align-items: flex-start; flex-wrap: wrap; }
  h2 { margin: 0; font-size: var(--fs-16, 16px); font-weight: 600; overflow-wrap: anywhere; }
  .d-desc { margin: 6px 0 0; font-size: var(--fs-13); color: var(--text-1); }
  @media (max-width: 860px) { .cols { grid-template-columns: 1fr; } }
</style>
