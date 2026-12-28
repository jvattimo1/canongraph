<script lang="ts">
  import { conflictsStore } from "../lib/stores/conflicts.svelte";
  import { conflictsShown } from "../lib/features";
  // The WebGL graph (sigma.js v3 + graphology). Used full-bleed by Graph and as the live pane in Ask.
  //
  // SECURITY: labels are drawn by sigma onto <canvas> — they never enter the DOM, so an entity name
  // that looks like markup stays inert. Keep that property: do not render labels as elements.
  import { onDestroy, onMount, untrack } from "svelte";
  import Graph from "graphology";
  import Sigma from "sigma";
  import louvain from "graphology-communities-louvain";
  import { graph as store, applyFilters } from "../lib/stores/graph.svelte";
  import { memory } from "../lib/stores/memory.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { neighborhood, nodeSize } from "../lib/graph/focus";
  import { convexHull, centroid, type Pt } from "../lib/graph/hull";
  import { LayoutRunner } from "../lib/graph/layout";
  import * as cache from "../lib/graph/layoutCache";
  import { readGraphTheme, withAlpha, mix, applyWorld, type WorldTheme } from "../lib/theme";
  import { graphPrefs } from "../lib/stores/graphprefs.svelte";
  import { library } from "../lib/stores/library.svelte";
  import { AmbientLayer } from "../lib/graph/ambient";
  import { clusterLayout, radialLayout, timelineLayout, ease, type ModeNode, type Positions } from "../lib/graph/modes";
  import { hexA, rgb, rgba } from "../lib/worlds";
  import { isWeakEdge, WEAK_STYLE } from "../lib/subject";
  import TrustBadge from "./TrustBadge.svelte";
  import { subjectStore } from "../lib/stores/subject.svelte";
  import { edgeCard, edgeStyleKind, endCap, ENDED_STYLE, pickEdge, READ_FADE, READ_STYLE, readFaded, segVisible, SUPERSEDES_STYLE, TENTATIVE_STYLE, weakRemoveTarget, type EdgeCard, type Seg } from "../lib/graph/edges";

  interface Props {
    /** "full" = Graph screen; "pane" = Ask's side pane (no community labels, gentler chrome) */
    variant?: "full" | "pane";
    /** seeds lit with their neighbourhood (Ask's cited entities); null = no spotlight */
    spotlight?: string[] | null;
    spotlightHops?: number;
    /** entities pulsing right now (the hovered citation card) */
    pulse?: string[] | null;
    /** bump to play the "answer landed" flourish over the spotlight */
    flourish?: number;
    showHulls?: boolean;
    onselect?: (id: string | null) => void;
  }

  let {
    variant = "full",
    spotlight = null,
    spotlightHops = 1,
    pulse = null,
    flourish = 0,
    showHulls = true,
    onselect,
  }: Props = $props();

  let container: HTMLDivElement;
  let renderer: Sigma | null = null;
  let g: Graph | null = null;
  let layout: LayoutRunner | null = null;
  let hullCanvas: HTMLCanvasElement | null = null;
  // 2.1 trust: tentative edges drawn dashed + dashed node rings (under the nodes), and a small
  // check on confirmed nodes (above them). Sigma draws neither natively.
  let trustCanvas: HTMLCanvasElement | null = null;
  let markCanvas: HTMLCanvasElement | null = null;
  let theme: WorldTheme | null = null;
  // Worlds: the atmosphere canvas behind the WebGL graph, and two 2D layers for the world's node
  // treatment — a glow layer under the nodes (bloom) and a shape layer over them (hex / glyph /
  // metallic bevel). Default draws none of these.
  let ambCanvas: HTMLCanvasElement | undefined = $state();
  let ambient: AmbientLayer | null = null;
  let glowCanvas: HTMLCanvasElement | null = null;
  let shapeCanvas: HTMLCanvasElement | null = null;
  // 2.2b per-world edges: Beach's soft gradients, Matrix's travelling pulses, Forerunner's HUD ticks
  let edgeCanvas: HTMLCanvasElement | null = null;
  let edgeRaf = 0;
  let edgeLast = 0;
  let edgeMs = 0;
  const W = $derived(graphPrefs.world);
  const worlded = $derived(W.id !== "default");
  /** force positions kept while another layout mode is shown, so Force comes back as it was */
  let forcePos: Map<string, [number, number]> | null = null;
  let modeAxis: { t: number; x: number }[] | null = null;
  let tweenRaf = 0;
  let appliedMode: string = "force";
  let axisLabels: Map<number, string> | null = null;
  let hoveredNode: string | null = null;
  let communities: Map<number, { members: string[]; label: string }> = new Map();
  let hullCache: { color: string; pts: Pt[]; label: string; size: number }[] = [];
  let hullDirty = true;
  let prunedAdj: Map<string, Set<string>> = new Map();
  let lit: Map<string, number> | null = null;
  /** select = a clicked node and its 1–2 hops; spot = Ask's cited seeds, neighbours only as context */
  let litMode: "select" | "spot" = "select";
  let hoverLit: Map<string, number> | null = null;
  /** the hovered citation card's own entities: they take the stage while the pointer is on the card */
  let pulseLit: Map<string, number> | null = null;
  let pulses = new Map<string, number>(); // node → start time
  let sweepStart = 0;
  let sweepOrder = new Map<string, number>(); // node → BFS order for the edge light sweep
  let raf = 0;
  let destroyed = false;
  let builtVersion = -1;
  let layoutInfo = $state<{ running: boolean; ms: number; ticks: number }>({ running: false, ms: 0, ticks: 0 });

  const PULSE_MS = 720;
  const SWEEP_MS = 900;

  function motion(): boolean {
    return !ui.motionReduced;
  }

  // ---- build ------------------------------------------------------------------------------------

  function build() {
    if (!container || destroyed) return;
    const data = store.data;
    graphPrefs.sync();
    theme = applyWorld(readGraphTheme(), graphPrefs.world);
    const deg = store.degree;
    const { nodes, edges } = applyFilters(store.nodes, store.edges, deg, store.filters);

    layout?.kill();
    layout = null;
    const positions = cache.load(memory.active);
    const coverage = cache.coverage(positions, nodes.map((n) => n.id));

    const next = new Graph({ type: "undirected", multi: false, allowSelfLoops: false });
    const n = nodes.length;
    nodes.forEach((node, i) => {
      const p = positions[node.id];
      // Golden-angle spiral for fresh nodes: deterministic, and far better seeded than random.
      const r = 12 * Math.sqrt(i + 1);
      const a = i * 2.39996;
      next.addNode(node.id, {
        x: p ? p[0] : r * Math.cos(a),
        y: p ? p[1] : r * Math.sin(a),
        size: sizeFor(deg.get(node.id) ?? 0),
        label: node.label,
        color: nodeColor(node.type),
        ntype: node.type,
        degree: deg.get(node.id) ?? 0,
        trust: node.trust ?? null,
        // reading's map (canongraph/readmap.py): a tagger name it called noise, or a second node
        // for a thing another node already stands for, is drawn faint and unlabelled
        faded: readFaded(node.props),
      });
    });
    for (const e of edges) {
      if (isWeakEdge(e)) continue;
      if (e.from === e.to || !next.hasNode(e.from) || !next.hasNode(e.to)) continue;
      next.mergeEdge(e.from, e.to, {
        rel: e.rel, kind: e.kind, size: e.kind === "mention" ? 0.5 : e.kind === "read" ? READ_STYLE.width : 0.8, trust: e.trust ?? null,
        statement: e.statement ?? null,
        // 2.7: the edge's direction (the graph is undirected), its end state and source date — the
        // hover card and the HISTORY style read these
        src: e.from, dst: e.to, ended: e.ended ?? null, as_of: e.as_of ?? null, source_count: e.source_count ?? null,
        // W1: a document link's strength (how many passages name the entity) softens its pull in the
        // layout and thickens its line a little; W2 reads `kind`/`rel` to open the inspector
        ...(e.kind === "mention" ? { weight: Math.min(1, 0.25 + 0.1 * Math.log2(1 + (e.weight ?? 1))), size: Math.min(1.4, 0.5 + 0.12 * Math.log2(1 + (e.weight ?? 1))) } : {}),
      });
    }
    // Communities from FACTS only: a weak link ("appears in the subject's documents") must not
    // pull every isolated node into the subject's hull.
    computeCommunities(next);
    // cg26 weak links: added after the communities, never over a real edge (mergeEdge would turn a
    // fact into a weak link), with a light layout weight so they nudge isolated nodes toward the
    // subject without collapsing the hub.
    for (const e of edges) {
      if (!isWeakEdge(e) || e.from === e.to || !next.hasNode(e.from) || !next.hasNode(e.to) || next.hasEdge(e.from, e.to)) continue;
      next.addEdge(e.from, e.to, { rel: e.rel, kind: "weak", size: WEAK_STYLE.width, weight: WEAK_STYLE.layoutWeight, documents: e.documents ?? null, src: e.from, dst: e.to, as_of: e.as_of ?? null });
    }
    // newcomers next to a cached neighbour, so a refresh reads as growth, not a reshuffle
    if (coverage > 0 && coverage < 1) {
      next.forEachNode((id, attr) => {
        if (positions[id]) return;
        const nb = next.neighbors(id).find((x) => positions[x]);
        if (nb) {
          const [x, y] = positions[nb];
          next.mergeNodeAttributes(id, { x: x + (Math.random() - 0.5) * 20, y: y + (Math.random() - 0.5) * 20 });
        }
        void attr;
      });
    }

    g = next;
    hideEdgeCard();

    if (!renderer) {
      renderer = new Sigma(next, container, settings());
      hullCanvas = renderer.createCanvas("hulls", { beforeLayer: "edges" }) as HTMLCanvasElement;
      edgeCanvas = renderer.createCanvas("worldEdges", { beforeLayer: "nodes" }) as HTMLCanvasElement;
      glowCanvas = renderer.createCanvas("worldGlow", { beforeLayer: "nodes" }) as HTMLCanvasElement;
      shapeCanvas = renderer.createCanvas("worldShapes", { beforeLayer: "labels" }) as HTMLCanvasElement;
      trustCanvas = renderer.createCanvas("trust", { beforeLayer: "nodes" }) as HTMLCanvasElement;
      markCanvas = renderer.createCanvas("trustMarks", { beforeLayer: "labels" }) as HTMLCanvasElement;
      wireEvents(renderer);
    } else {
      renderer.setGraph(next);
      renderer.setSettings(settings());
    }
    prunedAdj = pruneAdjacency(store.adjacency, next);
    hullDirty = true;
    builtVersion = store.version;
    recomputeLit();
    syncEdgeLoop();

    const mode = graphPrefs.prefs.layout;
    forcePos = null;
    appliedMode = "force";
    if (mode !== "force" && n > 1) {
      // a non-force mode needs force positions to come back to: settle quietly first if unknown
      if (coverage < 0.9 && !graphPrefs.prefs.freeze) startLayout(false, () => applyMode(mode, false));
      else applyMode(mode, false);
    } else if (graphPrefs.prefs.freeze) {
      store.layoutState = "settled";
      fitTo(null, false);
    } else if (n > 1 && coverage < 0.9) startLayout(false);
    else if (n > 1 && coverage < 1) startLayout(true);
    else {
      store.layoutState = "settled";
      fitTo(null, false);
    }
  }

  // ---- worlds: node size, colour, and the world's node treatment -----------------------------

  function sizeFor(degree: number): number {
    // shaped worlds (hex / glyph / metallic / bloom) need a bigger body for the shape to read
    const k = theme && theme.world.id !== "default" ? 1.2 : 1;
    const base = (variant === "pane" ? 2.6 : 3.2) * k;
    if (graphPrefs.prefs.size === "uniform") return base * 1.7;
    return nodeSize(degree, base, variant === "pane" ? 1.3 : 1.55);
  }

  /** hex/glyph/metallic worlds draw their shape on top — the WebGL disc becomes a translucent body */
  function nodeColor(type: string): string {
    const hue = theme!.type(type);
    const st = theme!.world.nodeStyle;
    // sigma's disc is opaque: a dark body in the type's hue, so the bright shape drawn over it reads
    if (st === "line" || st === "glyph" || st === "metallic") return mix(hue, theme!.bg, st === "glyph" ? 0.78 : 0.68);
    return hue;
  }

  function hexPath(ctx: CanvasRenderingContext2D, x: number, y: number, rad: number) {
    ctx.beginPath();
    for (let i = 0; i < 6; i++) {
      const a = Math.PI / 6 + (i * Math.PI) / 3;
      if (i) ctx.lineTo(x + Math.cos(a) * rad, y + Math.sin(a) * rad);
      else ctx.moveTo(x + Math.cos(a) * rad, y + Math.sin(a) * rad);
    }
    ctx.closePath();
  }

  /** The world's node treatment, drawn after each render over (shapes) and under (glow) the nodes. */
  function drawWorld() {
    if (!renderer || !g || !theme || !glowCanvas || !shapeCanvas) return;
    const t0w = performance.now();
    const { width, height } = renderer.getDimensions();
    const dpr = window.devicePixelRatio || 1;
    const gctx = fitCanvas(glowCanvas, width, height, dpr);
    const sctx = fitCanvas(shapeCanvas, width, height, dpr);
    const w = theme.world;
    if (modeAxis && graphPrefs.prefs.layout === "timeline") drawAxis(sctx, height);
    (window as unknown as { __cgWorldDraw: unknown }).__cgWorldDraw = { world: w.id, style: w.nodeStyle };
    if (w.id === "default") return;
    const ratio = renderer.getCamera().ratio;
    let drawn = 0;
    const focusMap = hoverLit ?? pulseLit ?? lit;
    const st = w.nodeStyle;
    const t = performance.now() / 1000;
    const many = g.order > 1200;
    g.forEachNode((id, attr) => {
      const d = renderer!.getNodeDisplayData(id);
      if (!d || d.hidden) return;
      const r = renderer!.scaleSize(d.size, ratio);
      if (r < (many ? 3.2 : 2)) return;
      const p = renderer!.framedGraphToViewport(d);
      if (p.x < -30 || p.y < -30 || p.x > width + 30 || p.y > height + 30) return;
      const hue = theme!.type(String(attr.ntype));
      const faded = focusMap ? !focusMap.has(id) : false;
      const sel = id === store.selected || id === hoveredNode;
      const a = faded ? 0.12 : 1;
      if (st === "bloom") {
        drawn++;
        const rr = r * (sel ? 3.4 : 2.6);
        const gr = gctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, rr);
        gr.addColorStop(0, hexA(hue, 0.42 * a));
        gr.addColorStop(1, hexA(hue, 0));
        gctx.fillStyle = gr;
        gctx.fillRect(p.x - rr, p.y - rr, rr * 2, rr * 2);
        if (sel) {
          sctx.strokeStyle = rgb(w.sel);
          sctx.lineWidth = 1.6;
          sctx.beginPath();
          sctx.arc(p.x, p.y, r + 5, 0, 7);
          sctx.stroke();
        }
        return;
      }
      const R = r * 1.3 + 1.2;
      drawn++;
      sctx.globalAlpha = a;
      if (st === "line") {
        if (!many && !faded) {
          sctx.shadowColor = hue;
          sctx.shadowBlur = sel ? 14 : 6;
        }
        hexPath(sctx, p.x, p.y, R);
        sctx.lineWidth = sel ? 2 : 1.3;
        sctx.strokeStyle = sel ? rgb(w.sel) : hue;
        sctx.stroke();
        sctx.shadowBlur = 0;
        sctx.fillStyle = sel ? w.selDot : w.nodeDot;
        sctx.beginPath();
        sctx.arc(p.x, p.y, Math.max(1.1, r * 0.17), 0, 7);
        sctx.fill();
        if (sel) reticle(sctx, p.x, p.y, R + 6, t);
      } else if (st === "glyph") {
        if (!many && !faded) {
          sctx.shadowColor = hue;
          sctx.shadowBlur = sel ? 12 : 4;
        }
        hexPath(sctx, p.x, p.y, R);
        sctx.lineWidth = sel ? 1.7 : 1;
        sctx.strokeStyle = sel ? rgb(w.sel) : hue;
        sctx.stroke();
        sctx.shadowBlur = 0;
        const cs = Math.max(1.3, r * 0.2);
        sctx.fillStyle = sel ? w.selDot : w.nodeDot;
        sctx.fillRect(p.x - cs, p.y - cs, cs * 2, cs * 2);
        if (sel) reticle(sctx, p.x, p.y, R + 6, t);
      } else if (st === "metallic") {
        sctx.lineWidth = 1;
        hexPath(sctx, p.x - 0.7, p.y - 0.7, R);
        sctx.strokeStyle = hexA(w.metalHi ?? w.label_, 0.6);
        sctx.stroke();
        hexPath(sctx, p.x + 0.7, p.y + 0.7, R);
        sctx.strokeStyle = hexA(w.metalLo ?? w.edge, 0.6);
        sctx.stroke();
        hexPath(sctx, p.x, p.y, R);
        sctx.lineWidth = sel ? 1.8 : 1.3;
        sctx.strokeStyle = sel ? rgb(w.sel) : hue;
        sctx.stroke();
        sctx.fillStyle = sel ? w.selDot : w.nodeDot;
        sctx.beginPath();
        sctx.arc(p.x, p.y, Math.max(1.1, r * 0.16), 0, 7);
        sctx.fill();
        if (sel) reticle(sctx, p.x, p.y, R + 6, t);
      }
    });
    sctx.globalAlpha = 1;
    (window as unknown as { __cgWorldDraw: unknown }).__cgWorldDraw = { world: w.id, style: st, drawn, ratio, ms: Math.round((performance.now() - t0w) * 100) / 100 };
  }

  function reticle(ctx: CanvasRenderingContext2D, x: number, y: number, rad: number, t: number) {
    const w = theme!.world;
    const rot = (graphPrefs.motion ? t * 0.4 : 0) + Math.PI / 6;
    ctx.save();
    ctx.strokeStyle = rgba(w.sel, 0.85);
    ctx.lineWidth = 1.1;
    ctx.beginPath();
    for (let i = 0; i < 6; i++) {
      const a = rot + (i * Math.PI) / 3;
      const px = x + Math.cos(a) * rad;
      const py = y + Math.sin(a) * rad;
      if (i) ctx.lineTo(px, py);
      else ctx.moveTo(px, py);
    }
    ctx.closePath();
    ctx.stroke();
    ctx.restore();
  }

  function drawAxis(ctx: CanvasRenderingContext2D, height: number) {
    if (!renderer || !modeAxis || !theme) return;
    const fmt = (rank: number) => axisLabels?.get(rank) ?? String(rank);
    ctx.save();
    ctx.font = `500 10px ${theme.fontMono}`;
    ctx.textAlign = "center";
    let lastX = -1e9;
    for (const tick of modeAxis) {
      const p = renderer.graphToViewport({ x: tick.x, y: 0 });
      ctx.strokeStyle = withAlpha(theme.label, 0.08);
      ctx.lineWidth = 1;
      ctx.setLineDash([2, 5]);
      ctx.beginPath();
      ctx.moveTo(Math.round(p.x) + 0.5, 12);
      ctx.lineTo(Math.round(p.x) + 0.5, height - 34);
      ctx.stroke();
      ctx.setLineDash([]);
      const text = fmt(tick.t);
      const tw = ctx.measureText(text).width;
      if (p.x - tw / 2 < lastX + 16 || p.x - tw / 2 < 210) continue;
      lastX = p.x + tw / 2;
      ctx.fillStyle = withAlpha(theme.label, 0.6);
      ctx.fillText(text, p.x, height - 18);
    }
    ctx.restore();
  }

  // ---- layout modes -------------------------------------------------------------------------------

  /** When did the memory learn each entity? The position of its earliest citing document in the
   * order documents were added (observed_at, then name) — a batch import still spreads out by
   * document. Returns per-node rank + the axis labels (document + date). */
  function learnedOrder(): { rank: Map<string, number>; labels: Map<number, string> } {
    const parse = (s: string | null | undefined) => {
      if (!s) return NaN;
      const v = String(s);
      return Date.parse(/[zZ]|[+-]\d\d:?\d\d$/.test(v) ? v.replace(" ", "T") : v.replace(" ", "T") + "Z");
    };
    const docs = [...library.docs].sort((a, b) => (parse(a.observed_at) || 0) - (parse(b.observed_at) || 0) || a.doc_id.localeCompare(b.doc_id));
    const idx = new Map(docs.map((d, i) => ["doc::" + d.doc_id, i]));
    const labels = new Map<number, string>();
    docs.forEach((d, i) => {
      const t = parse(d.observed_at);
      const name = (d.source ?? d.doc_id).split("/").pop() ?? d.doc_id;
      const short = name.length > 26 ? name.slice(0, 25) + "…" : name;
      labels.set(i, isFinite(t) ? `${short} · ${new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric" })}` : short);
    });
    const rank = new Map<string, number>();
    for (const e of store.edges) {
      if (e.kind !== "mention") continue;
      const [doc, ent] = idx.has(e.from) ? [e.from, e.to] : idx.has(e.to) ? [e.to, e.from] : [null, null];
      if (!doc || !ent) continue;
      rank.set(ent, Math.min(rank.get(ent) ?? Infinity, idx.get(doc)!));
    }
    for (const [doc, i] of idx) rank.set(doc, i);
    return { rank, labels };
  }

  function applyMode(mode: string, animate: boolean) {
    if (!g || !renderer) return;
    layout?.kill();
    layout = null;
    layoutInfo = { running: false, ms: 0, ticks: 0 };
    if (mode === "force") {
      modeAxis = null;
      if (forcePos) {
        tweenTo(forcePos, animate);
        forcePos = null;
      } else if (!graphPrefs.prefs.freeze) startLayout(true);
      appliedMode = "force";
      store.layoutState = "settled";
      return;
    }
    if (appliedMode === "force") {
      forcePos = new Map();
      g.forEachNode((id, a) => forcePos!.set(id, [a.x as number, a.y as number]));
    }
    const lo = mode === "timeline" ? learnedOrder() : null;
    axisLabels = lo?.labels ?? null;
    const learned = lo?.rank ?? null;
    const nodes: ModeNode[] = g.mapNodes((id, a) => ({
      id,
      type: String(a.ntype),
      degree: Number(a.degree ?? 0),
      community: typeof a.community === "number" ? a.community : undefined,
      learned: learned?.get(id) ?? null,
    }));
    let target: Positions;
    if (mode === "clusters") target = clusterLayout(nodes);
    else if (mode === "radial") target = radialLayout(nodes);
    else {
      const tl = timelineLayout(nodes);
      modeAxis = tl.axis ?? null;
      target = tl;
    }
    if (mode !== "timeline") modeAxis = null;
    appliedMode = mode;
    store.layoutState = "settled";
    tweenTo(target, animate);
  }

  function tweenTo(target: Positions, animate: boolean) {
    if (!g || !renderer) return;
    if (tweenRaf) cancelAnimationFrame(tweenRaf);
    const from = new Map<string, [number, number]>();
    g.forEachNode((id, a) => from.set(id, [a.x as number, a.y as number]));
    const done = () => {
      tweenRaf = 0;
      hullDirty = true;
      renderer?.refresh();
      fitTo(null, animate);
      (window as unknown as { __cgLayoutMode: unknown }).__cgLayoutMode = { mode: appliedMode, settled: true };
    };
    (window as unknown as { __cgLayoutMode: unknown }).__cgLayoutMode = { mode: appliedMode, settled: false };
    if (!animate || !graphPrefs.motion) {
      g.forEachNode((id) => {
        const p = target.get(id);
        if (p) g!.mergeNodeAttributes(id, { x: p[0], y: p[1] });
      });
      done();
      return;
    }
    const t0 = performance.now();
    const D = 720;
    const step = () => {
      const k = ease(Math.min(1, (performance.now() - t0) / D));
      g!.forEachNode((id) => {
        const a = from.get(id);
        const b = target.get(id);
        if (!a || !b) return;
        g!.mergeNodeAttributes(id, { x: a[0] + (b[0] - a[0]) * k, y: a[1] + (b[1] - a[1]) * k });
      });
      hullDirty = true;
      renderer?.refresh();
      if (k < 1) tweenRaf = requestAnimationFrame(step);
      else done();
    };
    tweenRaf = requestAnimationFrame(step);
  }

  // ---- worlds: edges ---------------------------------------------------------------------------

  /** Beach draws every relation as a soft gradient between its two ends' hues (2D, so capped). */
  function gradientEdges(): boolean {
    return !!theme && theme.world.id === "beach" && !!g && g.size <= 1500 && !!edgeCanvas;
  }

  function edgeHash(s: string): number {
    let h = 2166136261;
    for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619);
    return (h >>> 0) / 4294967296;
  }

  /** the travelling-pulse loop (Matrix, motion on): repaints only the edge layer, ~30 fps */
  function syncEdgeLoop() {
    const want = !!theme && theme.world.id === "matrix" && graphPrefs.motion && !!g && g.size > 0 && g.size <= 3000;
    if (want && !edgeRaf) {
      const tick = (ts: number) => {
        if (destroyed) return;
        edgeRaf = requestAnimationFrame(tick);
        if (document.hidden || ts - edgeLast < 32) return;
        edgeLast = ts;
        drawEdges(ts / 1000);
      };
      edgeRaf = requestAnimationFrame(tick);
    } else if (!want && edgeRaf) {
      cancelAnimationFrame(edgeRaf);
      edgeRaf = 0;
    }
  }

  function drawEdges(t: number) {
    if (!renderer || !edgeCanvas || !theme || !g) return;
    const t0 = performance.now();
    const { width, height } = renderer.getDimensions();
    const dpr = window.devicePixelRatio || 1;
    const ctx = fitCanvas(edgeCanvas, width, height, dpr);
    const th = theme;
    const w = th.world;
    if (w.id === "default" || w.id === "westeros") return;
    const focusMap = hoverLit ?? pulseLit ?? lit;
    const moving = graphPrefs.motion;
    const grad = gradientEdges();
    let n = 0;
    ctx.lineCap = "round";
    const pulsePaths = Array.from({ length: 12 }, () => new Path2D());
    const pulseDots = Array.from({ length: 4 }, () => new Path2D());
    g.forEachEdge((e, attr, a, b) => {
      if (attr.kind === "mention" || attr.kind === "weak") return;
      if (attr.ended && dashEdges()) return; // history is drawn on the trust layer, in every world
      const da = renderer!.getNodeDisplayData(a);
      const db = renderer!.getNodeDisplayData(b);
      if (!da || !db || da.hidden || db.hidden) return;
      const pa = renderer!.framedGraphToViewport(da);
      const pb = renderer!.framedGraphToViewport(db);
      if ((pa.x < 0 && pb.x < 0) || (pa.y < 0 && pb.y < 0) || (pa.x > width && pb.x > width) || (pa.y > height && pb.y > height)) return;
      const faded = focusMap ? focusMap.get(a) === undefined || focusMap.get(b) === undefined : false;
      const hot = hoveredNode === a || hoveredNode === b;
      const dx = pb.x - pa.x;
      const dy = pb.y - pa.y;
      const len = Math.hypot(dx, dy);
      if (grad) {
        const al = faded ? 0.12 : hot ? 0.95 : 0.55;
        const ca = th.type(String(g!.getNodeAttribute(a, "ntype")));
        const cb = th.type(String(g!.getNodeAttribute(b, "ntype")));
        if (ca === cb || len < 24) ctx.strokeStyle = hexA(ca, al);
        else {
          const lg = ctx.createLinearGradient(pa.x, pa.y, pb.x, pb.y);
          lg.addColorStop(0, hexA(ca, al));
          lg.addColorStop(1, hexA(cb, al));
          ctx.strokeStyle = lg;
        }
        ctx.lineWidth = hot ? 2 : 1.3;
        ctx.setLineDash(attr.trust === "tentative" ? [4, 5] : []);
        ctx.beginPath();
        ctx.moveTo(pa.x, pa.y);
        ctx.lineTo(pb.x, pb.y);
        ctx.stroke();
      }
      if (w.id === "matrix" && !faded && len > 36 && n < 500) {
        // a faint pulse travelling from source to target
        const ph = moving ? (t * (0.28 + edgeHash(e) * 0.22) + edgeHash(e + "p")) % 1 : 0.5;
        const x = pa.x + dx * ph;
        const y = pa.y + dy * ph;
        const ux = dx / len;
        const uy = dy / len;
        const k = Math.sin(Math.PI * ph);
        const tail = Math.min(24, len * 0.3);
        // batched by brightness bucket — one stroke per bucket, not one per pulse
        const kb = Math.min(3, Math.floor(k * 4));
        for (let sgm = 0; sgm < 3; sgm++) {
          const path = pulsePaths[kb * 3 + sgm];
          path.moveTo(x - ux * tail * (1 - sgm / 3), y - uy * tail * (1 - sgm / 3));
          path.lineTo(x - ux * tail * (1 - (sgm + 1) / 3), y - uy * tail * (1 - (sgm + 1) / 3));
        }
        pulseDots[kb].rect(x - 1, y - 1, 2, 2);
        n++;
      }
      if (w.id === "forerunner" && hot && len > 40) {
        // HUD ticks at the midpoint of every edge on the hovered node
        const mx = (pa.x + pb.x) / 2;
        const my = (pa.y + pb.y) / 2;
        const nx = -dy / len;
        const ny = dx / len;
        ctx.strokeStyle = rgba(w.accentSoft, 0.95);
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        ctx.moveTo(mx - nx * 6, my - ny * 6);
        ctx.lineTo(mx + nx * 6, my + ny * 6);
        for (const o of [-10, 10]) {
          ctx.moveTo(mx + (dx / len) * o - nx * 3, my + (dy / len) * o - ny * 3);
          ctx.lineTo(mx + (dx / len) * o + nx * 3, my + (dy / len) * o + ny * 3);
        }
        ctx.stroke();
        ctx.fillStyle = rgba(w.accent, 0.9);
        ctx.beginPath();
        ctx.moveTo(mx, my - 3);
        ctx.lineTo(mx + 3, my);
        ctx.lineTo(mx, my + 3);
        ctx.lineTo(mx - 3, my);
        ctx.closePath();
        ctx.fill();
      }
    });
    ctx.setLineDash([]);
    if (n) {
      ctx.lineWidth = 1.4;
      for (let kb = 0; kb < 4; kb++) {
        const k = (kb + 0.5) / 4;
        for (let sgm = 0; sgm < 3; sgm++) {
          ctx.strokeStyle = rgba(w.accentSoft, 0.6 * k * ((sgm + 1) / 3) ** 2);
          ctx.stroke(pulsePaths[kb * 3 + sgm]);
        }
        ctx.fillStyle = rgba(w.sel, 0.9 * k);
        ctx.fill(pulseDots[kb]);
      }
    }
    edgeMs = performance.now() - t0;
    (window as unknown as { __cgEdgeDraw: unknown }).__cgEdgeDraw = { world: w.id, pulses: n, gradient: grad, ms: Math.round(edgeMs * 100) / 100 };
  }

  // ---- ambient ------------------------------------------------------------------------------------

  function syncAmbient() {
    if (!ambCanvas || !container) return;
    if (!worlded) {
      ambient?.destroy();
      ambient = null;
      syncEdgeLoop();
      return;
    }
    if (!ambient) ambient = new AmbientLayer(ambCanvas, W);
    else ambient.setWorld(W);
    ambient.resize(container.clientWidth, container.clientHeight);
    ambient.setMotion(graphPrefs.motion && variant === "full" ? true : graphPrefs.motion && variant === "pane");
    (window as unknown as { __cgAmbient: unknown }).__cgAmbient = () => ambient?.stats() ?? null;
    syncEdgeLoop();
  }

  function settings() {
    const t = theme!;
    const order = g?.order ?? store.nodes.length;
    const large = order > 1500;
    // A small memory can afford every label; hiding them made a 30-node graph a field of dots.
    const small = order <= 80;
    const allLabels = graphPrefs.prefs.labels === "all";
    return {
      renderEdgeLabels: false,
      defaultEdgeColor: t.edge,
      defaultNodeColor: t.label,
      labelFont: t.labelFamily || t.fontSans,
      renderLabels: graphPrefs.prefs.labels !== "off",
      labelSize: variant === "pane" ? 11 : 12,
      labelWeight: "500",
      labelColor: { color: t.label },
      labelDensity: small || allLabels ? 1 : variant === "pane" ? 0.25 : 0.35,
      labelGridCellSize: small ? 60 : allLabels ? 90 : 160,
      labelRenderedSizeThreshold: small || allLabels ? 0 : variant === "pane" ? 9 : 7.5,
      zIndex: true,
      hideEdgesOnMove: large,
      minCameraRatio: 0.04,
      maxCameraRatio: 3,
      stagePadding: variant === "pane" ? 28 : 48,
      zoomDuration: motion() ? 200 : 0,
      defaultDrawNodeLabel: drawLabel,
      defaultDrawNodeHover: drawHover,
      nodeReducer,
      edgeReducer,
    };
  }

  function computeCommunities(graphInst: Graph) {
    communities = new Map();
    if (graphInst.order < 6 || graphInst.size < 4) return;
    try {
      const assign = louvain(graphInst, { resolution: 1 }) as Record<string, number>;
      for (const [id, c] of Object.entries(assign)) {
        graphInst.setNodeAttribute(id, "community", c);
        let entry = communities.get(c);
        if (!entry) communities.set(c, (entry = { members: [], label: "" }));
        entry.members.push(id);
      }
      for (const entry of communities.values()) {
        const top = entry.members
          .filter((id) => graphInst.getNodeAttribute(id, "ntype") !== "document")
          .sort((a, b) => (graphInst.getNodeAttribute(b, "degree") as number) - (graphInst.getNodeAttribute(a, "degree") as number))
          .slice(0, 2)
          .map((id) => String(graphInst.getNodeAttribute(id, "label")));
        entry.label = top.join(" · ");
      }
    } catch (e) {
      console.warn("community detection skipped", e);
    }
  }

  function startLayout(short: boolean, then?: () => void) {
    if (!g) return;
    store.layoutState = "running";
    layoutInfo = { running: true, ms: 0, ticks: 0 };
    let fitted = false;
    layout = new LayoutRunner(g, {
      maxMs: short ? 1200 : undefined,
      onTick: ({ elapsed, ticks }) => {
        (window as unknown as { __cgLayout: unknown }).__cgLayout = { state: "running", elapsed, ticks, order: g?.order };
        hullDirty = true;
        layoutInfo = { running: true, ms: Math.round(elapsed), ticks };
        if (!fitted && ticks === 6) {
          fitted = true;
          fitTo(null, false);
        }
      },
      onSettled: ({ elapsed, ticks, reason }) => {
        (window as unknown as { __cgLayout: unknown }).__cgLayout = { state: reason, elapsed, ticks, order: g?.order };
        layoutInfo = { running: false, ms: Math.round(elapsed), ticks };
        store.layoutState = "settled";
        hullDirty = true;
        savePositions();
        renderer?.refresh();
        if (then) then();
        else fitTo(lit && lit.size ? [...lit.keys()] : null, true);
      },
    });
    layout.start();
  }

  function savePositions() {
    if (!g || appliedMode !== "force") return;
    const pos: cache.Positions = { ...cache.load(memory.active) };
    g.forEachNode((id, a) => (pos[id] = [a.x as number, a.y as number]));
    cache.save(memory.active, pos);
  }

  // ---- focus + context ------------------------------------------------------------------------

  function recomputeLit() {
    if (!g) return;
    const seeds: string[] = [];
    let hops = 1;
    litMode = "select";
    if (store.selected && g.hasNode(store.selected)) {
      seeds.push(store.selected);
      hops = 2;
    } else if (spotlight && spotlight.length) {
      for (const id of spotlight) if (g.hasNode(id)) seeds.push(id);
      hops = spotlightHops;
      litMode = "spot";
    }
    lit = seeds.length ? neighborhood(prunedAdj, seeds, hops) : null;
    // Two hops through a hub is most of the graph, which is no focus at all: fall back to one.
    if (lit && litMode === "select" && hops === 2 && lit.size > Math.max(24, g.order * 0.3)) {
      lit = neighborhood(prunedAdj, seeds, 1);
    }
    if (lit) for (const id of [...lit.keys()]) if (!g.hasNode(id)) lit.delete(id);
  }

  /** Only what is drawn may carry light: a hidden document hub would otherwise light everything. */
  function pruneAdjacency(adj: Map<string, Set<string>>, graphInst: Graph): Map<string, Set<string>> {
    const out = new Map<string, Set<string>>();
    for (const [k, v] of adj) {
      if (!graphInst.hasNode(k)) continue;
      const keep = new Set<string>();
      for (const x of v) if (graphInst.hasNode(x)) keep.add(x);
      out.set(k, keep);
    }
    return out;
  }

  function nodeReducer(node: string, data: Record<string, unknown>) {
    const t = theme!;
    const res: Record<string, unknown> = { ...data };
    const color = data.color as string;
    const now = performance.now();
    const focusMap = hoverLit ?? pulseLit ?? lit;
    // tentative: usable, but not yet corroborated — drawn dimmer (the dashed ring is on `trust`)
    if (data.trust === "tentative") res.color = mix(color, t.bg, 0.42);
    if (data.faded && node !== store.selected && node !== hoveredNode) {
      res.color = mix(color, t.bg, READ_FADE);
      res.label = "";
    }
    if (focusMap) {
      const h = focusMap.get(node);
      if (h === undefined) {
        // opaque blend toward the canvas: sigma blends as premultiplied alpha, so a translucent
        // colour brightens instead of fading (it turned faded nodes white on the light theme)
        res.color = mix(color, t.bg, 1 - t.fade);
        res.label = "";
        res.zIndex = 0;
      } else {
        res.zIndex = 3 - h;
        if (litMode === "spot" && !hoverLit) {
          if (h >= 1) {
            res.color = mix(color, t.bg, 0.7);
            res.label = "";
          } else res.forceLabel = variant === "full";
        } else {
          if (h === 2) res.color = mix(color, t.bg, 0.35);
          if (h <= 1) res.forceLabel = variant === "full" || h === 0;
        }
      }
    }
    if (node === store.selected || node === hoveredNode) {
      res.highlighted = true;
      res.zIndex = 5;
      res.forceLabel = true;
    }
    const p = pulses.get(node);
    if (p !== undefined) {
      const k = (now - p) / PULSE_MS;
      if (k >= 0 && k <= 1) {
        const s = Math.sin(Math.PI * k);
        res.size = (data.size as number) * (1 + 0.85 * s);
        res.color = mix(res.color as string, t.accent, 0.25 * s);
        res.zIndex = 6;
        res.forceLabel = true;
      }
    }
    return res;
  }

  function edgeReducer(edge: string, data: Record<string, unknown>) {
    const t = theme!;
    const res: Record<string, unknown> = { ...data };
    if (!g) return res;
    const [a, b] = g.extremities(edge);
    if (data.kind === "weak") return weakReducer(res, a, b, edge);
    const style = edgeStyleKind(data);
    // ended (history) and tentative edges are dashed on the 2D trust layer; on a graph too big for
    // 2D strokes they stay in WebGL — ended ones muted toward the canvas
    if ((style === "tentative" || style === "ended" || style === "supersedes") && dashEdges()) res.hidden = true;
    if (style === "ended" && !dashEdges()) res.color = mix(t.edge, t.bg, ENDED_STYLE.mute);
    if (style === "supersedes" && !dashEdges()) res.color = mix(t.edge, t.bg, SUPERSEDES_STYLE.mute);
    if (style === "read") res.color = mix(t.edge, t.accent, READ_STYLE.accentMix);
    if (gradientEdges() && data.kind !== "mention") res.hidden = true;
    const ew = t.world.id === "westeros" ? 0.55 : t.world.id === "matrix" ? 0.7 : 1;
    res.size = (Number(res.size) || 1) * ew;
    const focusMap = hoverLit ?? pulseLit ?? lit;
    if (focusMap) {
      const ha = focusMap.get(a);
      const hb = focusMap.get(b);
      if (ha === undefined || hb === undefined) {
        res.color = mix(t.edge, t.bg, 1 - t.fade * 1.5);
        res.zIndex = 0;
      } else {
        const spot = litMode === "spot" && !hoverLit;
        const inner = spot ? Math.max(ha, hb) === 0 : Math.max(ha, hb) <= 1;
        res.color = inner ? mix(t.edgeHover, t.accent, 0.35) : spot ? mix(t.edgeHover, t.bg, 0.6) : t.edgeHover;
        res.size = inner ? 1.4 : spot ? 0.6 : 1;
        res.zIndex = 2;
        // the signature sweep: light travels outward from the cited nodes, edge by edge
        if (sweepStart) {
          const order = Math.min(sweepOrder.get(a) ?? 99, sweepOrder.get(b) ?? 99);
          const k = (performance.now() - sweepStart - order * 70) / SWEEP_MS;
          if (k >= 0 && k <= 1) {
            const s = Math.sin(Math.PI * k);
            res.color = mix(res.color as string, t.accent, 0.9 * s);
            res.size = (res.size as number) + 1.6 * s;
          }
        }
      }
    }
    if (hoveredNode && (a === hoveredNode || b === hoveredNode)) {
      res.color = t.accent;
      res.size = 1.6;
      res.zIndex = 4;
    }
    if (edge === hoveredEdge) {
      res.color = t.accent;
      res.size = 2;
      res.zIndex = 6;
    }
    return res;
  }

  /** cg26 weak link: drawn dashed on the 2D trust layer (sigma v3 has no dashed edge program); on a
   * graph too big for 2D strokes it stays in WebGL, thinner and fainter than any relationship. */
  function weakReducer(res: Record<string, unknown>, a: string, b: string, edge: string) {
    const t = theme!;
    if (dashEdges()) {
      res.hidden = true;
      return res;
    }
    const focusMap = hoverLit ?? pulseLit ?? lit;
    const faded = focusMap ? focusMap.get(a) === undefined || focusMap.get(b) === undefined : false;
    const hot = (!!hoveredNode && (a === hoveredNode || b === hoveredNode)) || edge === hoveredEdge;
    res.color = hot ? mix(t.accent, t.bg, 0.45) : mix(t.edge, t.bg, faded ? 1 - t.fade : 1 - WEAK_STYLE.alpha);
    res.size = WEAK_STYLE.width * 0.6;
    res.zIndex = 0;
    return res;
  }

  // ---- drawing on sigma's 2D layers (labels never touch the DOM) -------------------------------

  function roundRect(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  }

  function drawLabel(ctx: CanvasRenderingContext2D, d: { x: number; y: number; size: number; label: string | null; color: string }, s: { labelSize: number; labelFont: string; labelWeight: string }) {
    if (!d.label) return;
    const t = theme!;
    ctx.font = `${s.labelWeight} ${s.labelSize}px ${s.labelFont}`;
    const shaped = t.world.nodeStyle === "line" || t.world.nodeStyle === "glyph" || t.world.nodeStyle === "metallic";
    const x = d.x + d.size * (shaped ? 1.35 : 1) + (shaped ? 7 : 5);
    const y = d.y + s.labelSize / 3;
    // a soft halo in the canvas colour keeps labels legible over edges without boxes everywhere
    ctx.lineWidth = 3;
    ctx.lineJoin = "round";
    ctx.strokeStyle = withAlpha(t.bg, 0.85);
    ctx.strokeText(d.label, x, y);
    ctx.fillStyle = t.label;
    ctx.fillText(d.label, x, y);
  }

  function drawHover(ctx: CanvasRenderingContext2D, d: { x: number; y: number; size: number; label: string | null; color: string; ntype?: unknown }, s: { labelSize: number; labelFont: string; labelWeight: string }) {
    const t = theme!;
    const label = d.label || "";
    const type = String((g && hoveredNode && g.hasNode(hoveredNode) ? g.getNodeAttribute(hoveredNode, "ntype") : "") || "");
    const size = s.labelSize + 1;
    ctx.font = `600 ${size}px ${s.labelFont}`;
    const w1 = ctx.measureText(label).width;
    ctx.font = `500 10px ${t.fontMono}`;
    const w2 = ctx.measureText(type.toUpperCase()).width;
    const pad = 8;
    const w = Math.max(w1, w2) + pad * 2 + d.size + 6;
    const h = size + 10 + 14;
    const x = d.x - d.size - 5;
    const y = d.y - h / 2;
    ctx.save();
    ctx.shadowColor = withAlpha(t.bg, 0.8);
    ctx.shadowBlur = 16;
    ctx.fillStyle = withAlpha(mix(t.bg, t.label, 0.08), 0.96);
    roundRect(ctx, x, y, w + 6, h, 8);
    ctx.fill();
    ctx.restore();
    ctx.strokeStyle = withAlpha(t.label, 0.14);
    ctx.lineWidth = 1;
    roundRect(ctx, x + 0.5, y + 0.5, w + 5, h - 1, 8);
    ctx.stroke();
    const shaped = t.world.nodeStyle === "line" || t.world.nodeStyle === "glyph" || t.world.nodeStyle === "metallic";
    if (shaped) {
      // the world's own node, lifted onto the hover layer (it draws over our shape canvas)
      ctx.fillStyle = mix(t.type(type || "entity"), t.bg, 0.55);
      hexPath(ctx, d.x, d.y, d.size * 1.3 + 1.2);
      ctx.fill();
      hexPath(ctx, d.x, d.y, d.size * 1.3 + 1.2);
      ctx.strokeStyle = t.accent;
      ctx.lineWidth = 2;
      ctx.stroke();
      ctx.fillStyle = t.world.selDot || t.label;
      ctx.beginPath();
      ctx.arc(d.x, d.y, Math.max(1.4, d.size * 0.2), 0, 7);
      ctx.fill();
    } else {
      ctx.beginPath();
      ctx.arc(d.x, d.y, d.size + 2.5, 0, Math.PI * 2);
      ctx.strokeStyle = t.accent;
      ctx.lineWidth = 1.5;
      ctx.stroke();
    }
    const tx = d.x + d.size * (shaped ? 1.35 : 1) + 8;
    ctx.fillStyle = t.label;
    ctx.font = `600 ${size}px ${s.labelFont}`;
    ctx.fillText(label, tx, y + size + 3);
    ctx.fillStyle = d.color;
    ctx.font = `500 10px ${t.fontMono}`;
    ctx.fillText(type.toUpperCase(), tx, y + size + 17);
  }

  function polyArea(p: Pt[]): number {
    let a = 0;
    for (let i = 0; i < p.length; i++) {
      const [x1, y1] = p[i];
      const [x2, y2] = p[(i + 1) % p.length];
      a += x1 * y2 - x2 * y1;
    }
    return Math.abs(a) / 2;
  }

  function rebuildHulls() {
    hullCache = [];
    if (!g || !theme) return;
    for (const [, c] of communities) {
      if (c.members.length < 4) continue;
      const pts: Pt[] = c.members.filter((id) => g!.hasNode(id)).map((id) => [g!.getNodeAttribute(id, "x") as number, g!.getNodeAttribute(id, "y") as number]);
      if (pts.length < 4) continue;
      // colour the tint by the community's dominant type so hulls agree with the nodes inside
      const counts = new Map<string, number>();
      for (const id of c.members) {
        const t = String(g.getNodeAttribute(id, "ntype"));
        if (t !== "document") counts.set(t, (counts.get(t) ?? 0) + 1);
      }
      const dom = [...counts].sort((a, b) => b[1] - a[1])[0]?.[0] ?? "entity";
      hullCache.push({ color: theme.type(dom), pts: convexHull(pts), label: c.label, size: c.members.length });
    }
    // A hull that spans most of the drawing says nothing about a cluster and muddies every other
    // tint it overlaps — keep only the spatially compact communities.
    const all: Pt[] = [];
    g.forEachNode((_id, a) => all.push([a.x as number, a.y as number]));
    const total = polyArea(convexHull(all)) || 1;
    hullCache = hullCache.filter((h) => polyArea(h.pts) / total < 0.22);
    hullDirty = false;
  }

  /** Dashed edges cost a 2D stroke each — fine for a few thousand, skipped on the perf-size graph. */
  function dashEdges(): boolean {
    return !!g && g.size <= 4000 && !!trustCanvas;
  }

  function fitCanvas(c: HTMLCanvasElement, width: number, height: number, dpr: number) {
    if (c.width !== Math.round(width * dpr) || c.height !== Math.round(height * dpr)) {
      c.width = Math.round(width * dpr);
      c.height = Math.round(height * dpr);
      c.style.width = width + "px";
      c.style.height = height + "px";
    }
    const ctx = c.getContext("2d")!;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);
    return ctx;
  }

  let conflictCol: string | null = null;
  function conflictColor(): string {
    const cs = getComputedStyle(document.documentElement);
    if (!conflictCol) conflictCol = cs.getPropertyValue("--conflict").trim() || cs.getPropertyValue("--danger").trim();
    return conflictCol;
  }

  function drawTrust() {
    if (!renderer || !trustCanvas || !markCanvas || !theme || !g) return;
    const { width, height } = renderer.getDimensions();
    const dpr = window.devicePixelRatio || 1;
    const ctx = fitCanvas(trustCanvas, width, height, dpr);
    const mk = fitCanvas(markCanvas, width, height, dpr);
    const t = theme;
    const focusMap = hoverLit ?? pulseLit ?? lit;
    const ratio = renderer.getCamera().ratio;
    // cg26 weak links — "appears in the subject's documents": a fine, sparse dash, fainter than
    // any relationship, in every world. They never carry focus light (the adjacency excludes them),
    // so under a focus they fade unless the hovered node is one of their ends.
    if (dashEdges()) {
      ctx.lineCap = "round";
      ctx.setLineDash(WEAK_STYLE.dash);
      g.forEachEdge((e, attr, a, b) => {
        if (attr.kind !== "weak") return;
        const da = renderer!.getNodeDisplayData(a);
        const db = renderer!.getNodeDisplayData(b);
        if (!da || !db || da.hidden || db.hidden) return;
        const pa = renderer!.framedGraphToViewport(da);
        const pb = renderer!.framedGraphToViewport(db);
        if ((pa.x < 0 && pb.x < 0) || (pa.y < 0 && pb.y < 0) || (pa.x > width && pb.x > width) || (pa.y > height && pb.y > height)) return;
        const hot = (!!hoveredNode && (a === hoveredNode || b === hoveredNode)) || e === hoveredEdge;
        const sel = !!store.selected && (a === store.selected || b === store.selected);
        const faded = focusMap ? focusMap.get(a) === undefined || focusMap.get(b) === undefined : false;
        let color: string;
        if (hot || sel) color = mix(t.accent, t.bg, 0.35);
        else if (faded && focusMap) color = mix(t.edge, t.bg, 1 - t.fade);
        else color = mix(t.edgeHover, t.bg, 1 - WEAK_STYLE.alpha);
        ctx.strokeStyle = color;
        ctx.lineWidth = hot || sel ? 1.1 : WEAK_STYLE.width;
        ctx.beginPath();
        ctx.moveTo(pa.x, pa.y);
        ctx.lineTo(pb.x, pb.y);
        ctx.stroke();
      });
      ctx.setLineDash([]);
    }
    // dashed tentative edges, and version (supersedes) edges: finer dash, muted
    if (dashEdges()) {
      ctx.lineCap = "round";
      g.forEachEdge((e, attr, a, b) => {
        const style = edgeStyleKind(attr);
        if ((style !== "tentative" && style !== "supersedes") || gradientEdges()) return;
        const da = renderer!.getNodeDisplayData(a);
        const db = renderer!.getNodeDisplayData(b);
        if (!da || !db || da.hidden || db.hidden) return;
        const pa = renderer!.framedGraphToViewport(da);
        const pb = renderer!.framedGraphToViewport(db);
        if ((pa.x < 0 && pb.x < 0) || (pa.y < 0 && pb.y < 0) || (pa.x > width && pb.x > width) || (pa.y > height && pb.y > height)) return;
        let color = t.edgeHover;
        let w = 1;
        if (focusMap) {
          const ha = focusMap.get(a);
          const hb = focusMap.get(b);
          if (ha === undefined || hb === undefined) color = mix(t.edge, t.bg, 1 - t.fade * 1.5);
          else {
            color = mix(t.edgeHover, t.accent, 0.35);
            w = 1.4;
          }
        } else color = mix(t.edgeHover, t.bg, style === "supersedes" ? SUPERSEDES_STYLE.mute : 0.25);
        if ((hoveredNode && (a === hoveredNode || b === hoveredNode)) || e === hoveredEdge) {
          color = t.accent;
          w = e === hoveredEdge ? 2 : 1.6;
        }
        ctx.strokeStyle = color;
        ctx.lineWidth = w * (style === "supersedes" ? SUPERSEDES_STYLE.width : TENTATIVE_STYLE.width);
        ctx.setLineDash(style === "supersedes" ? SUPERSEDES_STYLE.dash : TENTATIVE_STYLE.dash);
        ctx.beginPath();
        ctx.moveTo(pa.x, pa.y);
        ctx.lineTo(pb.x, pb.y);
        ctx.stroke();
      });
      ctx.setLineDash([]);
      drawEnded(ctx, width, height, focusMap, ratio);
    }
    // 2.3: open conflicts — a warm ring, drawn in every world (on the marks layer, above the shapes)
    const hot = conflictsShown() ? conflictsStore.openEntities : new Set<string>();
    if (hot.size) {
      const col = conflictColor();
      g.forEachNode((id) => {
        if (!hot.has(id)) return;
        const d = renderer!.getNodeDisplayData(id);
        if (!d || d.hidden) return;
        const p = renderer!.framedGraphToViewport(d);
        if (p.x < -20 || p.y < -20 || p.x > width + 20 || p.y > height + 20) return;
        const r = Math.max(4, renderer!.scaleSize(d.size, ratio));
        const faded = focusMap ? focusMap.get(id) === undefined : false;
        mk.globalAlpha = faded ? 0.3 : 0.9;
        mk.lineWidth = 1.6;
        mk.strokeStyle = col;
        mk.beginPath();
        mk.arc(p.x, p.y, r + 4.5, 0, Math.PI * 2);
        mk.stroke();
        mk.globalAlpha = 1;
      });
    }
    // node rings (tentative, dashed) and checks (confirmed) — only once nodes are big enough to read
    g.forEachNode((id, attr) => {
      const trust = attr.trust;
      if (trust !== "tentative" && trust !== "confirmed") return;
      const d = renderer!.getNodeDisplayData(id);
      if (!d || d.hidden) return;
      const r = renderer!.scaleSize(d.size, ratio);
      if (r < 4.5) return;
      const p = renderer!.framedGraphToViewport(d);
      if (p.x < -20 || p.y < -20 || p.x > width + 20 || p.y > height + 20) return;
      const faded = focusMap ? focusMap.get(id) === undefined : false;
      if (trust === "tentative") {
        if (faded) return;
        ctx.setLineDash([2.5, 2.5]);
        ctx.lineWidth = 1.2;
        ctx.strokeStyle = faded ? mix(t.label, t.bg, 0.85) : mix(t.label, t.bg, 0.35);
        ctx.beginPath();
        ctx.arc(p.x, p.y, r + 3, 0, Math.PI * 2);
        ctx.stroke();
        ctx.setLineDash([]);
      } else if (!faded && r >= 6) {
        // a small check badge at the node's lower right
        const bx = p.x + r * 0.72;
        const by = p.y + r * 0.72;
        const br = Math.max(4.2, Math.min(6, r * 0.42));
        mk.fillStyle = t.ok;
        mk.strokeStyle = t.bg;
        mk.lineWidth = 1.5;
        mk.beginPath();
        mk.arc(bx, by, br, 0, Math.PI * 2);
        mk.fill();
        mk.stroke();
        mk.strokeStyle = t.bg;
        mk.lineWidth = 1.4;
        mk.lineCap = "round";
        mk.lineJoin = "round";
        mk.beginPath();
        mk.moveTo(bx - br * 0.45, by + br * 0.02);
        mk.lineTo(bx - br * 0.1, by + br * 0.38);
        mk.lineTo(bx + br * 0.5, by - br * 0.35);
        mk.stroke();
      }
    });
  }

  /** 2.7 ended relationships — HISTORY: a muted long-dash-dot with a small bar across the line at the
   * target end ("it stopped here"). Not the weak link's sparse faint dots, not tentative's even dash. */
  function drawEnded(ctx: CanvasRenderingContext2D, width: number, height: number, focusMap: Map<string, number> | null, ratio: number) {
    if (!renderer || !g || !theme) return;
    const t = theme;
    ctx.lineCap = "butt";
    g.forEachEdge((e, attr, a, b) => {
      if (edgeStyleKind(attr) !== "ended") return;
      const da = renderer!.getNodeDisplayData(a);
      const db = renderer!.getNodeDisplayData(b);
      if (!da || !db || da.hidden || db.hidden) return;
      // the bar sits at the relation's TARGET, whichever way the graph stored the pair
      const [ps, pt, dt] = attr.dst === a ? [renderer!.framedGraphToViewport(db), renderer!.framedGraphToViewport(da), da] : [renderer!.framedGraphToViewport(da), renderer!.framedGraphToViewport(db), db];
      if (!segVisible(ps, pt, width, height, 0)) return;
      const hot = (!!hoveredNode && (a === hoveredNode || b === hoveredNode)) || e === hoveredEdge;
      const faded = focusMap ? focusMap.get(a) === undefined || focusMap.get(b) === undefined : false;
      const color = hot ? mix(t.accent, t.bg, e === hoveredEdge ? 0 : 0.25) : faded ? mix(t.edge, t.bg, 1 - t.fade) : mix(t.edgeHover, t.bg, ENDED_STYLE.mute);
      ctx.strokeStyle = color;
      ctx.lineWidth = e === hoveredEdge ? 2 : ENDED_STYLE.width;
      ctx.setLineDash(ENDED_STYLE.dash);
      ctx.beginPath();
      ctx.moveTo(ps.x, ps.y);
      ctx.lineTo(pt.x, pt.y);
      ctx.stroke();
      ctx.setLineDash([]);
      const cap = endCap(ps, pt, renderer!.scaleSize(dt.size, ratio));
      if (cap) {
        ctx.lineWidth = 1.4;
        ctx.beginPath();
        ctx.moveTo(cap[0].x, cap[0].y);
        ctx.lineTo(cap[1].x, cap[1].y);
        ctx.stroke();
      }
    });
    ctx.lineCap = "round";
  }

  // ---- 2.7 edge hover: hit-testing on the canvas, one test per animation frame ------------------

  /** px from the line that still counts as "on" it */
  const EDGE_TOL = 5;
  /** above this many edges, hovering edges is skipped (the perf-size graph) */
  const EDGE_HIT_MAX = 20000;
  let hoveredEdge: string | null = null;
  let cardState = $state<{ x: number; y: number; card: EdgeCard; edge: string; removeId: string | null; fromLabel: string } | null>(null);
  let cardEl: HTMLDivElement | undefined = $state();
  let hitPt: { x: number; y: number } | null = null;
  let hitRaf = 0;
  let hideTimer: ReturnType<typeof setTimeout> | null = null;
  let overCard = false;
  let removing = $state(false);

  function edgeAt(p: { x: number; y: number }): string | null {
    if (!renderer || !g || g.size > EDGE_HIT_MAX) return null;
    const { width, height } = renderer.getDimensions();
    const ratio = renderer.getCamera().ratio;
    const segs: Seg[] = [];
    g.forEachEdge((e, attr, a, b) => {
      const da = renderer!.getNodeDisplayData(a);
      const db = renderer!.getNodeDisplayData(b);
      if (!da || !db || da.hidden || db.hidden) return;
      const pa = renderer!.framedGraphToViewport(da);
      const pb = renderer!.framedGraphToViewport(db);
      if (!segVisible(pa, pb, width, height)) return;
      segs.push({ id: e, a: pa, b: pb, ra: renderer!.scaleSize(da.size, ratio), rb: renderer!.scaleSize(db.size, ratio) });
    });
    return pickEdge(p, segs, EDGE_TOL);
  }

  function runHit() {
    hitRaf = 0;
    const p = hitPt;
    if (!p || !renderer || !g) return;
    if (hoveredNode) return hideEdgeCard();
    const id = edgeAt(p);
    if (id) showEdge(id, p);
    else if (hoveredEdge) scheduleHide();
  }

  function onPointerMove(ev: PointerEvent) {
    // a drag or a pan is not a hover
    if (ev.buttons) {
      if (hoveredEdge) hideEdgeCard();
      return;
    }
    const r = container.getBoundingClientRect();
    hitPt = { x: ev.clientX - r.left, y: ev.clientY - r.top };
    if (!hitRaf) hitRaf = requestAnimationFrame(runHit);
  }

  function showEdge(id: string, p: { x: number; y: number }) {
    if (!g || !g.hasEdge(id)) return;
    if (hideTimer) clearTimeout(hideTimer);
    hideTimer = null;
    if (id === hoveredEdge && cardState) return; // the card stays put so the pointer can reach it
    hoveredEdge = id;
    const attr = g.getEdgeAttributes(id);
    const [a, b] = g.extremities(id);
    const from = String(attr.src ?? a);
    const to = String(attr.dst ?? b);
    const label = (n: string) => (g!.hasNode(n) ? String(g!.getNodeAttribute(n, "label") ?? n) : n);
    const card = edgeCard(attr, label(from), label(to), store.subject?.name ?? null);
    const { width, height } = renderer!.getDimensions();
    // beside the pointer, kept inside the canvas
    const x = Math.max(8, Math.min(p.x + 14, width - 300));
    const y = Math.max(8, Math.min(p.y + 14, height - 170));
    cardState = { x, y, card, edge: id, removeId: card.removable ? weakRemoveTarget({ kind: String(attr.kind), from, to }) : null, fromLabel: label(from) };
    container.style.cursor = "pointer";
    renderer?.refresh({ skipIndexation: true });
  }

  /** W2: open the inspector on the edge under the pointer (a weak link has no source to show) */
  function inspectHovered() {
    if (!g || !hoveredEdge || !g.hasEdge(hoveredEdge)) return;
    const attr = g.getEdgeAttributes(hoveredEdge);
    const [a, b] = g.extremities(hoveredEdge);
    void store.openEdge({ kind: String(attr.kind ?? "rel"), from: String(attr.src ?? a), to: String(attr.dst ?? b), rel: (attr.rel as string | undefined) ?? null });
  }

  function scheduleHide() {
    if (hideTimer || overCard) return;
    hideTimer = setTimeout(() => {
      hideTimer = null;
      if (!overCard) hideEdgeCard();
    }, 260);
  }

  function hideEdgeCard() {
    if (hideTimer) clearTimeout(hideTimer);
    hideTimer = null;
    overCard = false;
    const had = hoveredEdge !== null;
    hoveredEdge = null;
    cardState = null;
    if (had) {
      if (container && !hoveredNode) container.style.cursor = "";
      renderer?.refresh({ skipIndexation: true });
    }
  }

  async function removeWeak() {
    const c = cardState;
    if (!c?.removeId || removing) return;
    removing = true;
    try {
      await subjectStore.removeLink(c.removeId, c.fromLabel);
    } finally {
      removing = false;
      hideEdgeCard();
    }
  }

  function drawHulls() {
    if (!renderer || !hullCanvas || !theme) return;
    const { width, height } = renderer.getDimensions();
    const dpr = window.devicePixelRatio || 1;
    if (hullCanvas.width !== Math.round(width * dpr) || hullCanvas.height !== Math.round(height * dpr)) {
      hullCanvas.width = Math.round(width * dpr);
      hullCanvas.height = Math.round(height * dpr);
      hullCanvas.style.width = width + "px";
      hullCanvas.style.height = height + "px";
    }
    const ctx = hullCanvas.getContext("2d")!;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);
    if (!showHulls || appliedMode === "radial" || appliedMode === "timeline") return;
    if (hullDirty) rebuildHulls();
    const ratio = renderer.getCamera().ratio;
    const dim = lit ? 0.35 : 1;
    for (const h of hullCache) {
      const vp = h.pts.map(([x, y]) => renderer!.graphToViewport({ x, y }));
      if (vp.length < 3) continue;
      ctx.beginPath();
      vp.forEach((p, i) => (i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y)));
      ctx.closePath();
      ctx.lineJoin = "round";
      // a thick round stroke in the fill colour pads the hull outward and softens its corners
      ctx.lineWidth = 36;
      ctx.strokeStyle = withAlpha(h.color, theme.hullAlpha * dim);
      ctx.stroke();
      ctx.fillStyle = withAlpha(h.color, theme.hullAlpha * dim);
      ctx.fill();
      ctx.lineWidth = 1;
      ctx.strokeStyle = withAlpha(h.color, theme.hullStrokeAlpha * dim * 0.5);
      ctx.stroke();
    }
    // Zoomed out: community labels (the top-degree member's name) sit ABOVE each hull on a quiet
    // pill, biggest communities first, never overlapping each other, and fade out as you zoom in —
    // at node scale the node labels say it better.
    const fade = Math.max(0, Math.min(1, (ratio - 0.9) / 0.5));
    if (variant === "full" && fade > 0.02 && !lit) {
      const placed: { x: number; y: number; w: number; h: number }[] = [];
      ctx.font = `600 10px ${theme.fontMono}`;
      ctx.textAlign = "center";
      for (const h of [...hullCache].sort((a, b) => b.size - a.size)) {
        if (!h.label || h.size < 6) continue;
        const vp = h.pts.map(([x, y]) => renderer!.graphToViewport({ x, y }));
        const cx = centroid(vp.map((p) => [p.x, p.y] as Pt))[0];
        const top = Math.min(...vp.map((p) => p.y));
        const first = h.label.split(" · ")[0];
        const text = (first.length > 22 ? first.slice(0, 21) + "…" : first).toUpperCase() + `  +${h.size - 1}`;
        const w = ctx.measureText(text).width + 16;
        const box = { x: cx - w / 2, y: top - 40, w, h: 18 };
        if (box.y < 4) continue;
        if (placed.some((b) => box.x < b.x + b.w + 6 && box.x + box.w + 6 > b.x && box.y < b.y + b.h + 4 && box.y + box.h + 4 > b.y)) continue;
        placed.push(box);
        ctx.fillStyle = withAlpha(theme.bg, 0.82 * fade);
        roundRect(ctx, box.x, box.y, box.w, box.h, 9);
        ctx.fill();
        ctx.strokeStyle = withAlpha(h.color, 0.35 * fade);
        ctx.lineWidth = 1;
        roundRect(ctx, box.x + 0.5, box.y + 0.5, box.w - 1, box.h - 1, 9);
        ctx.stroke();
        ctx.fillStyle = withAlpha(h.color, 0.95 * fade);
        ctx.fillText(text, cx, box.y + 12.5);
      }
      ctx.textAlign = "start";
    }
  }

  // ---- camera ------------------------------------------------------------------------------------

  function fitTo(ids: string[] | null, animate: boolean) {
    if (!renderer || !g || !g.order) return;
    const cam = renderer.getCamera();
    const list = (ids && ids.length ? ids : g.nodes()).filter((id) => g!.hasNode(id));
    if (!list.length) return;
    // Display data is only as fresh as the last indexation: after a layout step or a spotlight
    // change it can still hold the previous (or unset) positions, which collapses the box to a
    // point and zooms the camera into empty space. Re-index first.
    renderer.refresh();
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const id of list) {
      const d = renderer.getNodeDisplayData(id);
      if (!d) continue;
      minX = Math.min(minX, d.x); maxX = Math.max(maxX, d.x);
      minY = Math.min(minY, d.y); maxY = Math.max(maxY, d.y);
    }
    if (!isFinite(minX)) return;
    const w = maxX - minX;
    const h = maxY - minY;
    const span = Math.max(w, h);
    // A multi-node fit whose nodes still share one point means positions aren't known yet —
    // show everything rather than zoom into nothing. Single nodes may zoom in; groups less so.
    if (ids && list.length > 1 && span < 1e-3) return fitTo(null, animate);
    const floor = list.length > 1 ? 0.3 : 0.15;
    let ratio = ids && ids.length ? Math.min(1.1, Math.max(floor, span * 1.5)) : 1;
    const state = { x: (minX + maxX) / 2, y: (minY + maxY) / 2, ratio, angle: 0 };
    // the full view frames into the open space: right of the Graph panel, left of the dossier
    const { width } = renderer.getDimensions();
    if (variant === "full" && width > 900) {
      const left = 250;
      const right = store.selected ? 400 : 0;
      const free = Math.max(320, width - left - right);
      if (!ids) ratio = state.ratio = 1.1;
      else ratio = state.ratio = Math.min(1.4, ratio * Math.min(1.5, width / free));
      const cur = cam.getState().ratio || 1;
      const a = renderer.viewportToFramedGraph({ x: 0, y: 0 });
      const b = renderer.viewportToFramedGraph({ x: (left - right) / 2, y: 0 });
      state.x -= ((b.x - a.x) * ratio) / cur;
    }
    if (animate && motion()) void cam.animate(state, { duration: 520, easing: "quadraticInOut" });
    else cam.setState(state);
  }

  // ---- animation loop: only while something is moving ------------------------------------------

  function tick() {
    raf = 0;
    if (!renderer) return;
    const now = performance.now();
    for (const [id, t0] of pulses) if (now - t0 > PULSE_MS) pulses.delete(id);
    if (sweepStart && now - sweepStart > SWEEP_MS + 70 * 12) sweepStart = 0;
    // a hovered card keeps its entities breathing until the pointer leaves
    if (pulse && pulse.length && motion()) {
      for (const id of pulse) if (!pulses.has(id) && g?.hasNode(id)) pulses.set(id, now);
    }
    renderer.refresh({ skipIndexation: true });
    if (pulses.size || sweepStart) raf = requestAnimationFrame(tick);
  }

  function kick() {
    if (!raf) raf = requestAnimationFrame(tick);
  }

  function playFlourish() {
    if (!g || !lit || !motion()) {
      renderer?.refresh({ skipIndexation: true });
      return;
    }
    const now = performance.now();
    const seeds = spotlight?.filter((id) => g!.hasNode(id)) ?? [];
    seeds.forEach((id, i) => pulses.set(id, now + i * 40));
    // BFS order from the seeds sets each edge's delay in the sweep
    sweepOrder = new Map();
    let frontier = seeds.slice();
    let order = 0;
    const seen = new Set(frontier);
    while (frontier.length && order < 12) {
      const next: string[] = [];
      for (const id of frontier) {
        sweepOrder.set(id, order);
        for (const nb of prunedAdj.get(id) ?? []) if (!seen.has(nb) && lit.has(nb)) { seen.add(nb); next.push(nb); }
      }
      frontier = next;
      order++;
    }
    sweepStart = now + 120;
    kick();
  }

  // ---- events ------------------------------------------------------------------------------------

  function wireEvents(r: Sigma) {
    r.on("enterNode", ({ node }) => {
      hideEdgeCard();
      hoveredNode = node;
      store.hovered = node;
      container.style.cursor = "pointer";
      if (!lit && g) hoverLit = neighborhood(prunedAdj, [node], 1);
      r.refresh({ skipIndexation: true });
    });
    r.on("leaveNode", () => {
      hoveredNode = null;
      store.hovered = null;
      hoverLit = null;
      container.style.cursor = "";
      r.refresh({ skipIndexation: true });
    });
    r.on("clickNode", ({ node }) => {
      onselect?.(node);
    });
    r.on("clickStage", () => {
      // W2: a click on an edge opens its source in the inspector and keeps the selection
      if (hoveredEdge) return inspectHovered();
      onselect?.(null);
    });
    // for the screenshot / perf scripts (like __cgLayout): where each drawn edge is on screen
    (window as unknown as { __cgEdgeScreen: unknown }).__cgEdgeScreen = () => {
      const out: { id: string; style: string; a: { x: number; y: number }; b: { x: number; y: number } }[] = [];
      g?.forEachEdge((e, attr, a, b) => {
        const da = r.getNodeDisplayData(a);
        const db = r.getNodeDisplayData(b);
        if (da && db) out.push({ id: e, style: edgeStyleKind(attr), a: r.framedGraphToViewport(da), b: r.framedGraphToViewport(db) });
      });
      return out;
    };
    container.addEventListener("pointermove", onPointerMove);
    container.addEventListener("pointerleave", () => {
      hitPt = null;
      if (hoveredEdge) scheduleHide();
    });
    r.on("afterRender", drawHulls);
    r.on("afterRender", drawTrust);
    r.on("afterRender", drawWorld);
    r.on("afterRender", () => drawEdges(performance.now() / 1000));
  }

  // ---- reactivity --------------------------------------------------------------------------------

  $effect(() => {
    // the conflict rings follow the open conflicts (and the theme's colour)
    void conflictsStore.open;
    void ui.theme;
    untrack(() => {
      conflictCol = null;
      renderer?.refresh({ skipIndexation: true });
    });
  });

  $effect(() => {
    // rebuild when the data or filters change
    void store.version;
    void store.filters;
    untrack(() => {
      if (store.data) build();
    });
  });

  $effect(() => {
    void store.selected;
    void spotlight;
    untrack(() => {
      recomputeLit();
      renderer?.refresh({ skipIndexation: true });
      if (store.selected && g?.hasNode(store.selected)) {
        const ids = [...(lit?.keys() ?? [])].filter((id) => (lit!.get(id) ?? 9) <= 1);
        if (variant === "full") fitTo(ids.length > 1 ? ids : [store.selected], true);
      } else if (spotlight && spotlight.length) {
        fitTo([...(lit?.keys() ?? [])], true);
      }
    });
  });

  $effect(() => {
    void flourish;
    untrack(() => {
      if (flourish) setTimeout(playFlourish, motion() ? 260 : 0);
    });
  });

  $effect(() => {
    void pulse;
    untrack(() => {
      pulseLit = pulse && pulse.length ? new Map(pulse.filter((id) => g?.hasNode(id)).map((id) => [id, 0])) : null;
      if (pulseLit && !pulseLit.size) pulseLit = null;
      if (pulse && pulse.length) {
        renderer?.refresh({ skipIndexation: true });
        kick();
      } else {
        pulses.clear();
        renderer?.refresh({ skipIndexation: true });
      }
    });
  });

  $effect(() => {
    // theme / world / size / labels switch → re-read tokens and recolour
    void ui.theme;
    void graphPrefs.prefs.world;
    void graphPrefs.prefs.size;
    void graphPrefs.prefs.labels;
    untrack(() => {
      if (!renderer) return;
      requestAnimationFrame(() => {
        theme = applyWorld(readGraphTheme(), graphPrefs.world);
        const deg = store.degree;
        g?.forEachNode((id, a) => g!.mergeNodeAttributes(id, { color: nodeColor(String(a.ntype)), size: sizeFor(deg.get(id) ?? Number(a.degree ?? 0)) }));
        renderer?.setSettings(settings());
        hullDirty = true;
        renderer?.refresh();
        syncAmbient();
      });
    });
  });

  $effect(() => {
    // the atmosphere follows the world and the motion switch
    void W;
    void graphPrefs.motion;
    void ambCanvas;
    untrack(() => syncAmbient());
  });

  $effect(() => {
    // layout mode + freeze
    const mode = graphPrefs.prefs.layout;
    const frozen = graphPrefs.prefs.freeze;
    untrack(() => {
      if (!g || !renderer) return;
      if (frozen) {
        layout?.kill();
        layout = null;
        store.layoutState = "settled";
        if (mode !== appliedMode) applyMode(mode, true);
        return;
      }
      if (mode !== appliedMode) applyMode(mode, true);
    });
  });

  export function zoom(dir: 1 | -1) {
    const cam = renderer?.getCamera();
    if (!cam) return;
    if (dir > 0) void cam.animatedZoom({ duration: motion() ? 200 : 0 });
    else void cam.animatedUnzoom({ duration: motion() ? 200 : 0 });
  }

  export function reset() {
    fitTo(null, true);
  }

  export function focusNode(id: string) {
    if (!g?.hasNode(id)) return;
    // fact neighbours only: a weak link to the subject would stretch the frame across the graph
    fitTo([id, ...(prunedAdj.get(id) ?? [])], true);
  }

  export function relayout() {
    if (!g) return;
    cache.save(memory.active, {});
    g.forEachNode((id, _a) => {
      const i = Math.random() * 1000;
      g!.mergeNodeAttributes(id, { x: 12 * Math.sqrt(i) * Math.cos(i), y: 12 * Math.sqrt(i) * Math.sin(i) });
    });
    layout?.kill();
    startLayout(false);
  }

  let resizeObs: ResizeObserver | null = null;
  let lastSize = "";
  onMount(() => {
    if (store.data && builtVersion !== store.version) build();
    // Sigma only listens for window resizes; the Ask pane is laid out (and can change width)
    // without one, which leaves the camera fitted to a stale — sometimes zero — viewport.
    if (typeof ResizeObserver !== "undefined") {
      resizeObs = new ResizeObserver(() => {
        if (!renderer || !container) return;
        const size = `${container.clientWidth}x${container.clientHeight}`;
        if (size === lastSize) return;
        const first = !lastSize || lastSize.startsWith("0x") || lastSize.endsWith("x0");
        lastSize = size;
        renderer.resize();
        ambient?.resize(container.clientWidth, container.clientHeight);
        if (first) fitTo(lit && lit.size ? [...lit.keys()] : null, false);
        else renderer.refresh();
      });
      resizeObs.observe(container);
    }
  });

  onDestroy(() => {
    destroyed = true;
    resizeObs?.disconnect();
    if (raf) cancelAnimationFrame(raf);
    if (layout?.isRunning) savePositions();
    layout?.kill();
    renderer?.kill();
    renderer = null;
    ambient?.destroy();
    ambient = null;
    if (tweenRaf) cancelAnimationFrame(tweenRaf);
    if (edgeRaf) cancelAnimationFrame(edgeRaf);
    if (hitRaf) cancelAnimationFrame(hitRaf);
    if (hideTimer) clearTimeout(hideTimer);
  });
