<script lang="ts">
  // Two rail items: the getting-started checklist (a progress ring that retires itself when every
  // item is done) and Help (tour, sample data, tips, shortcuts, docs).
  import { untrack } from "svelte";
  import Icon from "../Icon.svelte";
  import { tutorial } from "../../lib/tutorial/store.svelte";
  import { STEPS } from "../../lib/tutorial/steps";
  import { trySample } from "../../lib/tutorial/sample";
  import { ui } from "../../lib/stores/ui.svelte";
  import { openExternal } from "../../lib/external";
  import { FEEDBACK_EMAIL, feedbackUrl } from "../../lib/feedback";
  import { memory } from "../../lib/stores/memory.svelte";

  /** the website's docs — set in vite.config.ts (default github.com/jvattimo1/canongraph#readme, overridable with
   * VITE_CG_DOCS_URL at build time); shown and copied, never fetched */
  const DOCS: string = (import.meta.env.VITE_CG_DOCS_URL as string | undefined) || "github.com/jvattimo1/canongraph#readme";

  let wrap: HTMLDivElement | undefined = $state();
  let copied = $state(false);
  let sampleBusy = $state(false);
  let sampleErr = $state<string | null>(null);

  const total = $derived(tutorial.checklist.length);
  const done = $derived(tutorial.checklistDone);
  const allDone = $derived(done >= total);
  const R = 8;
  const C = 2 * Math.PI * R;

  // every item done: a small moment, then the checklist retires itself when it is closed
  let celebrated = false;
  $effect(() => {
    if (allDone && tutorial.showChecklist && !celebrated) {
      celebrated = true;
      untrack(() => ui.celebrate("You're all set", "Every getting-started step is done. Help keeps the tour and tips.", "check"));
    }
  });
  $effect(() => {
    if (allDone && tutorial.showChecklist && !tutorial.checklistOpen) untrack(() => tutorial.retireChecklist());
  });

  function onWindowClick(e: MouseEvent) {
    if ((tutorial.helpOpen || tutorial.checklistOpen) && wrap && !wrap.contains(e.target as Node)) {
      tutorial.helpOpen = false;
      tutorial.checklistOpen = false;
    }
  }
  function onKey(e: KeyboardEvent) {
    if (e.key === "Escape" && (tutorial.helpOpen || tutorial.checklistOpen)) {
      tutorial.helpOpen = false;
      tutorial.checklistOpen = false;
    }
  }

  async function sample() {
    sampleBusy = true;
    sampleErr = await trySample({ tour: !tutorial.p.toured });
    sampleBusy = false;
    if (!sampleErr) tutorial.helpOpen = false;
  }

  let feedbackErr = $state(false);
  async function feedback() {
    feedbackErr = (await openExternal(feedbackUrl())) !== null;
    if (!feedbackErr) tutorial.helpOpen = false;
  }

  async function copyDocs() {
    try {
      await navigator.clipboard.writeText(DOCS);
      copied = true;
      setTimeout(() => (copied = false), 1500);
    } catch {
      /* the address is on screen to select by hand */
    }
  }
</script>

<svelte:window onclick={onWindowClick} onkeydown={onKey} />

