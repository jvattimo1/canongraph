<script lang="ts">
  import { conflictsStore } from "../lib/stores/conflicts.svelte";
  import { conflictsShown } from "../lib/features";
  // Activity — the "show" in write → show → undo. Everything CanonGraph did on its own, grouped the
  // way the engine groups it (one pass over one document, one policy change, one schema change),
  // each with an exact Undo that says what it will revert before it does.
  import { untrack } from "svelte";
  import Waiting from "../components/Waiting.svelte";
  import QuietNote from "../components/QuietNote.svelte";
  import Icon from "../components/Icon.svelte";
  import Ticker from "../components/Ticker.svelte";
  import WhatChangedCard from "../components/WhatChangedCard.svelte";
  import UsageCard from "../components/UsageCard.svelte";
  import SessionsCard from "../components/SessionsCard.svelte";
  import { whatChanged } from "../lib/stores/whatChanged.svelte";
  import { autopilotStore as AP } from "../lib/stores/autopilot.svelte";
  import { memory } from "../lib/stores/memory.svelte";
  import { library } from "../lib/stores/library.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { autoAddedSince, dayLabel, type FeedItem } from "../lib/autopilot";
  import { docDisplayName, relativeTime } from "../lib/format";
  import { isNew } from "../lib/whatChanged";

  type Filter = "all" | "added" | "decisions" | "trust" | "schema";
  let filter = $state<Filter>("all");
  let confirming = $state<string | null>(null);

  $effect(() => {
    if (AP.status === "idle") void AP.load();
  });
  // cg49 — one "What changed" card per import, newest first
  $effect(() => {
    whatChanged.start();
  });
  const seenAtOpen = untrack(() => AP.seen[memory.active ?? ""] ?? null);
  // opening the feed marks it read (the rail dot and the daily brief both key off this)
  $effect(() => {
    const h = AP.head;
    if (AP.status === "loaded" && h != null) untrack(() => AP.markSeen(h));
  });

  const FILTERS: { id: Filter; label: string; kinds: string[] }[] = [
    { id: "all", label: "Everything", kinds: [] },
    { id: "added", label: "Added on its own", kinds: ["extract", "sweep", "agent", "known", "set_aside"] },
    { id: "decisions", label: "Undone", kinds: ["undo", "restore"] },
    { id: "trust", label: "Trust", kinds: ["policy"] },
    { id: "schema", label: "Schema", kinds: ["pack_enable", "pack_disable", "type_added", "property_promoted"] },
  ];

  // the per-document "disagrees with N things you know" entries belong to Conflicts: left out while it is off
  const feed = $derived(conflictsShown() ? AP.items : AP.items.filter((i) => i.kind !== "consistency"));
  const items = $derived.by(() => {
    const f = FILTERS.find((x) => x.id === filter)!;
    return feed.filter((i) => !f.kinds.length || f.kinds.includes(i.kind));
  });

  const days = $derived.by(() => {
    const out: { label: string; items: FeedItem[] }[] = [];
    for (const it of items) {
      const l = dayLabel(it.at);
      const last = out[out.length - 1];
      if (last && last.label === l) last.items.push(it);
      else out.push({ label: l, items: [it] });
    }
    return out;
  });

  const weekAdded = $derived(autoAddedSince(AP.entries, Date.now() - 7 * 86400000));
  const todayItems = $derived(feed.filter((i) => dayLabel(i.at) === "Today"));
  const todayAdded = $derived(autoAddedSince(AP.entries, new Date(new Date().setHours(0, 0, 0, 0)).getTime()));

  function docName(id: string | null): string {
    if (!id) return "";
    const d = library.docs.find((x) => x.doc_id === id);
    return d ? docDisplayName(d) : id;
  }

  async function doUndo(it: FeedItem) {
    const ok = await AP.undo(it);
    if (ok) confirming = null;
  }

  function onKey(e: KeyboardEvent) {
    if (e.key === "Escape" && confirming) confirming = null;
  }

  const TONE_ICON_BG: Record<string, string> = {
    accent: "var(--accent-soft)",
    ok: "var(--ok-soft)",
    warn: "var(--warn-soft)",
    neutral: "var(--bg-3)",
    danger: "var(--danger-soft)",
  };
  const TONE_ICON_FG: Record<string, string> = {
    accent: "var(--accent)",
    ok: "var(--ok)",
    warn: "var(--warn)",
    neutral: "var(--text-1)",
    danger: "var(--danger)",
  };
