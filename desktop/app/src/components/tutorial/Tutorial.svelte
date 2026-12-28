<script lang="ts">
  // The tutorial's one mount point: the tour's coach mark (a spotlight on the REAL control and a
  // small card beside it), first-visit tips, and the wiring that turns real events into signals.
  // It never blocks the app — every click goes through to the control underneath.
  import { onMount, untrack } from "svelte";
  import Icon from "../Icon.svelte";
  import { tutorial } from "../../lib/tutorial/store.svelte";
  import { STEPS, TIPS, isLastBeat, unseenTipIds } from "../../lib/tutorial/steps";
  import { TipLook } from "../../lib/tutorial/tipwatch";
  import { emitSignal, sampleNames, samplePath, wireSignals } from "../../lib/tutorial/signals";
  import { trySample } from "../../lib/tutorial/sample";
  import { ui } from "../../lib/stores/ui.svelte";
  import { ask } from "../../lib/stores/ask.svelte";
  import { memory } from "../../lib/stores/memory.svelte";
  import { importer } from "../../lib/stores/importer.svelte";
  import { library } from "../../lib/stores/library.svelte";

  onMount(() => {
    tutorial.load();
    void wireSignals();
  });

  // ---- UI-only signals (no engine call to observe) ----
  $effect(() => {
    if (ask.hoveredCard != null) untrack(() => emitSignal("citation-hovered"));
  });
  // a memory that already has documents has done the first checklist item
  $effect(() => {
    if (library.status === "loaded" && library.docs.length) untrack(() => tutorial.markDone("doc"));
  });

  // ---- the coach mark ----
  const beat = $derived(tutorial.running ? tutorial.beat : null);
  const step = $derived(beat ? tutorial.step : null);
  const inSample = $derived(tutorial.isSample(memory.active));
  let rect = $state<{ x: number; y: number; w: number; h: number } | null>(null);
  let anchorName = $state<string | null>(null);
  let missingSince = 0;
  let showFallback = $state(false);
  let card: HTMLDivElement | undefined = $state();
  let cardH = $state(180);
  let raf = 0;
  let sampleErr = $state<string | null>(null);
  /** another full-window moment is on screen (the first bloom): the coach waits its turn */
  let blocked = $state(false);

  // at the start of each beat, take the person to its screen (once — they are free to wander)
  let navigatedFor = -1;
  let scrolledFor = "";
  $effect(() => {
    const b = beat;
    const i = tutorial.beatIndex;
    if (!b || blocked) return;
    untrack(() => {
      if (navigatedFor === i) return;
      navigatedFor = i;
      showFallback = false;
      missingSince = 0;
      if (ui.route.screen !== b.screen) ui.go(b.screen, b.screenParam ?? null);
      // a new step starts clean: toasts from the last one (an "Undone" note) would cover its controls
      if (i > 0 && ui.toasts.length) ui.toasts = [];
      // a finished import tray would sit over the controls the tour points at
      if (importer.trayOpen && !importer.queue.some((q) => q.status === "queued" || q.status === "reading")) importer.trayOpen = false;
      queueMicrotask(() => card?.focus({ preventScroll: true }));
    });
  });

  /** laid out (not display:none) — it may be scrolled out of view; the tour scrolls it in */
  function rendered(el: Element): boolean {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  }

  function visible(el: Element): boolean {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth;
  }

  function track() {
    raf = requestAnimationFrame(track);
    const b = tutorial.running ? tutorial.beat : null;
    if (!b) {
      rect = null;
      return;
    }
    // another full-window moment is on screen (the first bloom, or a dialog the step does not live
    // in): the coach waits its turn rather than pointing at something behind it
    let busy = !!document.querySelector(".fb");
    if (!busy) {
      const modal = [...document.querySelectorAll('[aria-modal="true"]')].find((m) => !m.classList.contains("coach"));
      if (modal && !b.anchors.some((a) => modal.querySelector(`[data-tour="${a}"]`))) busy = true;
    }
    if (busy !== blocked) blocked = busy;
    if (busy) {
      rect = null;
      return;
    }
    let found: Element | null = null;
    let name: string | null = null;
    for (const a of b.anchors) {
      const el = document.querySelector(`[data-tour="${a}"]`);
      if (el && rendered(el)) {
        found = el;
        name = a;
        break;
      }
    }
    if (found) {
      const key = `${tutorial.beatIndex}:${name}`;
      if (scrolledFor !== key) {
        scrolledFor = key;
        const r0 = found.getBoundingClientRect();
        if (r0.top < 60 || r0.bottom > innerHeight - 20) found.scrollIntoView({ block: "center", behavior: ui.motionReduced ? "auto" : "smooth" });
      }
      const r = found.getBoundingClientRect();
      const n = { x: r.left, y: r.top, w: r.width, h: r.height };
      if (!rect || Math.abs(rect.x - n.x) > 0.5 || Math.abs(rect.y - n.y) > 0.5 || Math.abs(rect.w - n.w) > 0.5 || Math.abs(rect.h - n.h) > 0.5) rect = n;
      anchorName = name;
      missingSince = 0;
      if (showFallback) showFallback = false;
    } else {
      rect = null;
      anchorName = null;
      if (!missingSince) missingSince = performance.now();
      // the real control is not there (no checks waiting, nothing to check): after a moment,
      // say so plainly and offer to move on — it never pretends the action happened
      if (b.fallback && !showFallback && performance.now() - missingSince > 2500 && ui.route.screen === b.screen) showFallback = true;
    }
    if (card) cardH = card.offsetHeight;
  }

  $effect(() => {
    if (tutorial.running) {
      untrack(() => {
        cancelAnimationFrame(raf);
        raf = requestAnimationFrame(track);
      });
      return () => cancelAnimationFrame(raf);
    }
  });

  const PAD = 6;
  const CW = 320;
  const pos = $derived.by(() => {
    const W = typeof innerWidth === "number" ? innerWidth : 1440;
    const H = typeof innerHeight === "number" ? innerHeight : 900;
    if (!rect) return { left: W / 2 - CW / 2, top: H - cardH - 40, side: "none" as const };
    const r = { l: rect.x - PAD, t: rect.y - PAD, r: rect.x + rect.w + PAD, b: rect.y + rect.h + PAD };
    const gap = 14;
    const clampY = (y: number) => Math.max(12, Math.min(H - cardH - 12, y));
    const clampX = (x: number) => Math.max(12, Math.min(W - CW - 12, x));
    if (W - r.r > CW + gap + 12) return { left: r.r + gap, top: clampY(r.t), side: "right" as const };
    if (H - r.b > cardH + gap + 12) return { left: clampX(r.l), top: r.b + gap, side: "below" as const };
    if (r.t > cardH + gap + 12) return { left: clampX(r.l), top: r.t - gap - cardH, side: "above" as const };
    if (r.l > CW + gap + 12) return { left: r.l - gap - CW, top: clampY(r.t), side: "left" as const };
    return { left: clampX(W / 2 - CW / 2), top: H - cardH - 24, side: "none" as const };
  });

  function onKey(e: KeyboardEvent) {
    if (!tutorial.running) return;
    if (e.key === "Escape" && card && card.contains(document.activeElement)) {
      e.preventDefault();
      tutorial.pause();
    }
  }

  async function sampleDocs() {
    sampleErr = null;
    if (inSample) importer.enqueue(sampleNames().map(samplePath));
    else sampleErr = await trySample();
  }

  function typeForMe() {
    ask.query = "Who is the CFO of Harbor Analytics?";
    ui.focusAsk++;
  }

  // the "tour complete" note: shown for a few seconds from the moment the tour finishes
  let doneShown = $state(false);
  let doneTimer: ReturnType<typeof setTimeout> | null = null;
  $effect(() => {
    if (tutorial.flash !== "tour") return;
    untrack(() => {
      doneShown = true;
      if (doneTimer) clearTimeout(doneTimer);
      doneTimer = setTimeout(() => (doneShown = false), 3600);
    });
  });
  const v = $derived(beat && anchorName ? (beat.variants?.[anchorName] ?? null) : null);
  const stepPos = $derived(step ? STEPS.findIndex((s) => s.n === step.n) : 0);
  const beatInStep = $derived.by(() => {
    if (!step || !beat) return { i: 0, n: 1 };
    return { i: step.beats.findIndex((b) => b.id === beat.id), n: step.beats.length };
  });

  // ---- tips: the first time a surface is on screen ----
  // s8: the look runs only while some tip is still unseen (resetting the tips starts it again)
  const tipsPending = $derived(unseenTipIds(tutorial.p.tipsSeen).length > 0);
  const look = new TipLook(() => {
      if (tutorial.tip || tutorial.running) return;
      for (const [id, tip] of Object.entries(TIPS)) {
        if (tutorial.p.tipsSeen[id]) continue;
        const el = document.querySelector(`[data-tour="${tip.anchor}"]`);
        if (el && visible(el)) {
          tutorial.maybeTip(id);
          break;
        }
      }
  });
  $effect(() => {
    look.sync(tipsPending);
    return () => look.stop();
  });
  const tip = $derived(tutorial.tip ? TIPS[tutorial.tip] : null);
  let tipRect = $state<{ x: number; y: number; w: number; h: number } | null>(null);
  $effect(() => {
    const t = tip;
    if (!t) {
      tipRect = null;
      return;
    }
    const upd = () => {
      const el = document.querySelector(`[data-tour="${t.anchor}"]`);
      if (!el || !visible(el)) {
        // the surface went away before it was read — keep it for next time
        tutorial.tip = null;
        return;
      }
      const r = el.getBoundingClientRect();
      tipRect = { x: r.left, y: r.top, w: r.width, h: r.height };
    };
    upd();
    const iv = setInterval(upd, 300);
    return () => clearInterval(iv);
  });
  const tipPos = $derived.by(() => {
    if (!tipRect) return null;
    const W = innerWidth;
    const H = innerHeight;
    const w = 300;
    // beside the surface when there is room, else just inside its top-right corner
    let left = tipRect.x + tipRect.w - w - 12;
    let top = tipRect.y + 12;
    if (tipRect.h < 140) top = tipRect.y + tipRect.h + 10;
    left = Math.max(12, Math.min(W - w - 12, left));
    top = Math.max(12, Math.min(H - 160, top));
    return { left, top };
  });
