<script lang="ts">
  // cg160 — one line of the Briefing: the question to answer (the largest text), then its sources
  // with their place, then ONE visible action (Settle; See them). The rest (Open, Ask, Client
  // question, Later) sit in the ··· menu. The line itself is focusable: arrows move between lines
  // (the screen handles them), Enter opens its source, Tab reaches its actions.
  import { tick } from "svelte";
  import Icon from "./Icon.svelte";
  import { arrivedText, dayText, settleChoices, sideLetter, sinceText, sourceText, type Line, type Side } from "../lib/briefing";
  import { briefingStore as B } from "../lib/stores/briefing.svelte";

  interface Props {
    item: Line;
    /** 1-based rank shown on Still open lines */
    rank?: number | null;
    onopen: (s: Side) => void;
    onsee: () => void;
    onask: (q: string) => void;
  }
  let { item, rank = null, onopen, onsee, onask }: Props = $props();

  const id = $derived(item.line.id);
  const qid = $derived(`bq-${id}`);
  const sid = $derived(`bs-${id}`);
  const compact = $derived(item.kind === "disagree" && item.section === "still_open");

  let menuOpen = $state(false);
  let settling = $state(false);
  let answer = $state<"a" | "b" | "both" | null>(null);
  let reason = $state("");
  let menuBtn = $state<HTMLButtonElement | null>(null);
  let menuEl = $state<HTMLElement | null>(null);
  let lineEl = $state<HTMLElement | null>(null);

  interface Act { label: string; run: () => void }
  const acts = $derived.by<Act[]>(() => {
    if (item.kind === "arrived") {
      return [
        { label: "Ask about these documents", run: () => onask(item.line.from ? `What is in the ${arrivedText(item.line).lead.replace(/ on .*/, "")} from ${item.line.from}?` : `What is in the ${arrivedText(item.line).lead.replace(/ imported .*/, "")} of this project?`) },
        { label: "Later (3 days)", run: () => void B.later(id) },
      ];
    }
    const l = item.line;
    return [
      ...l.sides.map((s, i) => ({ label: `Open ${sideLetter(i)}: ${sourceText(s)}`, run: () => onopen(s) })),
      { label: "Ask about this", run: () => onask(l.question) },
      { label: "Add to client questions", run: () => void B.clientQuestion(id) },
      { label: "Later (3 days)", run: () => void B.later(id) },
    ];
  });

  async function openMenu() {
    menuOpen = true;
    await tick();
    menuEl?.querySelector<HTMLElement>("[role=menuitem]")?.focus();
  }
  function closeMenu(focusBack = true) {
    menuOpen = false;
    if (focusBack) menuBtn?.focus();
  }
  function menuKey(e: KeyboardEvent) {
    const items = [...(menuEl?.querySelectorAll<HTMLElement>("[role=menuitem]") ?? [])];
    const i = items.indexOf(document.activeElement as HTMLElement);
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      e.stopPropagation();
      const n = items.length;
      items[(i + (e.key === "ArrowDown" ? 1 : n - 1)) % n]?.focus();
    } else if (e.key === "Home" || e.key === "End") {
      e.preventDefault();
      items[e.key === "Home" ? 0 : items.length - 1]?.focus();
    } else if (e.key === "Escape" || e.key === "Tab") {
      if (e.key === "Escape") e.preventDefault();
      e.stopPropagation();
      closeMenu(e.key === "Escape");
    }
  }
  function pick(a: Act) {
    closeMenu(false);
    lineEl?.focus();
    a.run();
  }
  function outside(e: MouseEvent) {
    if (menuOpen && !menuEl?.contains(e.target as Node) && !menuBtn?.contains(e.target as Node)) closeMenu(false);
  }

  /** Enter on the line itself opens its source (or, for an import, the documents). */
  function lineKey(e: KeyboardEvent) {
    if (e.target !== e.currentTarget || e.key !== "Enter") return;
    e.preventDefault();
    if (item.kind === "arrived") onsee();
    else if (item.line.sides[0]) onopen(item.line.sides[0]);
  }

  async function startSettle() {
    settling = true;
    answer = null;
    reason = "";
    await tick();
    lineEl?.querySelector<HTMLInputElement>(".settle input[type=radio]")?.focus();
  }
  async function save() {
    if (item.kind !== "disagree" || !answer) return;
    const ok = await B.settle(item.line, answer, reason);
    if (ok) settling = false;
  }
  function settleKey(e: KeyboardEvent) {
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      settling = false;
      lineEl?.focus();
    }
  }
