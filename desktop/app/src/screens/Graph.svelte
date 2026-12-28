<script lang="ts">
  import { conflictsStore } from "../lib/stores/conflicts.svelte";
  import { conflictsShown } from "../lib/features";
  import { untrack } from "svelte";
  import { preparingText } from "../lib/graphPrep";
  import Icon from "../components/Icon.svelte";
  import Waiting from "../components/Waiting.svelte";
  import QuietNote from "../components/QuietNote.svelte";
  import GraphCanvas from "../components/GraphCanvas.svelte";
  import Dossier from "../components/Dossier.svelte";
  import EdgeInspector from "../components/EdgeInspector.svelte";
  import GraphHud from "../components/GraphHud.svelte";
  import { graphPrefs } from "../lib/stores/graphprefs.svelte";
  /** a type's colour — the current skin's --type-N, the same hue the graph draws */
  const hueOf = (t: string) => typeColorRef(t);
  import Empty from "../components/Empty.svelte";
  import { graph } from "../lib/stores/graph.svelte";
  import { library } from "../lib/stores/library.svelte";
  import { memory } from "../lib/stores/memory.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { typeColorRef, typeLabel } from "../lib/palette";
  import { fuzzyScore } from "../lib/fuzzy";
  import { agentDisplayName } from "../lib/handoff";
  import { formatRequestedAt, plural } from "../lib/format";
  import { subjectStore } from "../lib/stores/subject.svelte";
  import { alsoCalledLine, pickedAutomatically, weakLinkText } from "../lib/subject";

  let canvas: GraphCanvas | undefined = $state();
  let q = $state("");
  let searchOpen = $state(false);
  let active = $state(0);
  let filtersOpen = $state(false);
  const activeFilters = $derived((graph.filters.hideIsolated ? 1 : 0) + (graph.filters.hideTentative ? 1 : 0) + (graph.filters.minDegree > 0 ? 1 : 0) + (conflictsShown() && graph.filters.conflictIds ? 1 : 0));
  function toggleConflicts(on: boolean) {
    graph.filters = { ...graph.filters, conflictIds: on ? [...conflictsStore.openEntities] : null };
  }
  // keep the "Show conflicts" set current as conflicts are resolved
  $effect(() => {
    const ids = [...conflictsStore.openEntities];
    untrack(() => {
      if (graph.filters.conflictIds && ids.join() !== graph.filters.conflictIds.join()) graph.filters = { ...graph.filters, conflictIds: ids };
    });
  });

  $effect(() => {
    // Loads run UNTRACKED: a load that reads and writes its own status inside a tracking effect re-runs
    // itself on every failure — with the engine down that is a tight loop (the 2.3 error sweep froze here).
    untrack(() => void graph.load());
  });
  $effect(() => {
    const idle = graph.status === "idle";
    const libIdle = library.status === "idle";
    untrack(() => {
      if (idle) void graph.load();
      if (libIdle) void library.load();
    });
  });
  $effect(() => {
    const idle = subjectStore.status === "idle";
    untrack(() => {
      if (idle) void subjectStore.load();
    });
  });
  // cg26: the subject line + weak-link legend. The graph's own `subject` is what was DRAWN; the
  // subject store is what was confirmed (it may be ahead while links are still being added).
  const SV = $derived(subjectStore.view);
  const drawnSubject = $derived(graph.subject ?? (subjectStore.confirmed ? SV!.subject! : null));
  let undoArmed = $state(false);
  let removeAllArmed = $state(false);

  const matches = $derived.by(() => {
    const s = q.trim();
    if (!s) return [];
    return graph.nodes
      .map((n) => ({ n, s: fuzzyScore(s, n.label) }))
      .filter((x) => x.s > 30)
      .sort((a, b) => b.s - a.s || (graph.degree.get(b.n.id) ?? 0) - (graph.degree.get(a.n.id) ?? 0))
      .slice(0, 8)
      .map((x) => x.n);
  });

  const RC = $derived(graph.relationCounts);
  const maxDeg = $derived(Math.max(1, ...[...graph.degree.values()]));
  const visibleCount = $derived(
    graph.nodes.filter((n) => {
      const d = graph.degree.get(n.id) ?? 0;
      return !graph.filters.hiddenTypes.includes(n.type) && !(graph.filters.hideIsolated && d === 0) && d >= graph.filters.minDegree;
    }).length,
  );
  const trustCounts = $derived.by(() => {
    const c = { tentative: 0, auto: 0, agent: 0, confirmed: 0, total: 0 };
    for (const n of graph.nodes) if (n.trust && n.trust in c) {
      c[n.trust as "tentative"]++;
      c.total++;
    }
    return c;
  });
  const docsOnly = $derived(graph.nodes.length > 0 && graph.entityCount === 0);
  const latestRequest = $derived.by(() => {
    let best: { at: string; agent: string | null; doc: string } | null = null;
    for (const d of library.docs) {
      if (d.extraction_requested_at && (!best || d.extraction_requested_at > best.at)) {
        best = { at: d.extraction_requested_at, agent: d.extraction_requested_agent ?? null, doc: d.doc_id };
      }
    }
    return best;
  });

  function choose(id: string) {
    q = "";
    searchOpen = false;
    graph.select(id);
    canvas?.focusNode(id);
  }

  function onSearchKey(e: KeyboardEvent) {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      active = Math.min(matches.length - 1, active + 1);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      active = Math.max(0, active - 1);
    } else if (e.key === "Enter" && matches[active]) {
      e.preventDefault();
      choose(matches[active].id);
    } else if (e.key === "Escape") {
      q = "";
      (e.target as HTMLInputElement).blur();
    }
  }

  function onKey(e: KeyboardEvent) {
    if (e.key === "Escape" && graph.selected && !ui.paletteOpen) graph.select(null);
  }
