<script lang="ts">
  // cg171 — Locations: a map drawn from data bundled with the app (no network, ever) beside the list
  // of sites. One dot per site, sized by headcount when it is known, else by the table rows that name
  // it (a ring when neither); a plant is a circle, an office a diamond. cg186: the map fits every dot
  // and every country named without a city (the whole world when nothing can be placed), zooms with
  // buttons, the wheel or a pinch and pans by dragging; the list is grouped by country, then the
  // countries without a city, then the values that could not be placed.
  import { tick } from "svelte";
  import SourceChip from "./SourceChip.svelte";
  import FactButton from "./FactButton.svelte";
  import { clampView, countryPoints, dotSize, drawCountries, FIT, fitProjection, groupByCountry, nothingToPlace, panBy, pinchFactor, place, sameCountry, viewTransform, zoomAt, type View } from "../../lib/geo";
  import { NOT_STATED, NOT_STATED_SHORT, parseNum, STILL_READING, type ColumnRef, type LocationMore, type Site } from "../../lib/overview";

  let { sites, more, building = false, onexclude }: { sites: Site[]; more?: LocationMore; building?: boolean; onexclude?: (c: ColumnRef, excluded: boolean) => void } = $props();
  const W = 640;
  const H = 440;
  const presence = $derived(more?.countries ?? []);
  const unplaced = $derived(more?.unplaced ?? []);

  const presenceNames = $derived(presence.map((c) => c.country));
  const proj = $derived(fitProjection(sites, W, H, 54, countryPoints(presenceNames)));
  const countries = $derived(drawCountries(proj, W, H));
  const empty = $derived(nothingToPlace(sites, presenceNames));
  const maxHc = $derived(Math.max(0, ...sites.map((s) => parseNum(s.headcount?.value) ?? 0)));
  const maxRows = $derived(Math.max(0, ...sites.map((s) => s.rows ?? 0)));
  const dots = $derived(
    sites.flatMap((s) => {
      const p = place(proj, s);
      if (!p) return [];
      const z = dotSize(parseNum(s.headcount?.value), s.rows ?? 0, maxHc, maxRows);
      return [{ s, x: p[0], y: p[1], r: z.r, known: z.basis !== "none", basis: z.basis }];
    }),
  );
  const byRows = $derived(dots.some((d) => d.basis === "rows"));
  const hasSite = (c: string) => sites.some((s) => sameCountry(s.country, c));
  const hasPresence = (c: string) => presence.some((p) => sameCountry(p.country, c));
  const groups = $derived(groupByCountry(sites.filter((s) => !s.named)));
  const named = $derived(sites.filter((s) => s.named && s.support !== "one"));
  // a name only ONE table uses may be any category of that column: listed apart, closed, not counted
  const namedOnce = $derived(sites.filter((s) => s.named && s.support === "one"));
  let onceOpen = $state(false); // cg192: its rows are made only when it is opened
  const left = $derived(more?.left_out);
  /** the distinct table columns behind a list of sources */
  const colsOf = (list: ColumnRef[] | undefined | null): ColumnRef[] => [...new Map((list ?? []).map((c) => [`${c.doc_id}|${c.sheet}|${c.column}`, c])).values()];
  let hover = $state<string | null>(null);
  let fromMap = false;
  let listEl = $state<HTMLElement | null>(null);

  // zoom and pan: a scale and a translate on one group
  let view = $state<View>(FIT);
  $effect(() => {
    void sites;
    void presence;
    view = FIT; // new places: fit them again
  });
  const k = $derived(view.k);
  const zoomBy = (f: number) => (view = zoomAt(view, f, W / 2, H / 2, W, H));
  let svgEl = $state<SVGSVGElement | null>(null);
  const pts = new Map<number, { x: number; y: number }>();
  let pinch0 = 0;
  let dragged = false;
  function local(e: PointerEvent | WheelEvent): [number, number] {
    const r = svgEl!.getBoundingClientRect();
    return [((e.clientX - r.left) / r.width) * W, ((e.clientY - r.top) / r.height) * H];
  }
  function down(e: PointerEvent) {
    pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
    dragged = false;
    if (pts.size === 2) pinch0 = dist();
    (e.currentTarget as Element).setPointerCapture?.(e.pointerId);
  }
  const dist = () => {
    const [a, b] = [...pts.values()];
    return Math.hypot(a.x - b.x, a.y - b.y);
  };
  function move(e: PointerEvent) {
    const prev = pts.get(e.pointerId);
    if (!prev) return;
    const r = svgEl!.getBoundingClientRect();
    pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pts.size === 2) {
      const d = dist();
      const [a, b] = [...pts.values()];
      const [cx, cy] = [(((a.x + b.x) / 2 - r.left) / r.width) * W, (((a.y + b.y) / 2 - r.top) / r.height) * H];
      view = zoomAt(view, pinchFactor(pinch0, d), cx, cy, W, H);
      pinch0 = d;
      dragged = true;
    } else if (pts.size === 1) {
      const dx = ((e.clientX - prev.x) / r.width) * W;
      const dy = ((e.clientY - prev.y) / r.height) * H;
      if (Math.abs(dx) + Math.abs(dy) > 0) dragged = true;
      view = panBy(view, dx, dy, W, H);
    }
  }
  function up(e: PointerEvent) {
    pts.delete(e.pointerId);
    pinch0 = 0;
  }
  /** the wheel zooms the map, not the page; a listener that may prevent the scroll */
  function wheelable(node: SVGSVGElement) {
    const on = (e: WheelEvent) => {
      e.preventDefault();
      const [x, y] = local(e);
      view = zoomAt(view, Math.exp(-e.deltaY * 0.0015), x, y, W, H);
    };
    node.addEventListener("wheel", on, { passive: false });
    return { destroy: () => node.removeEventListener("wheel", on) };
  }
  function key(e: KeyboardEvent) {
    const step = 40;
    if (e.key === "+" || e.key === "=") zoomBy(1.5);
    else if (e.key === "-") zoomBy(1 / 1.5);
    else if (e.key === "0") view = FIT;
    else if (e.key === "ArrowLeft") view = panBy(view, step, 0, W, H);
    else if (e.key === "ArrowRight") view = panBy(view, -step, 0, W, H);
    else if (e.key === "ArrowUp") view = panBy(view, 0, step, W, H);
    else if (e.key === "ArrowDown") view = panBy(view, 0, -step, W, H);
    else return;
    e.preventDefault();
  }

  async function overDot(id: string | null) {
    fromMap = id !== null;
    hover = id;
    if (id) {
      await tick();
      const row = listEl?.querySelector<HTMLElement>(`[data-site="${id}"]`);
      if (row && fromMap) row.scrollIntoView({ block: "nearest" });
    }
  }
  /** Every country that has a site is named. A label that would sit under a dot moves to just below
   * the lowest dot near the middle of the country. */
  function labelY(c: { cx: number; cy: number }): number {
    const near = dots.filter((d) => Math.hypot(d.x - c.cx, d.y - c.cy) < d.r + 26);
    return near.length ? Math.max(...near.map((d) => d.y + d.r)) + 14 : c.cy;
  }
  const hot = $derived(dots.find((d) => d.s.id === hover) ?? null);
  const labelLeft = $derived(!!hot && hot.x > W - 190);
  const total = $derived(sites.length - namedOnce.length);