</script>

<svelte:window onclick={outside} />

<!-- A line is a focusable list item (like an ARIA feed article): arrows move between lines, Enter
     opens its source, Tab reaches its buttons. -->
<!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
<li
  class="bl"
  class:compact
  class:arrived={item.kind === "arrived"}
  tabindex="0"
  data-bline={id}
  data-testid="briefing-line"
  aria-labelledby={qid}
  aria-describedby={item.kind === "disagree" && !compact ? sid : undefined}
  bind:this={lineEl}
  onkeydown={lineKey}
>
  <div class="top">
    {#if rank != null}<span class="rank mono" aria-hidden="true">{rank}</span>{/if}
    {#if item.kind === "arrived"}
      {@const t = arrivedText(item.line)}
      <span class="glyph" aria-hidden="true"><Icon name="folder" size={15} /></span>
      <p class="q arr" id={qid} title={t.from ? `${t.lead} · ${t.from}` : t.lead}><b>{t.lead}</b>{#if t.from}<span class="from">{" · "}{t.from}</span>{/if}</p>
    {:else}
      <p class="q" id={qid} title={item.line.question} data-testid="line-question">{item.line.question}</p>
      {#if compact}
        <span class="since" data-testid="line-since">{sinceText(item.line)}</span>
      {:else if item.line.returned}
        <span class="tag" data-testid="line-returned"><Icon name="history" size={11} />{sinceText(item.line)}</span>
      {/if}
    {/if}

    <span class="acts">
      {#if item.kind === "arrived"}
        <button type="button" class="btn btn--sm" onclick={onsee} data-testid="see-them">See them</button>
      {:else}
        <button type="button" class="btn btn--sm" class:btn--ghost={compact} aria-expanded={settling} disabled={B.busyId === id} onclick={() => (settling ? (settling = false) : void startSettle())} data-testid="settle">Settle</button>
      {/if}
      <span class="menu-wrap">
        <button
          type="button"
          class="more"
          aria-label="More actions"
          aria-haspopup="menu"
          aria-expanded={menuOpen}
          bind:this={menuBtn}
          onclick={() => (menuOpen ? closeMenu() : void openMenu())}
          data-testid="line-menu"
        >
          <span class="d"></span><span class="d"></span><span class="d"></span>
        </button>
        {#if menuOpen}
          <ul class="menu" role="menu" aria-label="Actions" bind:this={menuEl} tabindex="-1" onkeydown={menuKey}>
            {#each acts as a, ki (a.label + "#" + ki)}
              <li role="none"><button type="button" role="menuitem" tabindex="-1" title={a.label} onclick={() => pick(a)}><span class="truncate">{a.label}</span></button></li>
            {/each}
          </ul>
        {/if}
      </span>
    </span>
  </div>

  {#if item.kind === "disagree" && !compact}
    <ul class="sides" id={sid} aria-label="Sources">
      {#each item.line.sides as s, i (i)}
        <li class="side">
          <span class="letter mono" aria-label="Side {sideLetter(i)}">{sideLetter(i)}</span>
          <span class="val" title={s.value}>{s.value}</span>
          <button type="button" class="src" tabindex="-1" title="Open {s.document}{s.where ? ', ' + s.where : ''} — “{s.quote}”" onclick={() => onopen(s)}>
            <Icon name="file" size={12} />
            <span class="doc truncate" data-testid="side-document">{s.document}</span>
            {#if s.where}<span class="where mono">{s.where}</span>{/if}
          </button>
          <!-- always four cells a side: the sides share one grid, and a side with no date used to
               leave a hole that pushed the next side's letter and value into the wrong columns -->
          <span class="date">{s.date ? dayText(s.date) : ""}</span>
        </li>
      {/each}
    </ul>
  {/if}

  {#if settling && item.kind === "disagree"}
    {@const l = item.line}
    <!-- svelte-ignore a11y_no_noninteractive_element_interactions (Escape closes the panel) -->
    <form class="settle" aria-label="Settle: {l.question}" onsubmit={(e) => { e.preventDefault(); void save(); }} onkeydown={settleKey} data-testid="settle-panel">
      <fieldset>
        <legend>Which is right?</legend>
        {#each settleChoices(l) as c, ci (c.answer + "#" + ci)}
          {@const s = c.answer === "both" ? null : l.sides[ci]}
          <label class="choice" class:on={answer === c.answer}>
            <input type="radio" name="settle-{id}" value={c.answer} bind:group={answer} />
            <span class="c-main">
              <b class="c-label">{c.label}{#if s}<span class="c-val" title={s.value}>: {s.value}</span>{/if}</b>
              {#if s}<span class="c-quote" title={s.quote}>“{s.quote}” — {sourceText(s)}</span>{:else}<span class="c-quote">Both figures stand; say why if you like.</span>{/if}
            </span>
          </label>
        {/each}
      </fieldset>
      <div class="s-foot">
        <input class="input reason" type="text" maxlength="400" placeholder="Reason (optional)" aria-label="Reason (optional)" bind:value={reason} />
        <button type="button" class="btn btn--ghost btn--sm" onclick={() => { settling = false; lineEl?.focus(); }}>Cancel</button>
        <button type="submit" class="btn btn--primary btn--sm" disabled={!answer || B.busyId === id} data-testid="settle-save">{B.busyId === id ? "Saving…" : "Save"}</button>
      </div>
    </form>
  {/if}
</li>

<style>
  .bl {
    position: relative;
    display: grid;
    gap: 8px;
    padding: 14px 16px 14px 18px;
    min-width: 0;
    outline: none;
    transition: background var(--dur-1) var(--ease);
  }
  .bl + :global(.bl) {
    border-top: 1px solid var(--line);
  }
  .bl:hover {
    background: var(--bg-2);
  }
  .bl:focus-visible {
    background: var(--bg-2);
    box-shadow: inset 3px 0 0 var(--accent), inset 0 0 0 1px var(--accent-ring);
  }
  .bl.compact {
    padding-top: 11px;
    padding-bottom: 11px;
  }
  .top {
    display: flex;
    align-items: center;
    gap: 10px;
    min-width: 0;
  }
  .rank {
    flex: none;
    width: 20px;
    height: 20px;
    display: grid;
    place-items: center;
    border-radius: 50%;
    border: 1px solid var(--line-strong);
    font-size: var(--fs-11);
    color: var(--text-1);
  }
  .glyph {
    flex: none;
    display: grid;
    place-items: center;
    width: 26px;
    height: 26px;
    border-radius: var(--r-small);
    background: var(--accent-soft);
    color: var(--accent);
  }
  /* the question: the largest text on a line; two lines at most, the rest in its title */
  .q {
    flex: 1 1 auto;
    min-width: 0;
    margin: 0;
    font-size: var(--fs-15);
    font-weight: 600;
    line-height: 1.4;
    color: var(--text-0);
    display: -webkit-box;
    -webkit-line-clamp: 2;
    line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
    overflow-wrap: anywhere;
  }
  .compact .q {
    font-weight: 550;
    -webkit-line-clamp: 1;
    line-clamp: 1;
  }
  .q.arr {
    -webkit-line-clamp: 1;
    line-clamp: 1;
  }
  .from {
    font-weight: 400;
    color: var(--text-1);
  }
  .since {
    flex: none;
    font-size: var(--fs-12);
    color: var(--text-2);
    white-space: nowrap;
  }
  .tag {
    flex: none;
    display: inline-flex;
    align-items: center;
    gap: 5px;
    height: 22px;
    padding: 0 8px;
    border-radius: var(--r-chip);
    border: 1px solid var(--line-strong);
    font-size: var(--fs-11);
    color: var(--text-1);
    white-space: nowrap;
  }
  .acts {
    flex: none;
    display: inline-flex;
    align-items: center;
    gap: 4px;
    margin-left: auto;
  }
  .menu-wrap {
    position: relative;
  }
  /* the menu button is quiet until the line is hovered or focused */
  .more {
    width: 28px;
    height: 28px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 2px;
    border-radius: var(--r-control);
    color: var(--text-1);
    opacity: 0.7;
    transition: opacity var(--dur-1) var(--ease), background var(--dur-1) var(--ease);
  }
  .bl:hover .more,
  .bl:focus-within .more,
  .more[aria-expanded="true"] {
    opacity: 1;
    color: var(--text-0);
  }
  .d {
    width: 3.5px;
    height: 3.5px;
    border-radius: 50%;
    background: currentColor;
  }
  .more:hover {
    background: var(--bg-3);
  }
  .menu {
    position: absolute;
    right: 0;
    top: calc(100% + 4px);
    z-index: 20;
    width: max-content;
    min-width: 200px;
    max-width: 340px;
    margin: 0;
    padding: 4px;
    list-style: none;
    border-radius: var(--r-panel);
    border: 1px solid var(--line-strong);
    background: var(--bg-glass-strong);
    backdrop-filter: blur(14px);
    box-shadow: var(--shadow-2);
  }
  .menu button {
    display: flex;
    width: 100%;
    min-width: 0;
    height: 30px;
    align-items: center;
    padding: 0 10px;
    border-radius: var(--r-small);
    font-size: var(--fs-13);
    color: var(--text-0);
    text-align: left;
  }
  .menu button:hover,
  .menu button:focus-visible {
    background: var(--accent-soft);
    outline: none;
  }
  /* sources: letter · value · document, place · date — each part clips on its own */
  /* the sides share one grid, so values and documents line up from A to B */
  .sides {
    list-style: none;
    margin: 0;
    padding: 0 0 0 2px;
    display: grid;
    grid-template-columns: 18px minmax(0, max-content) minmax(0, 1fr) auto;
    align-items: baseline;
    gap: 4px 12px;
    min-width: 0;
    font-size: var(--fs-13);
  }
  .side {
    display: contents;
  }
  .letter {
    font-size: var(--fs-11);
    color: var(--text-2);
    text-align: center;
  }
  .val {
    /* the value is the point of the line: it wraps, it is never cut */
    max-width: 300px;
    min-width: 0;
    font-weight: 600;
    color: var(--text-0);
    overflow-wrap: anywhere;
  }
  .src {
    display: inline-flex;
    align-items: baseline;
    gap: 6px;
    min-width: 0;
    max-width: 100%;
    padding: 0;
    color: var(--text-1);
    text-align: left;
    justify-self: start;
  }
  .src :global(svg) {
    flex: none;
    align-self: center;
    color: var(--text-2);
  }
  .src:hover .doc {
    color: var(--accent);
    text-decoration: underline;
    text-underline-offset: 2px;
  }
  .doc {
    min-width: 0;
  }
  .where {
    flex: 0 1 auto;
    min-width: 40px;
    max-width: 200px;
    font-size: var(--fs-11);
    color: var(--text-2);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .doc {
    flex: 0 1 auto;
  }
  .date {
    font-size: var(--fs-12);
    color: var(--text-2);
    white-space: nowrap;
  }
  /* Settle, inline under the line */
  .settle {
    display: grid;
    gap: 10px;
    margin-top: 4px;
    padding: 12px;
    border-radius: var(--r-panel);
    border: 1px solid var(--line);
    background: var(--bg-1);
    min-width: 0;
  }
  fieldset {
    border: 0;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 6px;
    min-width: 0;
  }
  legend {
    padding: 0;
    margin-bottom: 6px;
    font-size: var(--fs-12);
    font-weight: 600;
    color: var(--text-1);
  }
  .choice {
    display: flex;
    gap: 10px;
    align-items: flex-start;
    padding: 8px 10px;
    border-radius: var(--r-control);
    border: 1px solid var(--line);
    cursor: pointer;
    min-width: 0;
  }
  .choice.on {
    border-color: var(--accent);
    background: var(--accent-softer);
  }
  .choice input {
    margin-top: 3px;
    accent-color: var(--accent);
  }
  .c-main {
    display: grid;
    gap: 2px;
    min-width: 0;
  }
  .c-label {
    font-size: var(--fs-13);
    color: var(--text-0);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .c-val {
    font-weight: 600;
  }
  .c-quote {
    display: block;
    font-size: var(--fs-12);
    color: var(--text-2);
    min-width: 0;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .s-foot {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .reason {
    flex: 1 1 auto;
    min-width: 0;
    max-width: 420px;
    margin-right: auto;
  }
</style>
