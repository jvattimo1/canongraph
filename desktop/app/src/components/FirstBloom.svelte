<script lang="ts">
  // The signature moment: the FIRST drop into an empty memory. The documents fly into the middle
  // and settle as a ring; as extraction writes facts (the /changes poller reloads the graph), each
  // new entity blooms out of the document that named it, with its name. When the engine goes
  // idle, the memory is ready — explore it or ask it something. One time per memory; Esc or Skip
  // ends it; reduced motion shows the same story as a calm, static summary.
  import { untrack } from "svelte";
  import Icon from "./Icon.svelte";
  import { importer } from "../lib/stores/importer.svelte";
  import { library } from "../lib/stores/library.svelte";
  import { graph } from "../lib/stores/graph.svelte";
  import { memory } from "../lib/stores/memory.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { rgba } from "../lib/worlds";
  import { typeLabel, typeVar } from "../lib/palette";

  const DONE_KEY = "cg.firstBloom.done";

  /** "technology" → "technologies", "process" → "processes" */
  function nounPlural(w: string, n: number): string {
    if (n === 1) return w;
    if (/[^aeiou]y$/.test(w)) return w.slice(0, -1) + "ies";
    if (/(s|x|z|ch|sh)$/.test(w)) return w + "es";
    return w + "s";
  }

  let on = $state(false);
  let phase = $state<"arriving" | "reading" | "ready">("arriving");
  let canvas: HTMLCanvasElement | undefined = $state();
  let started = 0;
  let files = $state<string[]>([]);
  // how many documents are being added. `files` is only the tiles the animation draws (at most
  // TILES), so the title must not count it: a 300-document import read "Adding 14 documents".
  const TILES = 14;
  let adding = $state(0);
  let before = 0; // items already finished in the queue when this import began: not part of it
  // a dropped folder is listed bit by bit, so the count follows the queue while the overlay is up
  // (and never falls: finished rows are trimmed from the queue)
  $effect(() => {
    const n = importer.current.length;
    untrack(() => {
      if (on) adding = Math.max(adding, n - before);
    });
  });
  const blooms = new Map<string, { label: string; type: string; doc: string | null; born: number; x: number; y: number }>();
  let seen = new Set<string>();
  let raf = 0;
  let entityCount = $state(0);
  let typeCounts = $state<[string, number][]>([]);
  let idleSince = 0;
  let wasEmpty = false;

  function done(): Record<string, boolean> {
    try {
      return JSON.parse(localStorage.getItem(DONE_KEY) || "{}");
    } catch {
      return {};
    }
  }

  // start: a drop lands in a memory with no documents and no entities. Emptiness is tracked while
  // the queue is idle (the library may load after mount), then read at the moment of the drop.
  const emptyNow = $derived(library.status === "loaded" && library.docs.length === 0 && graph.entityCount === 0);
  $effect(() => {
    const n = importer.current.length;
    const empty = emptyNow;
    untrack(() => {
      if (!n) {
        wasEmpty = empty;
        return;
      }
      if (on || !wasEmpty || done()[memory.active ?? ""]) return;
      begin();
    });
  });

  function begin() {
    on = true;
    phase = "arriving";
    started = performance.now();
    before = importer.current.filter((q) => q.status === "done" || q.status === "failed").length;
    adding = Math.max(1, importer.current.length - before);
    files = importer.current.map((q) => q.name).slice(0, TILES);
    blooms.clear();
    seen = new Set(graph.nodes.map((n) => n.id));
    entityCount = 0;
    typeCounts = [];
    idleSince = 0;
    try {
      localStorage.setItem(DONE_KEY, JSON.stringify({ ...done(), [memory.active ?? ""]: true }));
    } catch {
      /* the moment may play again — harmless */
    }
    requestAnimationFrame(() => {
      if (canvas && !ui.motionReduced) loop();
    });
  }

  // new entities in the graph → blooms (the graph store reloads on every /changes write)
  $effect(() => {
    void graph.nodes;
    untrack(() => {
      if (!on) return;
      // the graph usually loads without document nodes (hidden by default), so the citing document
      // is known only when it is present; otherwise the entity blooms from the nearest document
      const docName = new Map(graph.nodes.filter((n) => n.type === "document").map((n) => [n.id, n.label]));
      const docsOf = new Map<string, string>();
      for (const e of graph.edges) {
        if (e.kind !== "mention") continue;
        const d = docName.get(e.from) ?? docName.get(e.to);
        if (d) docsOf.set(docName.has(e.from) ? e.to : e.from, d);
      }
      const now = performance.now();
      let k = 0;
      for (const n of graph.nodes) {
        if (n.type === "document" || seen.has(n.id)) continue;
        seen.add(n.id);
        blooms.set(n.id, { label: n.label, type: n.type, doc: docsOf.get(n.id) ?? null, born: now + k * 90, x: 0, y: 0 });
        k++;
      }
      entityCount = blooms.size;
      const tc = new Map<string, number>();
      for (const b of blooms.values()) tc.set(b.type, (tc.get(b.type) ?? 0) + 1);
      typeCounts = [...tc].sort((a, b) => b[1] - a[1]).slice(0, 4);
      if (blooms.size && phase === "arriving") phase = "reading";
    });
  });

  // ready: nothing importing, nothing extracting, for a moment
  $effect(() => {
    if (!on) return;
    const t = setInterval(() => {
      const busy = importer.current.some((q) => q.status === "queued" || q.status === "reading") || importer.extracting > 0 || library.extractingCount > 0;
      const now = performance.now();
      if (busy) idleSince = 0;
      else if (!idleSince) idleSince = now;
      if ((idleSince && now - idleSince > 1600 && now - started > 3500) || now - started > 120000) {
        phase = "ready";
        clearInterval(t);
      }
    }, 400);
    return () => clearInterval(t);
  });

  function close() {
    on = false;
    cancelAnimationFrame(raf);
  }
  function explore() {
    close();
    ui.go("graph");
  }
  function askIt() {
    close();
    ui.go("ask");
    ui.focusAsk++;
  }
  function onKey(e: KeyboardEvent) {
    if (on && e.key === "Escape") close();
  }

  // ---- the canvas: documents fly in, entities bloom out of them ----------------------------------

  /** the current skin's hue for a type (worlds set --type-N to their own family) */
  function hueOf(type: string): string {
    return getComputedStyle(document.documentElement).getPropertyValue(typeVar(type)).trim();
  }

  function loop() {
    if (!on || !canvas) return;
    raf = requestAnimationFrame(loop);
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const W = canvas.clientWidth;
    const H = canvas.clientHeight;
    if (canvas.width !== Math.round(W * dpr)) {
      canvas.width = Math.round(W * dpr);
      canvas.height = Math.round(H * dpr);
    }
    const ctx = canvas.getContext("2d")!;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const now = performance.now();
    const t = (now - started) / 1000;
    const cx = W / 2;
    const cy = H * 0.46;
    const cs = getComputedStyle(document.documentElement);
    const accent = cs.getPropertyValue("--accent").trim();
    const text0 = cs.getPropertyValue("--text-0").trim();
    const text1 = cs.getPropertyValue("--text-1").trim();
    const bg1 = cs.getPropertyValue("--bg-1").trim();
    const font = cs.getPropertyValue("--font-sans").trim();
    const nDocs = Math.max(1, files.length);
    const ringR = Math.min(W, H) * 0.12;
    const docPos = new Map<string, { x: number; y: number }>();

    // documents: fly from below, land on a small ring
    files.forEach((name, i) => {
      const a = -Math.PI / 2 + (i / nDocs) * Math.PI * 2;
      const tx = cx + Math.cos(a) * ringR;
      const ty = cy + Math.sin(a) * ringR;
      const delay = i * 0.09;
      const k = Math.min(1, Math.max(0, (t - delay) / 0.9));
      const e = 1 - Math.pow(1 - k, 3);
      const sx = cx + (i - nDocs / 2) * 34;
      const sy = H + 60;
      const x = sx + (tx - sx) * e;
      const y = sy + (ty - sy) * e - Math.sin(e * Math.PI) * 60;
      docPos.set(name, { x: tx, y: ty });
      const card = 1 - e; // a file card while flying, a glowing node once landed
      ctx.save();
      ctx.globalAlpha = Math.min(1, k * 3);
      if (card > 0.05) {
        const w = 120 * card + 14;
        const h = 30 * card + 14;
        ctx.fillStyle = bg1;
        ctx.strokeStyle = accent;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.roundRect(x - w / 2, y - h / 2, w, h, 7);
        ctx.fill();
        ctx.stroke();
        if (card > 0.4) {
          ctx.fillStyle = text1;
          ctx.font = `500 11px ${font}`;
          ctx.textAlign = "center";
          ctx.fillText(name.length > 18 ? name.slice(0, 17) + "…" : name, x, y + 4);
        }
      } else {
        const pulse = 1 + 0.08 * Math.sin(t * 2.4 + i);
        const g = ctx.createRadialGradient(x, y, 0, x, y, 22 * pulse);
        g.addColorStop(0, accent);
        g.addColorStop(1, "transparent");
        ctx.globalAlpha = 0.35;
        ctx.fillStyle = g;
        ctx.fillRect(x - 24, y - 24, 48, 48);
        ctx.globalAlpha = 1;
        ctx.fillStyle = accent;
        ctx.beginPath();
        ctx.roundRect(x - 6, y - 7.5, 12, 15, 2.5);
        ctx.fill();
      }
      ctx.restore();
    });

    // entities: bloom out of the document that named them, into a phyllotaxis field around the
    // ring (golden angle — no two land on each other), kept clear of the panel at the bottom
    const fieldBottom = H - 250;
    const ry = Math.max(40, Math.min(fieldBottom - cy, cy - 40));
    const rx = Math.min(W / 2 - 60, ry * 1.9);
    const docList = [...docPos.entries()];
    const n = Math.max(blooms.size, 24);
    const placed: { x0: number; x1: number; y: number }[] = [];
    let i = 0;
    for (const [, b] of blooms) {
      const age = (now - b.born) / 1000;
      if (age < 0) {
        i++;
        continue;
      }
      if (!b.x) {
        const f = 0.3 + 0.7 * Math.sqrt((i + 0.5) / n);
        const a = i * 2.39996 - Math.PI / 2;
        b.x = cx + Math.cos(a) * rx * f;
        b.y = cy + Math.sin(a) * ry * f;
      }
      let home = b.doc ? docPos.get(b.doc) : undefined;
      if (!home && docList.length) {
        // nearest document by angle
        const ang = Math.atan2(b.y - cy, b.x - cx);
        let best = docList[0][1];
        let bd = Infinity;
        for (const [, p] of docList) {
          const d = Math.abs(Math.atan2(Math.sin(Math.atan2(p.y - cy, p.x - cx) - ang), Math.cos(Math.atan2(p.y - cy, p.x - cx) - ang)));
          if (d < bd) {
            bd = d;
            best = p;
          }
        }
        home = best;
      }
      home ??= { x: cx, y: cy };
      const k = Math.min(1, age / 0.8);
      const e = 1 - Math.pow(1 - k, 3);
      const x = home.x + (b.x - home.x) * e;
      const y = home.y + (b.y - home.y) * e;
      const hue = hueOf(b.type);
      // the line back to its document
      ctx.strokeStyle = hue;
      ctx.globalAlpha = 0.22 * e;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(home.x, home.y);
      ctx.lineTo(x, y);
      ctx.stroke();
      // the bloom: an expanding ring that fades, then the node
      if (age < 1.2) {
        ctx.globalAlpha = 0.5 * (1 - age / 1.2);
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.arc(x, y, 6 + age * 26, 0, Math.PI * 2);
        ctx.stroke();
      }
      ctx.globalAlpha = 1;
      ctx.fillStyle = hue;
      ctx.shadowColor = hue;
      ctx.shadowBlur = 12;
      ctx.beginPath();
      ctx.arc(x, y, 4.5 * (0.4 + 0.6 * e), 0, Math.PI * 2);
      ctx.fill();
      ctx.shadowBlur = 0;
      if (age > 0.35) {
        // a label only where it does not collide with one already drawn this frame
        ctx.font = `500 11.5px ${font}`;
        const label = b.label.length > 26 ? b.label.slice(0, 25) + "…" : b.label;
        const wText = ctx.measureText(label).width;
        const left = x < cx;
        const x0 = left ? x - 10 - wText : x + 10;
        const box = { x0: x0 - 4, x1: x0 + wText + 4, y };
        const hitsDot = [...blooms.values()].some((o) => o !== b && o.x && Math.abs(o.y - y) < 9 && o.x > box.x0 - 6 && o.x < box.x1 + 6);
        if (!hitsDot && !placed.some((p) => Math.abs(p.y - box.y) < 15 && p.x0 < box.x1 && box.x0 < p.x1)) {
          placed.push(box);
          ctx.globalAlpha = Math.min(1, (age - 0.35) * 3);
          ctx.fillStyle = text0;
          ctx.textAlign = "left";
          ctx.fillText(label, x0, y + 4);
        }
      }
      ctx.globalAlpha = 1;
      i++;
    }
    void rgba;
  }