</script>

  {#snippet leave(list: ColumnRef[] | undefined | null)}
    {#if onexclude}
      {#each colsOf(list) as c, ki (c.doc_id + "|" + c.sheet + "|" + c.column + "#" + ki)}
        <button type="button" class="leave" data-testid="leave-out" title="Not one of our locations: leave the “{c.column}” column out" aria-label="Not one of our locations: leave the {c.column} column of {c.sheet || 'its table'} out" onclick={() => onexclude(c, true)}>Not ours</button>
      {/each}
    {/if}
  {/snippet}

  {#snippet siteRow(s: Site)}
    <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
    <li class="row" class:on={hover === s.id} data-site={s.id} data-testid="site-row" tabindex="0" onmouseenter={() => { fromMap = false; hover = s.id; }} onmouseleave={() => (hover = null)} onfocusin={() => { fromMap = false; hover = s.id; }} onfocusout={() => (hover = null)}>
      <div class="l1">
        <span class="nm" title={s.name}>{s.name}</span><span class="co">{#if s.rows}{s.rows} {s.rows === 1 ? "row" : "rows"}{#if (s.tables ?? 0) > 1} · {s.tables} tables{/if}{/if}</span>
        <span class="hc">{#if s.headcount}<FactButton fact={s.headcount} name="{s.name} headcount" /> <span class="u">people</span>{:else if !s.rows}<span class="ns" title={building ? STILL_READING : NOT_STATED}>{building ? STILL_READING : NOT_STATED_SHORT}<span class="sr"> in the key documents</span></span>{/if}</span>
      </div>
      <div class="l2" title={s.what}>{s.what}</div>
      {#if s.placed_by === "name"}<div class="l2 note" data-testid="placed-by">Placed by the city in its name{s.country ? `, ${s.country}` : ""}</div>{/if}
      <div class="l3">
        <SourceChip source={s.source} />
        {#each (s.sources ?? []).slice(s.source.where === s.sources?.[0]?.where && s.source.doc_id === s.sources?.[0]?.doc_id ? 1 : 0) as c, ki (c.doc_id + (c.where ?? "") + "#" + ki)}<SourceChip source={c} />{/each}
        {@render leave(s.exclude)}
      </div>
    </li>
  {/snippet}

<div class="loc" data-testid="locations">
  <figure class="map-frame">
    <!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
    <svg bind:this={svgEl} use:wheelable viewBox="0 0 {W} {H}" role="group" tabindex="0" class:grab={k > 1} aria-label="Map of {total} {total === 1 ? 'site' : 'sites'}{presence.length ? ` and ${presence.length} ${presence.length === 1 ? 'country' : 'countries'} without a city` : ''}. The list beside it names every one. Plus and minus zoom, arrows move, zero fits." onpointerdown={down} onpointermove={move} onpointerup={up} onpointercancel={up} onkeydown={key}>
      <rect x="0" y="0" width={W} height={H} class="sea" />
      <g transform={viewTransform(view)}>
        <g>
          {#each countries as c, ki (c.name + "#" + ki)}
            <path d={c.d} class="land" class:has={hasSite(c.name)} class:pres={!hasSite(c.name) && hasPresence(c.name)} vector-effect="non-scaling-stroke" />
          {/each}
        </g>
        <g class="clabels" aria-hidden="true" style="font-size: {11 / k}px">
          {#each countries as c, ki (c.name + "#" + ki)}
            {#if hasSite(c.name) || hasPresence(c.name)}<text x={c.cx} y={hasSite(c.name) ? labelY(c) : c.cy} text-anchor="middle">{c.name}</text>{/if}
          {/each}
        </g>
        <g>
          {#each dots as d (d.s.id)}
            <!-- svelte-ignore a11y_no_static_element_interactions -->
            <g class="dot" class:on={hover === d.s.id} data-dot={d.s.id} onmouseenter={() => overDot(d.s.id)} onmouseleave={() => overDot(null)} aria-hidden="true">
              {#if d.s.kind === "office"}
                <rect x={d.x - (d.r * 0.85) / k} y={d.y - (d.r * 0.85) / k} width={(d.r * 1.7) / k} height={(d.r * 1.7) / k} transform="rotate(45 {d.x} {d.y})" class:ring={!d.known} vector-effect="non-scaling-stroke" />
              {:else}
                <circle cx={d.x} cy={d.y} r={d.r / k} class:ring={!d.known} vector-effect="non-scaling-stroke" />
              {/if}
            </g>
          {/each}
        </g>
        {#if hot}
          <g class="tip" aria-hidden="true" style="font-size: {13 / k}px">
            <text x={hot.x + (labelLeft ? -hot.r - 6 : hot.r + 6) / k} y={hot.y + 4 / k} text-anchor={labelLeft ? "end" : "start"}>{hot.s.name}</text>
          </g>
        {/if}
      </g>
      {#if empty}
        <text class="none" x={W / 2} y={H / 2} text-anchor="middle" data-testid="map-empty">No location could be placed on the map yet.</text>
      {/if}
    </svg>
    <div class="zoom" role="group" aria-label="Zoom the map">
      <button type="button" class="zb" aria-label="Zoom in" data-testid="zoom-in" onclick={() => zoomBy(1.5)}>+</button>
      <button type="button" class="zb" aria-label="Zoom out" data-testid="zoom-out" onclick={() => zoomBy(1 / 1.5)} disabled={k <= 1}>&minus;</button>
      <button type="button" class="zb fit" aria-label="Fit the map to every place" data-testid="zoom-fit" onclick={() => (view = FIT)} disabled={k <= 1}>Fit</button>
    </div>
    <figcaption class="legend">
      <span><svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><circle cx="6" cy="6" r="4.5" class="lg" /></svg>Plant or site</span>
      <span><svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><rect x="2" y="2" width="8" height="8" transform="rotate(45 6 6)" class="lg" /></svg>Office</span>
      <span><svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><circle cx="6" cy="6" r="4.5" class="lg ring" /></svg>Nothing to size it by</span>
      {#if presence.length}<span><svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><rect x="1" y="1" width="10" height="10" class="lg pres" /></svg>Country named, no city</span>{/if}
      <span class="faint">{byRows ? "Dot size shows headcount, or the number of table rows where none is stated" : "Dot size shows headcount"}</span>
    </figcaption>
  </figure>

  <div class="side" bind:this={listEl}>
    <ul class="list" aria-label="Sites ({total})">
      {#each groups as g, ki (g.country + "#" + ki)}
        <li class="grp" data-testid="site-group"><span class="gn">{g.country}</span><span class="gc">{g.sites.length} {g.sites.length === 1 ? "site" : "sites"}{#if g.rows} · {g.rows} {g.rows === 1 ? "row" : "rows"}{/if}</span></li>
        {#each g.sites as s (s.id)}{@render siteRow(s)}{/each}
      {/each}
      {#if named.length}
        <li class="grp" data-testid="site-group-named"><span class="gn">Sites named in the tables</span><span class="gc">{named.length} {named.length === 1 ? "site" : "sites"}</span></li>
        {#each named as s (s.id)}{@render siteRow(s)}{/each}
      {/if}
    </ul>

    {#if namedOnce.length}
      <details class="sec once" data-testid="sites-named-once" bind:open={onceOpen}>
        <summary>{namedOnce.length} more {namedOnce.length === 1 ? "name" : "names"} from one table only</summary>
        <p class="faint note">Each of these is named in a single table, in a column headed like a site or location. They may be sites or another kind of category, so they are not counted above.</p>
        {#if onceOpen}<ul class="list">{#each namedOnce as s (s.id)}{@render siteRow(s)}{/each}</ul>{/if}
      </details>
    {/if}

    {#if presence.length}
      <section class="sec" aria-label="Countries without a city" data-testid="countries-only">
        <h4>Countries without a city</h4>
        <ul class="plain">
          {#each presence as c, ki (c.iso + "#" + ki)}
            <li class="crow"><span class="nm">{c.country}</span><span class="co">{c.rows} {c.rows === 1 ? "row" : "rows"}</span>{#if c.sources[0]}<SourceChip source={c.sources[0]} />{/if}{@render leave(c.exclude)}</li>
          {/each}
        </ul>
      </section>
    {/if}

    {#if unplaced.length}
      <details class="sec" data-testid="unplaced">
        <summary>{unplaced.length + (more?.unplaced_more ?? 0)} {unplaced.length + (more?.unplaced_more ?? 0) === 1 ? "value" : "values"} could not be placed</summary>
        <ul class="plain">
          {#each unplaced as u, ki (u.value + "#" + ki)}
            <li class="crow"><span class="nm" title={u.value}>{u.value}</span><span class="co">{u.rows} {u.rows === 1 ? "row" : "rows"}</span>{#if u.source}<SourceChip source={u.source} />{/if}{@render leave(u.exclude ? [u.exclude] : [])}</li>
          {/each}
        </ul>
        {#if more?.unplaced_more}<p class="faint">and {more.unplaced_more} more</p>{/if}
      </details>
    {/if}
    {#if left && (left.excluded.length || left.other_parties)}
      <section class="sec" data-testid="left-out" aria-label="Left out of the locations">
        {#if left.excluded.length}
          <div class="crow"><span>{left.excluded.length} {left.excluded.length === 1 ? "column" : "columns"} left out</span>
            {#each left.excluded as c, ki (c.doc_id + "|" + c.sheet + "|" + c.column + "#" + ki)}<button type="button" class="leave" data-testid="undo-left-out" aria-label="Undo: put the {c.column} column of {c.sheet || 'its table'} back" title="{c.document}{c.sheet ? ' · ' + c.sheet : ''} · {c.column}" onclick={() => onexclude?.(c, false)}>Undo · {c.column}</button>{/each}
          </div>
        {/if}
        {#if left.other_parties}<p class="faint">{left.other_parties} {left.other_parties === 1 ? "table" : "tables"} listing customers, vendors or other parties {left.other_parties === 1 ? "was" : "were"} not counted.</p>{/if}
      </section>
    {/if}
  </div>
</div>

<style>
  .loc { container-type: inline-size; display: grid; grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr); gap: 14px; align-items: start; }
  @container (max-width: 760px) { .loc { grid-template-columns: minmax(0, 1fr); } }
  .map-frame { margin: 0; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); overflow: hidden; display: grid; }
  .map-frame > svg { display: block; width: 100%; height: auto; overflow: hidden; }
  .sea { fill: var(--bg-1); }
  .land { fill: var(--bg-3); stroke: var(--bg-1); stroke-width: 0.7; }
  .land.has { fill: var(--bg-4); stroke: var(--line-strong); }
  .land.pres { fill: var(--accent-soft, var(--bg-4)); stroke: var(--accent); stroke-opacity: 0.6; }
  .none { fill: var(--text-1); font-size: 14px; }
  .map-frame { position: relative; }
  .map-frame > svg { touch-action: none; cursor: default; }
  .map-frame > svg.grab { cursor: grab; }
  .map-frame > svg:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: -2px; }
  .zoom { position: absolute; top: 8px; right: 8px; display: grid; gap: 4px; }
  .zb { min-width: 30px; height: 30px; border: 1px solid var(--line-strong); border-radius: var(--r-small); background: var(--bg-2); color: var(--text-0); font-size: var(--fs-15); cursor: pointer; line-height: 1; padding: 0 6px; }
  .zb.fit { font-size: var(--fs-12); }
  .zb:hover:not(:disabled) { background: var(--bg-3); }
  .zb:disabled { opacity: 0.45; cursor: default; }
  .zb:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 1px; }
  .lg.pres { fill: var(--accent-soft, var(--bg-4)); stroke: var(--accent); stroke-opacity: 0.6; }
  .side { display: grid; gap: 10px; min-width: 0; align-content: start; }
  .grp { display: flex; justify-content: space-between; gap: 8px; padding: 6px 14px; background: var(--bg-2); border-bottom: 1px solid var(--line); font-size: var(--fs-12); color: var(--text-1); }
  .gn { font-weight: 600; color: var(--text-0); }
  .sec { border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); padding: 8px 14px; font-size: var(--fs-12); }
  .sec h4 { margin: 0 0 4px; font-size: var(--fs-12); color: var(--text-1); font-weight: 600; }
  .sec summary { cursor: pointer; color: var(--text-1); }
  .plain { list-style: none; margin: 6px 0 0; padding: 0; display: grid; gap: 4px; }
  .crow { display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap; min-width: 0; }
  .faint { color: var(--text-2); }
  .leave { border: 1px solid var(--line); background: var(--bg-2); color: var(--text-1); border-radius: var(--r-small); padding: 1px 7px; font-size: var(--fs-11); cursor: pointer; }
  .leave:hover { background: var(--bg-3); color: var(--text-0); }
  .leave:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 1px; }
  .l2.note { color: var(--text-2); font-style: italic; }
  @media (prefers-reduced-motion: reduce) { .dot circle, .dot rect { transition: none; } }
  .clabels text { font-size: 11px; fill: var(--text-2); letter-spacing: 0.06em; text-transform: uppercase; pointer-events: none; paint-order: stroke; stroke: var(--bg-1); stroke-width: 3px; stroke-linejoin: round; }
  .dot circle, .dot rect { fill: var(--accent); fill-opacity: 0.82; stroke: var(--bg-0); stroke-width: 1.5; transition: fill-opacity var(--dur-1) var(--ease); }
  .dot .ring { fill: var(--bg-1); fill-opacity: 1; stroke: var(--accent); stroke-width: 2; }
  .dot.on circle, .dot.on rect { fill-opacity: 1; stroke: var(--text-0); stroke-width: 2.5; }
  .dot { cursor: default; }
  .tip text { font-size: 13px; font-weight: 600; fill: var(--text-0); paint-order: stroke; stroke: var(--bg-1); stroke-width: 4px; stroke-linejoin: round; pointer-events: none; }
  .legend { display: flex; flex-wrap: wrap; gap: 6px 16px; padding: 8px 12px; border-top: 1px solid var(--line); font-size: var(--fs-12); color: var(--text-1); }
  .legend span { display: inline-flex; align-items: center; gap: 6px; }
  .lg { fill: var(--accent); fill-opacity: 0.82; }
  .lg.ring { fill: var(--bg-1); fill-opacity: 1; stroke: var(--accent); stroke-width: 1.8; }
  .list { list-style: none; margin: 0; padding: 0; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); max-height: 520px; overflow-y: auto; min-width: 0; }
  .row { display: grid; gap: 3px; padding: 10px 14px; border-bottom: 1px solid var(--line); border-left: 3px solid transparent; min-width: 0; }
  .row:last-child { border-bottom: 0; }
  .row.on { background: var(--bg-2); border-left-color: var(--accent); }
  .row:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: -2px; }
  .l1 { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; gap: 8px; align-items: baseline; }
  .nm { font-size: var(--fs-13); font-weight: 600; color: var(--text-0); max-width: 220px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .co { font-size: var(--fs-12); color: var(--text-1); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .hc { font-size: var(--fs-15); text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
  .u { font-size: var(--fs-11); color: var(--text-2); font-weight: 400; }
  .ns { color: var(--text-2); font-style: italic; font-size: var(--fs-12); }
  .l2 { font-size: var(--fs-12); color: var(--text-1); display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
  .l3 { min-width: 0; }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
</style>