</script>

<canvas class="ambient" bind:this={ambCanvas} hidden={!worlded} aria-hidden="true"></canvas>
<div class="canvas" class:pane={variant === "pane"} class:worlded bind:this={container} role="img" aria-label="Knowledge graph" data-world={W.id} data-layout={graphPrefs.prefs.layout}>
</div>
{#if cardState}
  {@const c = cardState.card}
  <!-- 2.7 edge hover card: hoverable (it stays while the pointer is on it); names are text nodes -->
  <div
    class="edge-card"
    data-edge-style={c.style}
    bind:this={cardEl}
    style:left="{cardState.x}px"
    style:top="{cardState.y}px"
    role="group"
    aria-label="Link details"
    onmouseenter={() => {
      overCard = true;
      if (hideTimer) clearTimeout(hideTimer);
      hideTimer = null;
    }}
    onmouseleave={() => {
      overCard = false;
      scheduleHide();
    }}
  >
    <div class="ec-rel">
      <span class="ec-swatch ec-swatch--{c.style}" aria-hidden="true"></span>
      <b>{c.relation}</b>
      {#if c.ended}<span class="chip tiny ec-ended">{c.ended}</span>{/if}
    </div>
    <div class="ec-dir truncate">{c.direction}</div>
    {#if c.trust || c.sources}
      <div class="ec-meta">
        {#if c.trust}<TrustBadge trust={c.trust} />{/if}
        {#if c.sources}<span class="mono ec-src">{c.sources}</span>{/if}
      </div>
    {/if}
    {#if c.note}<div class="ec-note">{c.note}</div>{/if}
    {#if c.style !== "weak" && variant === "full"}
      <div class="ec-acts">
        <button type="button" class="btn btn--sm" onclick={inspectHovered}>Show source</button>
      </div>
    {/if}
    {#if cardState.removeId && variant === "full"}
      <div class="ec-acts">
        <button type="button" class="btn btn--ghost btn--sm" disabled={removing || subjectStore.busy} title="Stop drawing this link — no fact changes" onclick={() => void removeWeak()}>{removing ? "Removing…" : "Remove link"}</button>
      </div>
    {/if}
  </div>
{/if}
{#if layoutInfo.running}
  <div class="layout-chip mono" aria-live="polite">
    <span class="spinner"></span>
    Arranging {store.nodes.length.toLocaleString()} dots
  </div>
{/if}

<style>
  .canvas {
    position: absolute;
    inset: 0;
    background:
      radial-gradient(ellipse at 50% 45%, transparent 35%, var(--graph-vignette) 100%),
      linear-gradient(var(--graph-grid) 1px, transparent 1px) 0 0 / 32px 32px,
      linear-gradient(90deg, var(--graph-grid) 1px, transparent 1px) 0 0 / 32px 32px,
      var(--graph-bg);
    overflow: hidden;
  }
  .canvas.pane {
    background:
      radial-gradient(ellipse at 50% 45%, transparent 30%, var(--graph-vignette) 100%),
      linear-gradient(var(--graph-grid) 1px, transparent 1px) 0 0 / 28px 28px,
      linear-gradient(90deg, var(--graph-grid) 1px, transparent 1px) 0 0 / 28px 28px,
      var(--graph-bg);
  }
  .ambient {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    display: block;
  }
  .canvas.worlded,
  .canvas.pane.worlded {
    background: transparent;
  }
  .edge-card {
    position: absolute;
    z-index: 12;
    display: grid;
    gap: 5px;
    min-width: 180px;
    max-width: 290px;
    padding: 9px 11px;
    font-size: var(--fs-12);
    color: var(--text-1);
    background: var(--bg-glass);
    backdrop-filter: blur(16px) saturate(140%);
    border: 1px solid var(--line-strong);
    border-radius: calc(10px * var(--radius-scale));
    box-shadow: var(--shadow-1);
    pointer-events: auto;
  }
  .ec-rel {
    display: flex;
    align-items: center;
    gap: 7px;
    color: var(--text-0);
  }
  .ec-rel b {
    font-weight: 600;
  }
  .ec-swatch {
    flex: none;
    width: 18px;
    height: 0;
    border-top: 1.5px solid var(--text-1);
  }
  .ec-swatch--tentative {
    border-top-style: dashed;
  }
  .ec-swatch--ended {
    border-top: 1.5px dashed var(--text-2);
    position: relative;
  }
  .ec-swatch--ended::after {
    content: "";
    position: absolute;
    right: 0;
    top: -4.5px;
    height: 7px;
    border-right: 1.5px solid var(--text-2);
  }
  .ec-swatch--weak {
    border-top: 1.5px dotted var(--text-2);
    opacity: 0.7;
  }
  .ec-ended {
    height: 18px;
    font-size: 10.5px;
    color: var(--text-2);
    background: var(--bg-3);
    border-color: transparent;
  }
  .ec-dir {
    color: var(--text-1);
  }
  .ec-meta {
    display: flex;
    align-items: center;
    gap: 7px;
    flex-wrap: wrap;
  }
  .ec-src {
    font-size: var(--fs-11);
    color: var(--text-2);
  }
  .ec-note {
    font-size: var(--fs-11);
    color: var(--text-2);
  }
  .ec-acts {
    display: flex;
    justify-content: flex-end;
  }
  .layout-chip {
    position: absolute;
    left: 50%;
    bottom: 20px;
    transform: translateX(-50%);
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 6px 12px;
    font-size: var(--fs-11);
    color: var(--text-1);
    background: var(--bg-glass);
    backdrop-filter: blur(16px) saturate(140%);
    border: 1px solid var(--line-strong);
    border-radius: var(--r-chip);
    pointer-events: none;
    animation: fade-up var(--dur-2) var(--ease);
  }
</style>