</script>

<svelte:window onkeydown={onKey} />

{#if beat && !blocked}
  <div class="tour" class:still={ui.motionReduced} aria-hidden="false">
    {#if rect}
      <div class="spot" style:left="{rect.x - PAD}px" style:top="{rect.y - PAD}px" style:width="{rect.w + PAD * 2}px" style:height="{rect.h + PAD * 2}px"></div>
    {/if}
    <div
      class="coach glass"
      class:flash={!!tutorial.flash}
      bind:this={card}
      tabindex="-1"
      role="dialog"
      aria-modal="false"
      aria-labelledby="coach-t"
      aria-describedby="coach-b"
      data-beat={beat.id}
      data-anchor={anchorName ?? ""}
      style:left="{pos.left}px"
      style:top="{pos.top}px"
    >
      <div class="eyebrow">
        <span class="mono">Step {stepPos + 1} of {tutorial.total}</span>
        <span class="dots" aria-hidden="true">{#each STEPS as s, i (s.n)}<span class="dot" class:on={i === stepPos} class:done={i < stepPos}></span>{/each}</span>
      </div>
      <h3 id="coach-t" aria-live="polite">{showFallback && beat.fallback ? step?.title : v ? v.title : beat.title}</h3>
      <p id="coach-b">{showFallback && beat.fallback ? beat.fallback.body : v ? v.body : beat.body}</p>
      {#if beatInStep.n > 1}<p class="sub mono">{beatInStep.i + 1} / {beatInStep.n}</p>{/if}

      {#if beat.id === "drop"}
        <div class="extra">
          <button type="button" class="linkbtn" onclick={() => void sampleDocs()}><Icon name="file" size={12} /> {inSample ? "Add the sample documents" : "No file handy? Use sample data"}</button>
          {#if sampleErr}<span class="err">{sampleErr}</span>{/if}
        </div>
      {:else if beat.id === "ask" && inSample && !ask.query.trim()}
        <div class="extra"><button type="button" class="linkbtn" onclick={typeForMe}><Icon name="ask" size={12} /> Type it for me</button></div>
      {/if}
      {#if !rect && !showFallback && ui.route.screen !== beat.screen}
        <div class="extra"><button type="button" class="linkbtn" onclick={() => ui.go(beat.screen, beat.screenParam ?? null)}><Icon name="arrow-right" size={12} /> Take me there</button></div>
      {/if}

      <div class="acts">
        <button type="button" class="btn btn--ghost btn--sm" onclick={() => tutorial.skip()}>Skip tour</button>
        <button type="button" class="btn btn--ghost btn--sm" onclick={() => tutorial.pause()} title="Pause — resume from Help">Later <span class="kbd">esc</span></button>
        <!-- every beat can be moved past: Next (Finish on the last) — the beat's own action also advances -->
        {#if isLastBeat(tutorial.beatIndex)}
          <button type="button" class="btn btn--primary btn--sm" onclick={() => tutorial.advance()} title="Finish the tour — you can connect any time in Settings">Finish</button>
        {:else}
          <button type="button" class="btn btn--sm" class:btn--primary={showFallback || !beat.on.length} onclick={() => tutorial.advance()}>{showFallback && beat.fallback ? beat.fallback.label : "Next"}</button>
        {/if}
      </div>
    </div>
  </div>
{/if}

{#if doneShown}
  <div class="done-toast glass pop-in" role="status"><Icon name="check" size={14} stroke={2.2} /> Tour complete — replay it any time from Help.</div>
{/if}

{#if tip && tipPos}
  <div class="tip glass pop-in" role="note" aria-labelledby="tip-t" style:left="{tipPos.left}px" style:top="{tipPos.top}px" data-tip={tutorial.tip}>
    <div class="tip-h"><Icon name="info" size={13} /><b id="tip-t">{tip.title}</b></div>
    <p>{tip.body}</p>
    <button type="button" class="btn btn--sm" onclick={() => tutorial.dismissTip()}>Got it</button>
  </div>
{/if}

<style>
  .tour {
    position: fixed;
    inset: 0;
    /* above dialogs and below the ⌘K palette's 90s only when it is
       not the step: the coach hides behind unrelated dialogs by itself (see track()) */
    z-index: 93;
    pointer-events: none;
  }
  .spot {
    position: fixed;
    border-radius: calc(10px * var(--radius-scale));
    box-shadow:
      0 0 0 9999px var(--tour-scrim),
      0 0 0 2px var(--accent),
      0 0 22px var(--accent-glow);
    transition:
      left var(--dur-3) var(--ease-out),
      top var(--dur-3) var(--ease-out),
      width var(--dur-3) var(--ease-out),
      height var(--dur-3) var(--ease-out);
    animation: spot-pulse 2.4s var(--ease-in-out) infinite;
  }
  @keyframes spot-pulse {
    0%,
    100% {
      box-shadow:
        0 0 0 9999px var(--tour-scrim),
        0 0 0 2px var(--accent),
        0 0 18px var(--accent-glow);
    }
    50% {
      box-shadow:
        0 0 0 9999px var(--tour-scrim),
        0 0 0 3px var(--accent),
        0 0 30px var(--accent-glow);
    }
  }
  .still .spot {
    animation: none;
    transition: none;
  }
  /* opaque in every world and theme: a glass card over the WebGL graph let labels read through */
  .coach,
  .tip,
  .done-toast {
    background: var(--bg-2);
    backdrop-filter: none;
    -webkit-backdrop-filter: none;
  }
  .coach {
    position: fixed;
    width: 320px;
    padding: 14px 16px 12px;
    pointer-events: auto;
    outline: none;
    transition:
      left var(--dur-3) var(--ease-out),
      top var(--dur-3) var(--ease-out);
  }
  .still .coach {
    transition: none;
  }
  .coach:focus-visible {
    box-shadow: var(--glow-focus), var(--shadow-3);
  }
  .coach.flash {
    border-color: var(--ok);
  }
  .eyebrow {
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: var(--fs-11);
    color: var(--accent);
    letter-spacing: 0.04em;
  }
  .dots {
    display: flex;
    gap: 4px;
  }
  .dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--bg-4);
  }
  .dot.done {
    background: var(--ok);
  }
  .dot.on {
    background: var(--accent);
    box-shadow: 0 0 8px var(--accent-glow);
  }
  h3 {
    margin: 8px 0 4px;
    font-size: var(--fs-15);
    font-weight: 600;
    color: var(--text-0);
  }
  p {
    margin: 0;
    font-size: var(--fs-13);
    line-height: 1.5;
    color: var(--text-1);
  }
  .sub {
    margin-top: 6px;
    font-size: var(--fs-11);
    color: var(--text-2);
  }
  .extra {
    margin-top: 10px;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .linkbtn {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    align-self: flex-start;
    color: var(--accent);
    font-size: var(--fs-12);
  }
  .linkbtn:hover {
    text-decoration: underline;
  }
  .err {
    font-size: var(--fs-11);
    color: var(--danger);
  }
  .acts {
    display: flex;
    justify-content: flex-end;
    gap: 6px;
    margin-top: 12px;
  }
  .acts .btn:first-child {
    margin-right: auto;
  }
  .done-toast {
    position: fixed;
    left: 50%;
    top: 64px;
    transform: translateX(-50%);
    z-index: 94;
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 10px 16px;
    font-size: var(--fs-13);
    color: var(--text-0);
  }
  .done-toast :global(svg) {
    color: var(--ok);
  }
  .tip {
    position: fixed;
    z-index: 93; /* a tip can belong to a dialog (the table viewer) */
    width: 300px;
    padding: 12px 14px;
  }
  .tip-h {
    display: flex;
    align-items: center;
    gap: 7px;
    color: var(--accent);
    font-size: var(--fs-13);
  }
  .tip-h b {
    color: var(--text-0);
    font-weight: 600;
  }
  .tip p {
    margin: 6px 0 10px;
    font-size: var(--fs-12);
  }
</style>