</script>

<svelte:window onkeydown={onKey} />

<div class="graph">
  {#if graph.status === "loaded" && graph.nodes.length && !docsOnly}
    <GraphCanvas bind:this={canvas} variant="full" onselect={(id) => graph.select(id)} />
    {#if graph.note}<div class="g-note"><QuietNote text={graph.note} /></div>{/if}

    <div class="toolbar glass">
      <div class="search">
        <Icon name="search" size={14} />
        <input
          bind:value={q}
          onfocus={() => (searchOpen = true)}
          onblur={() => setTimeout(() => (searchOpen = false), 120)}
          oninput={() => (active = 0)}
          onkeydown={onSearchKey}
          placeholder={graphPrefs.world.search}
          aria-label="Find in the graph"
          spellcheck="false"
        />
        {#if searchOpen && matches.length}
          <div class="results" role="listbox">
            {#each matches as n, i (n.id)}
              <button type="button" role="option" aria-selected={i === active} class:active={i === active} onmousedown={() => choose(n.id)}>
                <span class="sw" style:--c={hueOf(n.type)}></span>
                <span class="truncate">{n.label}</span>
                <span class="t">{typeLabel(n.type)}</span>
              </button>
            {/each}
          </div>
        {/if}
      </div>

      <div class="docs-row">
        <label class="toggle" title="Draw each document as a dot, linked to the people, organisations and things it mentions">
          <input type="checkbox" checked={graph.showDocuments} onchange={(e) => graph.setShowDocuments((e.target as HTMLInputElement).checked)} data-testid="show-documents" />
          <span class="switch"></span>
          <span>Show documents</span>
        </label>
        {#if graph.showDocuments && graph.data?.graph.clustered?.links}
          <span class="faint small clustered" data-testid="clustered-note" title="Each thing keeps its strongest document links in the drawing; the rest are folded into a “+N documents” count on it">+{graph.data.graph.clustered.links.toLocaleString()} weaker links folded</span>
        {/if}
      </div>

      <div class="types" aria-label="Types — click to toggle, ⌥-click to show only one">
        {#each graph.typeCounts as t (t.type)}
          {@const off = graph.filters.hiddenTypes.includes(t.type)}
          <button
            type="button"
            class="type"
            class:off
            style:--c={hueOf(t.type)}
            onclick={(e) => { if (e.altKey) graph.soloType(t.type); else graph.toggleType(t.type); graph.refilter(); }}
            title="Click to toggle · ⌥-click to show only {typeLabel(t.type)}"
            aria-pressed={!off}
          >
            <span class="sw"></span>
            <span class="tl">{typeLabel(t.type)}</span>
            <span class="tc mono num">{t.count}</span>
          </button>
        {/each}
      </div>

      <div class="foot">
        {#if trustCounts.total}
          <div class="trust-legend" aria-label="How facts got into the graph">
            <span class="tchip" title="Tentative — written at once, not yet checked"><span class="lg lg--tentative"></span><span class="mono num">{trustCounts.tentative}</span><span class="sr">tentative</span></span>
            <span class="tchip" title="Added automatically"><span class="lg lg--auto"></span><span class="mono num">{trustCounts.auto + trustCounts.agent}</span><span class="sr">added automatically</span></span>
            <span class="tchip" title="Confirmed"><span class="lg lg--confirmed"><Icon name="check" size={7} stroke={2.8} /></span><span class="mono num">{trustCounts.confirmed}</span><span class="sr">confirmed</span></span>
          </div>
        {/if}
        <button type="button" class="filt" class:on={activeFilters > 0} onclick={() => (filtersOpen = !filtersOpen)} aria-expanded={filtersOpen}>
          <Icon name="sliders" size={12} />Filters{#if activeFilters}<span class="dot-n num">{activeFilters}</span>{/if}
        </button>
      </div>

      {#if filtersOpen}
        <div class="filters pop-in">
          <label class="toggle">
            <input type="checkbox" checked={graph.filters.hideIsolated} onchange={(e) => { graph.filters = { ...graph.filters, hideIsolated: (e.target as HTMLInputElement).checked }; graph.refilter(); }} />
            <span class="switch"></span>
            Hide things with no links
          </label>
          {#if conflictsShown()}
            <label class="toggle" data-tour="graph-conflicts">
              <input type="checkbox" checked={!!graph.filters.conflictIds} disabled={!conflictsStore.openCount && !graph.filters.conflictIds} onchange={(e) => toggleConflicts((e.target as HTMLInputElement).checked)} />
              <span class="switch"></span>
              Show conflicts{#if conflictsStore.openCount}<span class="cf-n mono num">{conflictsStore.openCount}</span>{/if}
            </label>
          {/if}
          <label class="toggle">
            <input type="checkbox" checked={!!graph.filters.hideTentative} onchange={(e) => { graph.filters = { ...graph.filters, hideTentative: (e.target as HTMLInputElement).checked }; graph.refilter(); }} />
            <span class="switch"></span>
            Hide tentative facts
          </label>
          <div class="slider">
            <div class="slider-head"><span>Min. connections</span><span class="mono num">{graph.filters.minDegree}</span></div>
            <input
              type="range"
              min="0"
              max={Math.min(12, maxDeg)}
              value={graph.filters.minDegree}
              oninput={(e) => { graph.filters = { ...graph.filters, minDegree: Number((e.target as HTMLInputElement).value) }; graph.refilter(); }}
              aria-label="Minimum connections"
            />
          </div>
        </div>
      {/if}

      <div class="stats mono" title={graph.counts && RC ? `${graph.counts.nodes.toLocaleString()} shown · ${RC.current.toLocaleString()} current relations${RC.ended ? ` · ${RC.ended.toLocaleString()} ended (history)` : ""} · ${graph.counts.mentions.toLocaleString()} mentions${graph.counts.weak ? ` · ${graph.counts.weak.toLocaleString()} dashed "appears in its documents" links (not relations)` : ""} in this project` : undefined}>
        <span class="num">{visibleCount.toLocaleString()}</span>{#if graph.data?.graph.matched_nodes != null && graph.data.graph.matched_nodes > visibleCount}<span class="faint">/{graph.data.graph.matched_nodes.toLocaleString()}</span>{/if} shown{#if RC}{" · "}<span class="num">{RC.current.toLocaleString()}</span> relations{/if}
        {#if graph.data?.graph.truncated}
          <button type="button" class="more" disabled={graph.loadingMore} onclick={() => graph.loadMore()}>{graph.loadingMore ? "Loading…" : `Load the next ${Math.min(1500, (graph.data.graph.matched_nodes ?? graph.data.graph.total_nodes) - graph.nodes.length).toLocaleString()}`}</button>
        {/if}
      </div>
      {#if RC?.ended || graph.endedCount}
        <div class="ended-legend" aria-label="Dash-dot lines with an end bar" title="A relationship its newest source states as over (“former”, “until 2023”) — kept as history, not counted as current">
          <span class="en" aria-hidden="true"></span>
          <span>ended — history</span>
          <span class="mono num faint">{RC?.ended || graph.endedCount}</span>
        </div>
      {/if}

      {#if subjectStore.supported !== false && SV}
        {#if subjectStore.confirmed && drawnSubject}
          <div class="about" data-testid="subject-line">
            <div class="ab-l">
              <span class="ab-k mono">About</span>
              <button type="button" class="ab-n truncate" title="Show {drawnSubject.name} in the graph" onclick={() => { graph.select(drawnSubject.entity_id); canvas?.focusNode(drawnSubject.entity_id); }}>{drawnSubject.name}</button>
            </div>
            {#if pickedAutomatically(SV)}<div class="ab-f faint" data-testid="subject-auto">Picked automatically from the documents</div>{/if}
            {#if SV.applying}<div class="ab-f faint" role="status" data-testid="subject-applying">Applying to the graph in the background…</div>{/if}
            {#if SV.forms.length}<div class="ab-f faint" title={SV.forms.join(", ")}>also called {alsoCalledLine(SV.forms)}</div>{/if}
            {#if graph.weakCount}
              <div class="weak-legend" aria-label="Dashed lines">
                <span class="wk" aria-hidden="true"></span>
                <span>{weakLinkText(drawnSubject.name)}</span>
                <span class="mono num faint">{graph.weakCount}</span>
              </div>
            {/if}
            <div class="ab-a">
              {#if undoArmed}
                <button type="button" class="lnk danger" disabled={subjectStore.busy} onclick={() => void subjectStore.undo().then(() => (undoArmed = false))}>Undo confirmation</button>
                <button type="button" class="lnk" onclick={() => (undoArmed = false)}>Keep</button>
              {:else if removeAllArmed}
                <button type="button" class="lnk danger" disabled={subjectStore.busy} onclick={() => void subjectStore.removeAllLinks().then(() => (removeAllArmed = false))}>Remove all {graph.weakCount}</button>
                <button type="button" class="lnk" onclick={() => (removeAllArmed = false)}>Keep</button>
              {:else}
                <button type="button" class="lnk" title="Make it a suggestion again and remove its dashed links" onclick={() => (undoArmed = true)}>Undo</button>
                {#if graph.weakCount}<button type="button" class="lnk" title="Stop drawing every dashed link — no fact changes" onclick={() => (removeAllArmed = true)}>Hide links</button>{/if}
              {/if}
            </div>
            {#if subjectStore.adminRequired}<div class="ab-err">Needs the admin role for this project.</div>{/if}
          </div>
        {/if}
      {/if}
    </div>


    <GraphHud shifted={!!graph.selected} />

    <div class="zoom glass">
      <button type="button" onclick={() => canvas?.zoom(1)} aria-label="Zoom in"><Icon name="zoom-in" size={15} /></button>
      <button type="button" onclick={() => canvas?.zoom(-1)} aria-label="Zoom out"><Icon name="zoom-out" size={15} /></button>
      <button type="button" onclick={() => canvas?.reset()} aria-label="Fit to screen"><Icon name="maximize" size={15} /></button>
      <button type="button" onclick={() => canvas?.relayout()} aria-label="Re-run layout" title="Re-run layout"><Icon name="refresh" size={15} /></button>
    </div>

    {#if graph.selected}
      <div class="hint mono">esc to clear focus</div>
      <Dossier id={graph.selected} onclose={() => graph.select(null)} />
    {/if}
    <EdgeInspector shifted={!!graph.selected} />
  {:else if graph.waiting}
    <Waiting retry={() => graph.retryNow()} />
  {:else if graph.status === "error"}
    <Empty icon="alert" title="Could not load the graph">
      {graph.error}
      {#snippet actions()}<button type="button" class="btn" onclick={() => graph.load(true)}><Icon name="refresh" size={14} /> Try again</button>{/snippet}
    </Empty>
  {:else if graph.status === "loaded"}
    <div class="empty-wrap">
      {#if !graph.nodes.length}
        <Empty icon="graph" title="This project has no items yet — and no documents either">
          Drop a file anywhere in this window. CanonGraph indexes it so you can ask about it immediately; the items and
          relationships found in it then appear here.
          {#snippet actions()}<button type="button" class="btn btn--primary" onclick={() => ui.go("library")}><Icon name="upload" size={14} /> Import documents</button>{/snippet}
        </Empty>
      {:else if latestRequest}
        <Empty icon="history" title="{plural(graph.nodes.length, 'document')} indexed — waiting on {agentDisplayName(latestRequest.agent, memory.agents) ?? 'an agent'}">
          Asked at {formatRequestedAt(latestRequest.at)} to read “{latestRequest.doc}”. People, companies and facts appear here as the documents are read.
          {#snippet actions()}
            <button type="button" class="btn btn--ghost" onclick={() => graph.load(true)}><Icon name="refresh" size={14} /> Refresh</button>
          {/snippet}
        </Empty>
      {:else}
        <Empty icon="graph" title="{plural(graph.nodes.length, 'document')} indexed — no items yet">
          Your documents are searchable and citable right now. Items and relationships come from a separate extraction
          step — run it from the Library.
          {#snippet actions()}<button type="button" class="btn btn--primary" onclick={() => ui.go("library")}>Open Library</button>{/snippet}
        </Empty>
      {/if}
    </div>
  {:else if graph.status === "preparing"}
    <div class="loading" role="status" aria-live="polite">
      <div class="orbit"><span></span><span></span><span></span></div>
      <div class="mono faint">{preparingText(graph.building)}</div>
      <div class="faint small">First time on a large project — it opens by itself when ready.</div>
    </div>
  {:else}
    <div class="loading">
      <div class="orbit"><span></span><span></span><span></span></div>
      <div class="mono faint">Loading the graph…</div>
    </div>
  {/if}
</div>

<style>
  .g-note {
    position: absolute;
    left: 16px;
    bottom: 12px;
    z-index: 3;
    pointer-events: none;
  }
  .foot {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 6px 4px 0;
    margin-top: 2px;
    border-top: 1px solid var(--line);
  }
  .trust-legend {
    display: flex;
    gap: 10px;
    padding-left: 4px;
  }
  .tchip {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    font-size: var(--fs-11);
    color: var(--text-1);
  }
  .sr {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip: rect(0 0 0 0);
  }
  .lg {
    width: 9px;
    height: 9px;
    border-radius: 50%;
    display: grid;
    place-items: center;
    flex: none;
  }
  .lg--tentative {
    border: 1.2px dashed var(--text-2);
  }
  .lg--auto {
    background: var(--accent);
    opacity: 0.85;
  }
  .lg--confirmed {
    background: var(--ok);
    color: var(--bg-0);
  }
  .filt {
    margin-left: auto;
    display: inline-flex;
    align-items: center;
    gap: 5px;
    height: 22px;
    padding: 0 7px;
    border-radius: calc(6px * var(--radius-scale));
    font-size: var(--fs-11);
    color: var(--text-2);
  }
  .filt:hover,
  .filt[aria-expanded="true"] {
    background: var(--bg-3);
    color: var(--text-0);
  }
  .filt.on {
    color: var(--accent);
  }
  .dot-n {
    min-width: 14px;
    height: 14px;
    padding: 0 3px;
    border-radius: calc(7px * var(--radius-scale));
    background: var(--accent);
    color: var(--text-on-accent);
    font-size: 10px;
    line-height: 14px;
    text-align: center;
  }
  .filters {
    padding-top: 2px;
  }
  .graph {
    position: absolute;
    inset: 0;
    background: var(--graph-bg);
  }
  .toolbar {
    position: absolute;
    top: 12px;
    left: 12px;
    width: 228px;
    padding: 6px;
    z-index: 10;
    display: flex;
    flex-direction: column;
    gap: 4px;
    max-height: calc(100% - 24px);
    overflow: auto;
  }
  .search {
    position: relative;
    display: flex;
    align-items: center;
    gap: 8px;
    height: 30px;
    padding: 0 9px;
    border-radius: calc(7px * var(--radius-scale));
    background: var(--bg-1);
    border: 1px solid var(--line);
    color: var(--text-2);
  }
  .search:focus-within {
    border-color: var(--accent-ring);
    box-shadow: var(--glow-focus);
  }
  .search input {
    flex: 1;
    min-width: 0;
    border: 0;
    background: none;
    color: var(--text-0);
  }
  .search input::placeholder {
    color: var(--text-2);
  }
  .results {
    position: absolute;
    top: calc(100% + 6px);
    left: -1px;
    right: -1px;
    padding: 4px;
    z-index: 5;
    background: var(--bg-2);
    border: 1px solid var(--line-strong);
    border-radius: calc(9px * var(--radius-scale));
    box-shadow: var(--shadow-3);
  }
  .results button {
    display: flex;
    align-items: center;
    gap: 8px;
    width: 100%;
    height: 30px;
    padding: 0 8px;
    border-radius: calc(6px * var(--radius-scale));
    text-align: left;
    color: var(--text-1);
  }
  .results button.active {
    background: var(--bg-3);
    color: var(--text-0);
  }
  .results .truncate {
    flex: 1;
  }
  .results .t {
    font-size: var(--fs-11);
    color: var(--text-2);
  }
  .sw {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--c);
    flex: none;
  }
  .docs-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 4px 2px 2px;
  }
  .clustered {
    font-size: var(--fs-11, 11px);
  }
  .types {
    display: grid;
    gap: 0;
    padding-top: 2px;
  }
  .type {
    display: flex;
    align-items: center;
    gap: 8px;
    height: 24px;
    padding: 0 7px;
    border-radius: calc(6px * var(--radius-scale));
    text-align: left;
    color: var(--text-0);
    transition:
      background var(--dur-1) var(--ease),
      opacity var(--dur-1) var(--ease);
  }
  .type:hover {
    background: var(--bg-3);
  }
  .type .sw {
    box-shadow: 0 0 8px var(--c);
  }
  .type.off {
    opacity: 0.4;
  }
  .type.off .sw {
    background: transparent;
    box-shadow: inset 0 0 0 1.5px var(--c);
  }
  .tl {
    flex: 1;
    font-size: var(--fs-12);
  }
  .tc {
    font-size: var(--fs-11);
    color: var(--text-2);
  }
  .toggle {
    display: flex;
    align-items: center;
    gap: 9px;
    height: 26px;
    padding: 0 7px;
    font-size: var(--fs-12);
    color: var(--text-1);
    cursor: pointer;
  }
  .toggle input {
    position: absolute;
    opacity: 0;
    pointer-events: none;
  }
  .switch {
    width: 26px;
    height: 15px;
    border-radius: var(--r-chip);
    background: var(--bg-4);
    position: relative;
    transition: background var(--dur-1) var(--ease);
  }
  .switch::after {
    content: "";
    position: absolute;
    top: 2px;
    left: 2px;
    width: 11px;
    height: 11px;
    border-radius: 50%;
    background: var(--text-1);
    transition: transform var(--dur-2) var(--ease);
  }
  .toggle input:checked + .switch {
    background: var(--accent);
  }
  .toggle input:checked + .switch::after {
    transform: translateX(11px);
    background: var(--text-on-accent);
  }
  .toggle input:focus-visible + .switch {
    box-shadow: var(--glow-focus);
  }
  .slider {
    padding: 4px 8px 6px;
  }
  .slider-head {
    display: flex;
    justify-content: space-between;
    font-size: var(--fs-12);
    color: var(--text-1);
    margin-bottom: 6px;
  }
  input[type="range"] {
    width: 100%;
    accent-color: var(--accent);
    height: 4px;
  }
  .stats {
    padding: 2px 7px 1px;
    white-space: nowrap;
    font-size: var(--fs-11);
    color: var(--text-2);
  }
  .stats .num {
    color: var(--text-1);
  }
  /* 2.7 ended relationships: the same long-dash-dot + end bar the canvas draws */
  .ended-legend {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 1px 7px 2px;
    font-size: var(--fs-11);
    color: var(--text-1);
  }
  .en {
    position: relative;
    width: 16px;
    flex: none;
    border-top: 1.5px dashed var(--graph-edge-hover);
    opacity: 0.6;
  }
  .en::after {
    content: "";
    position: absolute;
    right: 0;
    top: -4.5px;
    height: 7px;
    border-right: 1.5px solid var(--graph-edge-hover);
  }
  .more {
    display: block;
    margin-top: 4px;
    color: var(--accent);
    font-size: var(--fs-11);
  }
  .zoom {
    position: absolute;
    left: 12px;
    bottom: 12px;
    display: flex;
    padding: 3px;
    gap: 2px;
    z-index: 10;
  }
  .zoom button {
    width: 30px;
    height: 30px;
    display: grid;
    place-items: center;
    border-radius: calc(7px * var(--radius-scale));
    color: var(--text-1);
  }
  .zoom button:hover {
    background: var(--bg-3);
    color: var(--text-0);
  }
  .hint {
    position: absolute;
    left: 50%;
    top: 14px;
    transform: translateX(-50%);
    font-size: var(--fs-11);
    color: var(--text-2);
    padding: 4px 10px;
    border-radius: var(--r-chip);
    background: var(--bg-glass);
    border: 1px solid var(--line);
    z-index: 5;
  }
  .empty-wrap {
    position: absolute;
    inset: 0;
    display: grid;
    place-items: center;
  }
  .loading {
    position: absolute;
    inset: 0;
    display: grid;
    place-content: center;
    justify-items: center;
    gap: 16px;
  }
  .orbit {
    position: relative;
    width: 44px;
    height: 44px;
    animation: spin 2.4s linear infinite;
  }
  .orbit span {
    position: absolute;
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--accent);
    box-shadow: 0 0 12px var(--accent);
  }
  .orbit span:nth-child(1) {
    top: 0;
    left: 18px;
  }
  .orbit span:nth-child(2) {
    bottom: 2px;
    left: 2px;
    opacity: 0.6;
  }
  .orbit span:nth-child(3) {
    bottom: 2px;
    right: 2px;
    opacity: 0.35;
  }
  .cf-n {
    margin-left: 6px;
    padding: 0 5px;
    border-radius: var(--r-chip);
    font-size: 10px;
    color: var(--warn);
    background: var(--warn-soft);
  }
  .about {
    display: grid;
    gap: 4px;
    padding: 7px 6px 3px;
    margin-top: 2px;
    border-top: 1px solid var(--line);
    font-size: var(--fs-11);
    color: var(--text-1);
    min-width: 0;
  }
  .ab-l {
    display: flex;
    align-items: baseline;
    gap: 6px;
    min-width: 0;
  }
  .ab-k {
    font-size: 10px;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: var(--text-2);
    flex: none;
  }
  .ab-n {
    border: 0;
    background: none;
    padding: 0;
    font: inherit;
    font-size: var(--fs-12);
    font-weight: 600;
    color: var(--text-0);
    cursor: pointer;
    min-width: 0;
    text-align: left;
  }
  .ab-n:hover {
    color: var(--accent);
  }
  .ab-f {
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .weak-legend {
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
  }
  .weak-legend > span:nth-child(2) {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .wk {
    width: 16px;
    flex: none;
    border-top: 1.5px dashed var(--graph-edge-hover);
    opacity: 0.8;
  }
  .ab-a {
    display: flex;
    gap: 10px;
  }
  .lnk {
    border: 0;
    background: none;
    padding: 0;
    font: inherit;
    font-size: var(--fs-11);
    color: var(--text-2);
    cursor: pointer;
  }
  .lnk:hover:not(:disabled) {
    color: var(--accent);
  }
  .lnk.danger {
    color: var(--danger);
  }
  .ab-err {
    color: var(--warn);
  }
</style>