</script>

<svelte:window onkeydown={onKey} />

<div class="activity">
  <div class="page">
    <header class="head">
      <div>
        <h1>History</h1>
        <p class="sub">What CanonGraph did on its own — every entry can be undone.</p>
      </div>
      <div class="seg" role="tablist" aria-label="Show">
        {#each FILTERS as f (f.id)}
          <button type="button" role="tab" aria-selected={filter === f.id} class:on={filter === f.id} onclick={() => (filter = f.id)}>{f.label}</button>
        {/each}
      </div>
    </header>

    <UsageCard />
    <SessionsCard />

    <div class="cols">
      <section class="feed" aria-label="Activity feed">
        {#if AP.supported === false}
          <div class="notice"><Icon name="info" size={15} /><div><b>This engine does not keep an activity feed yet.</b><span>Update CanonGraph to see what it adds on its own, with one-click undo.</span></div></div>
        {:else if AP.waiting}
          <Waiting retry={() => AP.retryNow()} />
        {:else if AP.status === "loading" && !AP.entries.length}
          {#each [0, 1, 2, 3] as i (i)}
            <div class="row sk"><span class="skeleton" style="width:30px;height:30px;border-radius:9px"></span><div class="skl"><span class="skeleton" style="height:13px;width:72%"></span><span class="skeleton" style="height:11px;width:40%"></span></div></div>
          {/each}
        {:else if AP.status === "error"}
          <div class="notice danger"><Icon name="alert" size={15} /><div><b>Could not load the activity feed</b><span>{AP.error}</span></div><button type="button" class="btn btn--sm" onclick={() => void AP.load(true)}>Retry</button></div>
        {:else if !feed.length}
          <div class="empty">
            <div class="empty-ic"><Icon name="activity" size={22} /></div>
            <b>Nothing yet</b>
            <p>Add documents and CanonGraph fills the project on its own. What it adds shows up here — each pass with an Undo — and anything it isn’t sure about is held quietly, never in a queue.</p>
            <button type="button" class="btn" onclick={() => ui.go("library")}><Icon name="upload" size={13} /> Add documents</button>
          </div>
        {:else}
          <QuietNote text={AP.note ?? whatChanged.note} />
          {#if filter === "all" && whatChanged.imports.length}
            <div class="wc-list" aria-label="What changed, per import">
              {#each whatChanged.imports.slice(0, 3) as cs (cs.import_id)}
                <WhatChangedCard {cs} checked={whatChanged.checked} fresh={isNew(cs, seenAtOpen)} />
              {/each}
            </div>
          {/if}
          {#if filter === "all"}
            <div class="today">
              <div class="stat"><b class="num"><Ticker value={todayAdded} /></b><span>facts added today</span></div>
              <div class="stat"><b class="num"><Ticker value={weekAdded} /></b><span>this week, on their own</span></div>
            </div>
          {/if}
          {#if !items.length}
            <p class="faint none">Nothing of this kind yet.</p>
          {/if}
          {#each days as d, ki (d.label + "#" + ki)}
            <h2 class="day label">{d.label}</h2>
            <ol class="list stagger">
              {#each d.items as it, ri (it.id)}
                {@const busy = AP.undoing.has(it.id)}
                <li class="row" class:undone={it.kind === "undo"} data-kind={it.kind} style:--i={ri}>
                  <span class="ic" style:background={TONE_ICON_BG[it.tone]} style:color={TONE_ICON_FG[it.tone]}><Icon name={it.icon} size={15} /></span>
                  <div class="body">
                    <div class="title">{it.title}{#if it.entry?.badge}<span class="chip tiny chip--info badge" title="Decided by an agent ({it.entry.actor ?? 'agent'}), not by you — and undoable">{it.entry.badge}</span>{/if}</div>
                    {#if it.kind === "consistency" && it.docId}
                      {@const cdoc = it.docId}
                      <div class="parts"><button type="button" class="chip chip--warn chip-btn" onclick={() => conflictsStore.showForDocument(cdoc)} title="See both sides in Conflicts">Review the conflicts <Icon name="arrow-right" size={10} /></button></div>
                    {/if}
                    {#if it.parts.length || it.docId}
                      <div class="parts">
                        {#each it.parts as p, pi (pi)}
                          {@const need = it.kind !== "undo" && /need(s)? you/.test(p)}
                          {@const reo = /re-opened/.test(p)}
                          {#if need}
                            <span class="chip">{p}</span>
                          {:else}
                            <span class="chip" class:chip--warn={reo} class:chip--ok={/confirmed/.test(p)}>{p}</span>
                          {/if}
                        {/each}
                      </div>
                    {/if}
                    {#if it.kind === "identity" && it.entry?.merges?.length}
                      {@const merges = it.entry.merges}
                      <details class="merges">
                        <summary>Show the {merges.length} merge{merges.length === 1 ? "" : "s"} — undo any one on its own</summary>
                        <ul>
                          {#each merges as m (m.event_id)}
                            {@const mbusy = AP.undoing.has(`${it.id}#${m.event_id}`)}
                            <li>
                              <span class="mname">“{m.loser}” → “{m.winner}”</span>
                              {#if m.reason}<span class="faint mwhy">{m.reason}</span>{/if}
                              <button type="button" class="btn btn--sm btn--ghost" disabled={mbusy} onclick={() => void AP.undoMerge(it, m.event_id)} title="Separate these two again; they won't be merged automatically">{#if mbusy}<span class="spinner"></span>{/if}<Icon name="undo" size={12} /> Undo this one</button>
                            </li>
                          {/each}
                        </ul>
                      </details>
                    {/if}
                    {#if confirming === it.id && it.undo}
                      <div class="confirm" role="alertdialog" aria-label="Confirm undo">
                        <Icon name="undo" size={14} />
                        <p>{it.undo.what}</p>
                        <div class="cb">
                          <button type="button" class="btn btn--sm btn--ghost" onclick={() => (confirming = null)}>Keep</button>
                          <button type="button" class="btn btn--sm btn--danger" data-tour="activity-undo" disabled={busy} onclick={() => void doUndo(it)}>{#if busy}<span class="spinner"></span>{/if} Undo</button>
                        </div>
                      </div>
                    {/if}
                  </div>
                  <div class="side">
                    <time class="mono" datetime={it.at ?? ""} title={it.at ?? ""}>{relativeTime(it.at)}</time>
                    <div class="acts">
                      {#if it.docId && library.docs.some((x) => x.doc_id === it.docId)}
                        <button type="button" class="btn btn--sm btn--ghost btn--icon" title="Open {docName(it.docId)}" aria-label="Open {docName(it.docId)}" onclick={() => ui.go("library", it.docId)}><Icon name="file" size={13} /></button>
                      {/if}
                      {#if it.undo && confirming !== it.id}
                        <button type="button" class="btn btn--sm btn--ghost undo" data-tour="activity-undo" onclick={() => (confirming = it.id)}><Icon name="undo" size={13} /> Undo</button>
                      {/if}
                    </div>
                  </div>
                </li>
              {/each}
            </ol>
          {/each}
        {/if}
      </section>

      <aside class="rail2" aria-label="Reading the graph">
        <div class="card legend">
          <div class="card-h"><Icon name="info" size={14} /><h3>Reading the graph</h3></div>
          <ul>
            <li><span class="lg lg--tentative"></span><div><b>Tentative</b><span>Usable now, drawn dashed. Upgraded when a second source agrees or a check says right.</span></div></li>
            <li><span class="lg lg--auto"></span><div><b>Added automatically</b><span>Corroborated by independent sources, or a kind of thing it has earned trust for.</span></div></li>
            <li><span class="lg lg--confirmed"><Icon name="check" size={9} stroke={2.4} /></span><div><b>Confirmed</b><span>You said so, by confirming a fact.</span></div></li>
          </ul>
        </div>
      </aside>
    </div>
  </div>
</div>

<style>
  .activity {
    position: absolute;
    inset: 0;
    overflow: auto;
  }
  .page {
    max-width: 1180px;
    margin: 0 auto;
    padding: 28px 36px 60px;
  }
  .head {
    display: flex;
    justify-content: space-between;
    align-items: flex-end;
    gap: 20px;
    flex-wrap: wrap;
  }
  h1 {
    font-size: var(--fs-24);
    font-weight: 600;
    letter-spacing: -0.02em;
  }
  .sub {
    margin-top: 4px;
    font-size: var(--fs-13);
    color: var(--text-2);
  }
  .seg {
    display: flex;
    gap: 2px;
    padding: 3px;
    border-radius: calc(10px * var(--radius-scale));
    background: var(--bg-1);
    border: 1px solid var(--line);
  }
  .seg button {
    height: 26px;
    padding: 0 11px;
    border-radius: calc(7px * var(--radius-scale));
    border: 0;
    background: transparent;
    color: var(--text-1);
    font-size: var(--fs-12);
    cursor: pointer;
  }
  .seg button:hover {
    color: var(--text-0);
  }
  .seg button.on {
    background: var(--bg-3);
    color: var(--text-0);
    box-shadow: var(--shadow-1);
  }
  .cols {
    display: grid;
    grid-template-columns: minmax(0, 1fr) 340px;
    gap: 28px;
    margin-top: 22px;
    align-items: start;
  }
  @media (max-width: 1020px) {
    .cols {
      grid-template-columns: 1fr;
    }
  }
  .today {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 10px;
    margin-bottom: 8px;
  }
  .stat {
    display: grid;
    gap: 2px;
    padding: 12px 14px;
    border-radius: calc(12px * var(--radius-scale));
    background: var(--bg-1);
    border: 1px solid var(--line);
    text-align: left;
    font: inherit;
    color: inherit;
  }
  .stat b {
    font-size: var(--fs-24);
    font-weight: 600;
    color: var(--text-0);
    letter-spacing: -0.02em;
  }
  .stat span {
    font-size: var(--fs-12);
    color: var(--text-2);
    display: inline-flex;
    align-items: center;
    gap: 4px;
  }
  .day {
    margin: 22px 0 8px 2px;
  }
  .list {
    list-style: none;
    margin: 0;
    padding: 0;
    border-radius: calc(12px * var(--radius-scale));
    border: 1px solid var(--line);
    background: var(--bg-1);
    overflow: hidden;
  }
  .row {
    display: grid;
    grid-template-columns: 30px minmax(0, 1fr) auto;
    gap: 12px;
    padding: 14px 14px 14px 16px;
    align-items: start;
    border-top: 1px solid var(--line);
    animation: fade-up var(--dur-3) var(--ease);
  }
  .row:first-child {
    border-top: 0;
  }
  .row:hover {
    background: var(--bg-2);
  }
  .row.sk {
    border: 1px solid var(--line);
    border-radius: calc(12px * var(--radius-scale));
    margin-bottom: 8px;
    background: var(--bg-1);
    grid-template-columns: 30px 1fr;
  }
  .skl {
    display: grid;
    gap: 8px;
    padding-top: 3px;
  }
  .merges { margin-top: 6px; font-size: 12px; }
  .merges summary { cursor: pointer; color: var(--text-1); }
  .merges ul { list-style: none; margin: 6px 0 0; padding: 0; display: flex; flex-direction: column; gap: 4px; }
  .merges li { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .merges .mname { font-weight: 500; }
  .merges .mwhy { flex: 1 1 160px; }
  .row.undone .title {
    color: var(--text-1);
  }
  .ic {
    width: 30px;
    height: 30px;
    border-radius: calc(9px * var(--radius-scale));
    display: grid;
    place-items: center;
  }
  .body {
    min-width: 0;
    display: grid;
    gap: 7px;
    padding-top: 5px;
  }
  .title {
    color: var(--text-0);
    font-size: var(--fs-13);
    font-weight: 500;
    line-height: 1.45;
    overflow-wrap: anywhere;
  }
  .parts {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }
  .chip-btn {
    cursor: pointer;
    font: inherit;
    font-size: var(--fs-12);
  }
  .chip-btn:hover {
    filter: brightness(1.15);
  }
  .side {
    display: grid;
    justify-items: end;
    gap: 6px;
    padding-top: 4px;
  }
  time {
    font-size: var(--fs-11);
    color: var(--text-2);
    white-space: nowrap;
  }
  .acts {
    display: flex;
    gap: 4px;
    opacity: 0.75;
    transition: opacity var(--dur-1) var(--ease);
  }
  .row:hover .acts,
  .acts:focus-within {
    opacity: 1;
  }
  .confirm {
    display: grid;
    grid-template-columns: auto 1fr;
    gap: 6px 10px;
    align-items: start;
    padding: 12px 12px 10px;
    border-radius: calc(10px * var(--radius-scale));
    background: var(--danger-soft);
    border: 1px solid color-mix(in srgb, var(--danger) 30%, transparent);
    color: var(--danger);
    animation: fade-up var(--dur-2) var(--ease);
  }
  .confirm p {
    margin: 0;
    color: var(--text-0);
    font-size: var(--fs-13);
    line-height: 1.5;
  }
  .cb {
    grid-column: 2;
    display: flex;
    gap: 6px;
    justify-content: flex-end;
  }
  .none {
    margin: 18px 2px;
    font-size: var(--fs-13);
  }
  .rail2 {
    display: grid;
    gap: 14px;
    position: sticky;
    top: 0;
  }
  .card {
    padding: 16px;
    border-radius: calc(12px * var(--radius-scale));
    background: var(--bg-1);
    border: 1px solid var(--line);
    display: grid;
    gap: 14px;
  }
  .card-h {
    display: flex;
    align-items: center;
    gap: 8px;
    color: var(--text-2);
  }
  .card-h h3 {
    font-size: var(--fs-13);
    font-weight: 600;
    color: var(--text-0);
    margin: 0;
  }
  .legend ul {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 12px;
  }
  .legend li {
    display: grid;
    grid-template-columns: 16px 1fr;
    gap: 10px;
    align-items: start;
  }
  .legend li div {
    display: grid;
    gap: 2px;
  }
  .legend b {
    font-size: var(--fs-12);
    font-weight: 600;
    color: var(--text-0);
  }
  .legend span {
    font-size: var(--fs-12);
    color: var(--text-1);
    line-height: 1.45;
  }
  .lg {
    width: 14px;
    height: 14px;
    border-radius: 50%;
    margin-top: 1px;
    display: grid;
    place-items: center;
  }
  .lg--tentative {
    border: 1.5px dashed var(--text-2);
  }
  .lg--auto {
    background: var(--accent);
    opacity: 0.85;
  }
  .lg--confirmed {
    background: var(--ok);
    color: var(--bg-0);
  }
  .notice {
    display: flex;
    gap: 12px;
    align-items: center;
    padding: 14px 16px;
    border-radius: calc(12px * var(--radius-scale));
    border: 1px solid var(--line-strong);
    background: var(--bg-1);
    color: var(--text-2);
  }
  .notice div {
    display: grid;
    gap: 2px;
    flex: 1;
  }
  .notice b {
    color: var(--text-0);
    font-size: var(--fs-13);
  }
  .notice span {
    font-size: var(--fs-12);
  }
  .notice.danger {
    color: var(--danger);
    background: var(--danger-soft);
  }
  .empty {
    display: grid;
    justify-items: center;
    text-align: center;
    gap: 10px;
    padding: 56px 24px;
    border-radius: calc(14px * var(--radius-scale));
    border: 1px dashed var(--line-strong);
  }
  .empty-ic {
    width: 44px;
    height: 44px;
    border-radius: calc(12px * var(--radius-scale));
    display: grid;
    place-items: center;
    color: var(--accent);
    background: var(--accent-soft);
  }
  .empty b {
    font-size: var(--fs-15);
  }
  .empty p {
    max-width: 440px;
    color: var(--text-1);
    line-height: 1.55;
    margin: 0 0 6px;
  }
  .badge { margin-left: 6px; vertical-align: middle; }
</style>
