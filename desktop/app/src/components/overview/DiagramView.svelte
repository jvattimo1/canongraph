<script lang="ts">
  // cg324 — a diagram, drawn here as SVG from plain structured data (no outside library, nothing fetched, nothing leaves
  // the Mac). The layout is `lib/diagramLayout.ts` (pure, tested). Each box that cites a source is a button that opens
  // it; every box is reachable by keyboard. Colours are the app's own, so it reads in light and dark.
  import { layoutDiagram } from "../../lib/diagramLayout";
  import { outline, type Cite, type Diagram } from "../../lib/workspace";
  import { ui } from "../../lib/stores/ui.svelte";
  import { library } from "../../lib/stores/library.svelte";

  let { diagram }: { diagram: Diagram } = $props();
  const d = $derived(layoutDiagram(diagram));
  const marker = `arw-${Math.random().toString(36).slice(2, 8)}`;
  const sourceOf = (at: number): (Cite & { gap?: boolean }) | undefined => (diagram.type === "matrix" ? diagram.items?.[at]?.source : diagram.nodes?.[at]?.source);
  const gapOf = (at: number): boolean => !!(diagram.type === "matrix" ? diagram.items?.[at]?.gap : diagram.nodes?.[at]?.gap);
  function open(c: Cite) {
    ui.go("library", c.doc_id);
    void library.openDetail(c.doc_id, c.start ?? undefined, c.end ?? undefined);
  }
  function key(e: KeyboardEvent, c: Cite | undefined) {
    if (c && (e.key === "Enter" || e.key === " ")) {
      e.preventDefault();
      open(c);
    }
  }
  const words = $derived(outline(diagram));
</script>

<figure class="dg" data-testid="diagram-view" data-type={d.type}>
  {#if diagram.title}<figcaption>{diagram.title}</figcaption>{/if}
  <div class="sc">
    <svg viewBox="0 0 {d.width} {d.height}" width={d.width} height={d.height} role="group" aria-label={words}>
      <title>{words}</title>
      <defs>
        <marker id={marker} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" class="head" /></marker>
      </defs>
      {#each d.lanes as l (l.id)}
        <g class="lane"><rect x="0" y={l.y} width={d.width} height={l.h} /><text x="12" y={l.y + l.h / 2} dominant-baseline="middle">{l.label}</text></g>
      {/each}
      {#if d.square}
        <g class="sq">
          <rect x={d.square.x} y={d.square.y} width={d.square.side} height={d.square.side} />
          <line x1={d.square.x + d.square.side / 2} y1={d.square.y} x2={d.square.x + d.square.side / 2} y2={d.square.y + d.square.side} />
          <line x1={d.square.x} y1={d.square.y + d.square.side / 2} x2={d.square.x + d.square.side} y2={d.square.y + d.square.side / 2} />
          <text class="ax" x={d.square.x + d.square.side / 2} y={d.square.y + d.square.side + 28} text-anchor="middle">{diagram.x?.label} ({diagram.x?.low} to {diagram.x?.high})</text>
          <text class="ax" transform="translate(12 {d.square.y + d.square.side / 2}) rotate(-90)" text-anchor="middle">{diagram.y?.label} ({diagram.y?.low} to {diagram.y?.high})</text>
        </g>
      {/if}
      {#each d.arrows as a, k (k)}
        <g class="arrow" class:back={a.back}>
          <path d={a.d} marker-end="url(#{marker})" data-testid="arrow" />
          {#if a.label}<text x={a.lx} y={a.ly} text-anchor="middle">{a.label}</text>{/if}
        </g>
      {/each}
      {#each d.boxes as b (b.id)}
        {@const src = sourceOf(b.at)}
        <g class="box" class:src={!!src} transform="translate({b.x} {b.y})" role={src ? "button" : "group"} tabindex={src ? 0 : -1} aria-label={b.label + (src ? `. Opens its source: ${src.name ?? src.doc_id}` : "")} onclick={() => src && open(src)} onkeydown={(e) => key(e, src)} data-testid="box">
          <rect width={b.w} height={b.h} rx="6" />
          {#each b.lines as ln, i (i)}<text x={b.w / 2} y={b.h / 2 + (i - (b.lines.length - 1) / 2) * 14} text-anchor="middle" dominant-baseline="middle">{ln}</text>{/each}
          {#if src}<circle cx={b.w - 7} cy="7" r="3.5" class="dot" />{/if}
          {#if gapOf(b.at)}<text x={b.w - 4} y={b.h + 11} text-anchor="end" class="gaptxt">source removed</text>{/if}
        </g>
      {/each}
    </svg>
  </div>
</figure>

<style>
  .dg { margin: 0; display: grid; gap: 6px; min-width: 0; }
  figcaption { font-size: var(--fs-13); font-weight: 600; color: var(--text-0); }
  .sc { overflow: auto; max-width: 100%; }
  /* drawn at its own size (1 drawing unit = 1 screen pixel), so the labels stay 12 to 13 px whatever the box count; a diagram
     wider than its column scrolls sideways inside this card rather than shrinking the text */
  svg { display: block; flex: none; font-family: inherit; }
  .lane rect { fill: var(--bg-1); stroke: var(--line); }
  .lane:nth-of-type(even) rect { fill: var(--bg-0); }
  .lane text { fill: var(--text-2); font-size: 12px; font-weight: 600; }
  .sq rect { fill: var(--bg-1); stroke: var(--line-strong); }
  .sq line { stroke: var(--line); stroke-dasharray: 4 4; }
  .ax { fill: var(--text-2); font-size: 12px; }
  .arrow path { fill: none; stroke: var(--text-2); stroke-width: 1.4; }
  .arrow.back path { stroke-dasharray: 5 3; }
  .arrow text { fill: var(--text-1); font-size: 12px; paint-order: stroke; stroke: var(--bg-0); stroke-width: 3px; }
  .head { fill: var(--text-2); }
  .box rect { fill: var(--bg-2); stroke: var(--line-strong); }
  .box text { fill: var(--text-0); font-size: 12px; }
  .box.src { cursor: pointer; }
  .box.src rect { stroke: var(--evidence-text); }
  .box.src:hover rect { fill: var(--evidence-softer); }
  .box:focus-visible { outline: none; }
  .box:focus-visible rect { stroke: var(--accent); stroke-width: 2.5; }
  .dot { fill: var(--evidence-text); }
  .gaptxt { fill: var(--text-2) !important; font-size: 12px !important; font-style: italic; }
</style>