</script>

<svelte:window onkeydown={onKey} />

{#if on}
  <div class="fb" role="dialog" aria-modal="true" aria-labelledby="fb-t" data-phase={phase}>
    {#if !ui.motionReduced}<canvas bind:this={canvas} class="cv" aria-hidden="true"></canvas>{/if}
    <div class="panel pop-in">
      <div class="eyebrow mono">{phase === "ready" ? "Ready" : phase === "reading" ? "Reading" : "Arriving"}</div>
      <h2 id="fb-t">
        {#if phase === "ready"}Your project is ready{:else if phase === "reading"}Finding people, companies and facts…{:else}Adding {adding <= 1 ? "your document" : `${adding.toLocaleString()} documents`}…{/if}
      </h2>
      <p class="line">
        {#if entityCount}<b class="num">{entityCount}</b> {entityCount === 1 ? "thing" : "things"} found{#if typeCounts.length}{" — "}{typeCounts.map(([t, n]) => `${n} ${nounPlural(typeLabel(t).toLowerCase(), n)}`).join(", ")}{/if}{:else}Each document becomes searchable at once; the graph grows as it is read.{/if}{#if importer.documentsAdded} <span data-testid="bloom-added">{importer.documentsAdded.toLocaleString()} documents added so far.</span>{/if}
      </p>
      {#if ui.motionReduced && entityCount}
        <div class="chips">
          {#each [...blooms.values()].slice(0, 18) as b, ki (b.label + "#" + ki)}<span class="chip">{b.label}</span>{/each}
        </div>
      {/if}
      <div class="acts">
        {#if phase === "ready"}
          <button type="button" class="btn btn--primary" onclick={explore}><Icon name="graph" size={14} /> Explore the graph</button>
          <button type="button" class="btn" onclick={askIt}><Icon name="ask" size={14} /> Ask it something</button>
        {:else}
          <span class="spinner"></span>
          <button type="button" class="btn btn--ghost btn--sm" onclick={close}>Skip</button>
        {/if}
      </div>
    </div>
  </div>
{/if}

<style>
  .fb {
    position: fixed;
    inset: 0;
    z-index: 70;
    background: radial-gradient(ellipse 70% 60% at 50% 46%, var(--accent-softer), transparent 70%), var(--bg-scrim);
    backdrop-filter: blur(6px);
    animation: fade-up var(--dur-3) var(--ease-out);
  }
  .cv {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
  }
  .panel {
    position: absolute;
    left: 50%;
    bottom: 64px;
    transform: translateX(-50%);
    width: min(560px, calc(100vw - 48px));
    padding: 18px 20px;
    border-radius: calc(16px * var(--radius-scale));
    background: var(--bg-glass-strong);
    border: 1px solid var(--line-strong);
    box-shadow: var(--shadow-3);
    text-align: center;
    display: grid;
    gap: 6px;
    justify-items: center;
  }
  .panel.pop-in {
    animation: fb-in var(--dur-4) var(--ease-spring) both;
  }
  @keyframes fb-in {
    from {
      opacity: 0;
      transform: translate(-50%, 12px) scale(0.97);
    }
    to {
      opacity: 1;
      transform: translate(-50%, 0);
    }
  }
  .eyebrow {
    font-size: 10.5px;
    letter-spacing: 0.12em;
    text-transform: uppercase;
    color: var(--accent);
  }
  h2 {
    margin: 0;
    font-size: var(--fs-18);
    font-weight: 600;
    letter-spacing: -0.01em;
  }
  .line {
    margin: 0;
    color: var(--text-1);
    font-size: var(--fs-13);
    line-height: 1.5;
  }
  .line b {
    color: var(--text-0);
  }
  .chips {
    display: flex;
    flex-wrap: wrap;
    gap: 5px;
    justify-content: center;
    margin-top: 4px;
  }
  .acts {
    display: flex;
    gap: 8px;
    align-items: center;
    margin-top: 8px;
  }
  .fb[data-phase="ready"] .panel {
    border-color: color-mix(in srgb, var(--ok) 40%, var(--line-strong));
    box-shadow: var(--shadow-3), 0 0 32px var(--ok-soft);
  }
  .fb[data-phase="ready"] .eyebrow {
    color: var(--ok);
  }
</style>