<div class="rh" bind:this={wrap}>
  {#if tutorial.showChecklist}
    <button
      type="button"
      class="item"
      class:active={tutorial.checklistOpen}
      data-tour="checklist"
      aria-label="Getting started — {done} of {total} done"
      aria-expanded={tutorial.checklistOpen}
      onclick={(e) => {
        e.stopPropagation();
        tutorial.checklistOpen = !tutorial.checklistOpen;
        tutorial.helpOpen = false;
      }}
    >
      <svg width="22" height="22" viewBox="0 0 22 22" aria-hidden="true">
        <circle cx="11" cy="11" r={R} class="track" />
        <circle cx="11" cy="11" r={R} class="prog" stroke-dasharray={C} stroke-dashoffset={C * (1 - done / total)} />
      </svg>
      <span class="count mono num">{done}</span>
      <span class="tipx" role="tooltip">Getting started · {done}/{total}</span>
    </button>
  {/if}
  <button
    type="button"
    class="item"
    class:active={tutorial.helpOpen}
    data-tour="help"
    aria-label="Help"
    aria-expanded={tutorial.helpOpen}
    onclick={(e) => {
      e.stopPropagation();
      tutorial.helpOpen = !tutorial.helpOpen;
      tutorial.checklistOpen = false;
    }}
  >
    <Icon name="help" size={19} />
    {#if tutorial.resumable}<span class="dotx" aria-label="tour paused"></span>{/if}
    <span class="tipx" role="tooltip">Help</span>
  </button>

  {#if tutorial.checklistOpen}
    <div class="pop glass pop-in" role="dialog" aria-label="Getting started">
      <div class="ph">
        <b>Getting started</b>
        <span class="mono faint num">{done}/{total}</span>
      </div>
      <ul class="cl stagger">
        {#each tutorial.checklist as c, i (c.id)}
          <li style:--i={i}>
            <button type="button" class="ci" class:done={c.done} onclick={() => { tutorial.checklistOpen = false; ui.go(c.screen, c.param ?? null); }}>
              <span class="box" aria-hidden="true">{#if c.done}<Icon name="check" size={11} stroke={2.6} />{/if}</span>
              <span class="cl-l">{c.label}</span>
              <span class="sr">{c.done ? "done" : "not done yet"}</span>
            </button>
          </li>
        {/each}
      </ul>
      <div class="pf">
        {#if allDone}
          <span class="faint">All done — this list will tidy itself away.</span>
        {:else}
          <button type="button" class="btn btn--sm btn--primary" onclick={() => (tutorial.resumable ? tutorial.resume() : tutorial.start(0))}>{tutorial.resumable ? "Resume the tour" : "Take the tour"}</button>
          <button type="button" class="btn btn--sm btn--ghost" onclick={() => tutorial.retireChecklist()}>Hide</button>
        {/if}
      </div>
    </div>
  {/if}

  {#if tutorial.helpOpen}
    <div class="pop glass pop-in help" role="menu" aria-label="Help">
      <div class="ph"><b>Help</b></div>
      {#if tutorial.resumable}
        <button type="button" role="menuitem" class="mi" onclick={() => tutorial.resume()}>
          <Icon name="arrow-right" size={14} /><span>Resume the tour <span class="faint">· step {tutorial.step.n} of {STEPS.length}</span></span>
        </button>
      {/if}
      <button type="button" role="menuitem" class="mi" onclick={() => tutorial.start(0)}>
        <Icon name="refresh" size={14} /><span>{tutorial.p.toured || tutorial.resumable ? "Replay the tour" : "Take the tour"} <span class="faint">· {tutorial.total} short steps</span></span>
      </button>
      <button type="button" role="menuitem" class="mi" disabled={sampleBusy} onclick={() => void sample()}>
        <Icon name="file" size={14} /><span>{sampleBusy ? "Creating the sample…" : "Try it with sample data"}</span>
      </button>
      {#if sampleErr}<p class="err">{sampleErr}</p>{/if}
      <button type="button" role="menuitem" class="mi" onclick={() => tutorial.resetTips()}>
        <Icon name="info" size={14} /><span>Show tips again</span>
      </button>
      <button type="button" role="menuitem" class="mi" onclick={() => { tutorial.helpOpen = false; ui.shortcutsOpen = true; }}>
        <Icon name="command" size={14} /><span>Keyboard shortcuts</span><span class="kbd">?</span>
      </button>
      {#if !tutorial.showChecklist}
        <button type="button" role="menuitem" class="mi" onclick={() => { tutorial.p = { ...tutorial.p, checklistRetired: false }; tutorial.helpOpen = false; tutorial.checklistOpen = true; }}>
          <Icon name="check" size={14} /><span>Getting-started checklist</span>
        </button>
      {/if}
      <div class="hairline"></div>
      <button type="button" role="menuitem" class="mi" data-testid="send-feedback" onclick={() => void feedback()}>
        <Icon name="external" size={14} /><span>Send feedback <span class="faint">· opens our website</span></span>
      </button>
      {#if feedbackErr}<p class="err">Your browser did not open. Write to <span class="selectable">{FEEDBACK_EMAIL}</span></p>{/if}
      <div class="docs">
        <span class="faint">Documentation</span>
        <span class="url mono selectable">{DOCS}</span>
        <button type="button" class="btn btn--ghost btn--icon btn--sm" aria-label="Copy the documentation address" onclick={() => void copyDocs()}><Icon name={copied ? "check" : "copy"} size={13} /></button>
      </div>
      {#if memory.active}<p class="foot faint mono">CanonGraph · {memory.active}</p>{/if}
    </div>
  {/if}
</div>

<style>
  .rh {
    position: relative;
    display: flex;
    flex-direction: column;
    align-items: center; /* the two round buttons sit on the rail's centre line, like every item */
    gap: 4px;
    margin-bottom: 4px;
  }
  .item {
    position: relative;
    width: 38px;
    height: 38px;
    display: grid;
    place-items: center;
    border-radius: calc(10px * var(--radius-scale));
    color: var(--text-2);
    transition:
      color var(--dur-1) var(--ease),
      background var(--dur-1) var(--ease);
  }
  .item:hover,
  .item.active {
    color: var(--text-0);
    background: var(--bg-2);
  }
  .track {
    fill: none;
    stroke: var(--bg-4);
    stroke-width: 2.2;
  }
  .prog {
    fill: none;
    stroke: var(--accent);
    stroke-width: 2.2;
    stroke-linecap: round;
    transform: rotate(-90deg);
    transform-origin: 11px 11px;
    transition: stroke-dashoffset var(--dur-5) var(--ease-spring);
  }
  .count {
    position: absolute;
    font-size: 9.5px;
    font-weight: 600;
    color: var(--text-0);
  }
  .dotx {
    position: absolute;
    top: 8px;
    right: 8px;
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--accent);
    box-shadow: 0 0 0 2px var(--bg-0);
  }
  .tipx {
    position: absolute;
    left: calc(100% + 12px);
    top: 50%;
    transform: translate(-4px, -50%);
    padding: 5px 10px;
    white-space: nowrap;
    font-size: var(--fs-12);
    font-weight: 500;
    color: var(--text-0);
    background: var(--bg-3);
    border: 1px solid var(--line-strong);
    border-radius: calc(7px * var(--radius-scale));
    box-shadow: var(--shadow-2);
    opacity: 0;
    pointer-events: none;
    transition:
      opacity var(--dur-1) var(--ease),
      transform var(--dur-1) var(--ease);
  }
  .item:hover .tipx,
  .item:focus-visible .tipx {
    opacity: 1;
    transform: translate(0, -50%);
    transition-delay: 250ms;
  }
  .item.active .tipx {
    opacity: 0;
  }
  .pop {
    background: var(--bg-2);
    backdrop-filter: none;
    -webkit-backdrop-filter: none;
    position: absolute;
    left: calc(100% + 14px);
    bottom: 0;
    width: 290px;
    padding: 10px;
    z-index: 60;
  }
  .ph {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    padding: 2px 6px 8px;
    font-size: var(--fs-13);
    color: var(--text-0);
  }
  .cl {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 1px;
  }
  .ci {
    width: 100%;
    display: flex;
    align-items: center;
    gap: 10px;
    height: 32px;
    padding: 0 8px;
    border-radius: calc(7px * var(--radius-scale));
    text-align: left;
    font-size: var(--fs-13);
    color: var(--text-0);
  }
  .ci:hover {
    background: var(--bg-3);
  }
  .ci.done .cl-l {
    color: var(--text-2);
    text-decoration: line-through;
    text-decoration-color: var(--line-strong);
  }
  .box {
    width: 16px;
    height: 16px;
    flex: none;
    display: grid;
    place-items: center;
    border-radius: calc(5px * var(--radius-scale));
    border: 1.4px solid var(--line-strong);
    color: var(--text-on-accent);
    transition: background var(--dur-2) var(--ease);
  }
  .ci.done .box {
    background: var(--ok);
    border-color: var(--ok);
  }
  .sr {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip: rect(0 0 0 0);
  }
  .pf {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 10px 6px 2px;
    font-size: var(--fs-12);
  }
  .mi {
    width: 100%;
    display: flex;
    align-items: center;
    gap: 10px;
    min-height: 32px;
    padding: 0 8px;
    border-radius: calc(7px * var(--radius-scale));
    text-align: left;
    font-size: var(--fs-13);
    color: var(--text-0);
  }
  .mi:hover:not(:disabled),
  .mi:focus-visible {
    background: var(--bg-3);
  }
  .mi .kbd {
    margin-left: auto;
  }
  .mi :global(svg) {
    color: var(--text-2);
    flex: none;
  }
  .hairline {
    height: 1px;
    background: var(--line);
    margin: 8px 4px;
  }
  .docs {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 0 8px;
    font-size: var(--fs-12);
  }
  .url {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-size: var(--fs-11);
    color: var(--text-1);
  }
  .err {
    margin: 2px 8px 6px;
    font-size: var(--fs-11);
    color: var(--danger);
  }
  .foot {
    margin: 8px 8px 0;
    font-size: var(--fs-11);
  }
</style>
