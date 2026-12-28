<script lang="ts">
  // cg160 — Briefing: what do I not yet know about this project? Organised by time, quiet when
  // nothing is new. Sections in a fixed order (Arrived, Now disagrees, Still open), a section with
  // nothing to say is not drawn, and nothing moves while the person reads: newer lines wait behind
  // the "3 new lines (show)" bar. Design: ~/CanonGraph/Briefing — design (2026-11-30).md.
  import { untrack } from "svelte";
  import Icon from "../components/Icon.svelte";
  import Empty from "../components/Empty.svelte";
  import Waiting from "../components/Waiting.svelte";
  import QuietNote from "../components/QuietNote.svelte";
  import BriefingLine from "../components/BriefingLine.svelte";
  import { briefingStore as B } from "../lib/stores/briefing.svelte";
  import { conflictsShown } from "../lib/features";
  import { visibleBriefing, earlierText, headerLine, judgeText, updatingText, stillChecking, plural, projectTitle, showPossible, sectionsOf, weekdayText, workingText, type Line, type Section, type Side } from "../lib/briefing";
  import { library } from "../lib/stores/library.svelte";
  import { ask } from "../lib/stores/ask.svelte";
  import { ui } from "../lib/stores/ui.svelte";

  $effect(() => {
    untrack(() => {
      B.start("briefing");
      void B.load();
    });
    return () => B.stop("briefing"); // s2: leaving the screen drops this viewer; the rail and the Overview keep the poll
  });

  const b = $derived(visibleBriefing(B.shown));
  const sections = $derived(b ? sectionsOf(b) : []);
  const hasNew = $derived(B.count > 0);
  const nothingNew = $derived(!!b && b.header.state === "ready" && !hasNew);
  const working = $derived(b ? workingText(b.working) : null);
  const earlier = $derived(b ? earlierText(b.earlier) : null);
  const earlierSections = $derived<Section[]>(
    b?.earlier
      ? sectionsOf({ ...b, arrived: b.earlier.arrived, disagrees: b.earlier.disagrees, still_open: [], earlier: null }).map((s) => (s.key === "disagrees" ? { ...s, title: "Disagreements", note: "" } : s))
      : [],
  );

  function openSource(s: Side) {
    ui.go("library", s.doc_id);
    void library.openDetail(s.doc_id, s.char_start ?? undefined, s.char_end ?? undefined);
  }
  function seeDocuments() {
    ui.go("library");
  }
  function askAbout(q: string) {
    ask.query = q;
    ui.go("ask");
    ui.focusAsk++;
  }

  /** arrows move between lines (in reading order, across sections); Home/End jump */
  function navKey(e: KeyboardEvent) {
    const t = e.target as HTMLElement;
    if (!t?.dataset?.bline || !["ArrowDown", "ArrowUp", "Home", "End"].includes(e.key)) return;
    const lines = [...(e.currentTarget as HTMLElement).querySelectorAll<HTMLElement>("[data-bline]")];
    const i = lines.indexOf(t);
    const j = e.key === "Home" ? 0 : e.key === "End" ? lines.length - 1 : i + (e.key === "ArrowDown" ? 1 : -1);
    if (j < 0 || j >= lines.length) return;
    e.preventDefault();
    lines[j].focus();
    lines[j].scrollIntoView({ block: "nearest" });
  }
  const keyOf = (l: Line) => l.line.id;
</script>

{#snippet sectionBlock(s: Section, idp: string)}
  <section class="sec" aria-labelledby="{idp}-{s.key}" data-section={s.key} data-testid="briefing-section">
    <h2 class="sec-h" id="{idp}-{s.key}">{s.title}{#if s.note}<span class="sec-note">{" · "}{s.note}</span>{/if}</h2>
    <ul class="lines" role="list">
      {#each s.lines as l, i (keyOf(l))}
        <BriefingLine item={l} rank={s.key === "still_open" ? i + 1 : null} onopen={openSource} onsee={seeDocuments} onask={askAbout} />
      {/each}
    </ul>
    {#if s.key === "still_open" && b && b.more_open > 0}
      <button type="button" class="more-link" onclick={() => ui.go("conflicts")} data-testid="more-open">and {b.more_open.toLocaleString("en-GB")} more <Icon name="arrow-right" size={12} /> Findings</button>
    {/if}
  </section>
{/snippet}

<div class="briefing">
  <!-- svelte-ignore a11y_no_static_element_interactions -->
  <div class="page" onkeydown={navKey}>
    <header class="head">
      <div class="h-text">
        <h1>Briefing{#if b?.header.project}<span class="proj">{" · "}{projectTitle(b.header.project)}</span>{/if}</h1>
        {#if b && b.header.state === "ready"}
          <p class="sub" data-testid="briefing-header">{headerLine(b.header)}</p>
          {#if b.header.rules_only}<p class="sub faint">Found by plain rules only; {b.header.reader ?? "Claude"} is not checking these lines.</p>{/if}
          {#if updatingText(b)}<p class="sub faint" data-testid="briefing-updating">{updatingText(b)}</p>{/if}
        {/if}
      </div>
      {#if B.undo}
        <span class="undo" role="status" data-testid="caught-up-undo">Marked as read. <button type="button" class="btn btn--sm" onclick={() => void B.undoCaughtUp()}><Icon name="undo" size={12} />Undo</button></span>
      {:else if hasNew}
        <button type="button" class="btn btn--primary" disabled={B.busyId === "caught-up"} onclick={() => void B.caughtUp()} data-testid="caught-up"><Icon name="check" size={14} />I'm caught up</button>
      {/if}
    </header>

    <QuietNote text={B.note} />

    {#if B.pending > 0}
      <button type="button" class="pending" onclick={() => B.showPending()} data-testid="pending-bar">
        <Icon name="arrow-up" size={13} />{plural(B.pending, "new line")} <span class="faint">(show)</span>
      </button>
    {/if}

    {#if B.settledUndo}
      <p class="settled" role="status" data-testid="settled-undo">
        <Icon name="check" size={13} /><span class="truncate" title={`${B.settledUndo.question} — ${B.settledUndo.saved}`}>{B.settledUndo.saved} <span class="faint">{B.settledUndo.question}</span></span>
        <button type="button" class="btn btn--ghost btn--sm" onclick={() => void B.undoSettle()}><Icon name="undo" size={12} />Undo</button>
      </p>
    {/if}

    {#if B.waiting && !b}
      <Waiting retry={() => B.retryNow()} />
    {:else if B.status === "error" && !b}
      <Empty icon="alert" title="Could not load the briefing">{B.error}{#snippet actions()}<button type="button" class="btn btn--sm" onclick={() => void B.load()}>Try again</button>{/snippet}</Empty>
    {:else if !b}
      <div class="sk" aria-hidden="true">{#each [64, 150, 120] as h (h)}<span class="skeleton" style="height:{h}px"></span>{/each}</div>
    {:else if b.header.state === "empty"}
      <Empty icon="library" title="No documents in this project yet">{conflictsShown() ? "Add documents and the briefing tells you what arrived, where they disagree and what is still open." : "Add documents and the briefing tells you what arrived."}{#snippet actions()}<button type="button" class="btn btn--primary" onclick={() => ui.go("library")}>Go to Documents</button>{/snippet}</Empty>
    {:else if b.header.state === "preparing"}
      <div role="status" aria-live="polite" data-testid="briefing-preparing">
        <Empty icon="sunrise" title="Preparing your first briefing">
          CanonGraph has read {b.header.coverage.read.toLocaleString("en-GB")} of {plural(b.header.coverage.total, "document")}. The briefing fills in on its own; nothing to do meanwhile.
          {#snippet actions()}<button type="button" class="btn btn--ghost" onclick={() => ui.go("library")}>See the documents</button>{/snippet}
        </Empty>
      </div>
    {:else}
      {#if nothingNew}
        <div class="quiet" data-testid="nothing-new">
          <span class="q-icon" aria-hidden="true"><Icon name="check" size={16} /></span>
          <div class="q-text">
            {#if b.earlier && sections.length}
              <b>You're caught up.</b>
              <span>Here is what is still open.</span>
            {:else if sections.length}
              <b>Nothing new since {weekdayText(b.header.since)}.</b>
              <span>Here is what is still open.</span>
            {:else}
              {#if stillChecking(b)}
                <!-- cg164b: the judge has not read every candidate: "nothing open" would not be true yet -->
                <b data-testid="up-to-date">Nothing confirmed yet.</b>
                <span>Nothing new since {weekdayText(b.header.since)}; {b.header.reader ?? "Claude"} is still checking what the rules found.</span>
              {:else}
                <b data-testid="up-to-date">You're up to date.</b>
                <span>Nothing new since {weekdayText(b.header.since)}{conflictsShown() ? ", and nothing open" : ""}.</span>
              {/if}
            {/if}
          </div>
          <button type="button" class="btn btn--ghost btn--sm" onclick={() => askAbout("")}><Icon name="ask" size={13} />Ask about this project</button>
        </div>
      {/if}

      {#each sections as s (s.key)}
        {@render sectionBlock(s, "bs")}
      {/each}

      {#if judgeText(b)}
        <p class="sub faint judge" role="status" aria-live="polite" data-testid="judge-line">{judgeText(b)}</p>
      {/if}

      {#if showPossible(b)}
        <button type="button" class="more-link possible" onclick={() => ui.go("conflicts")} data-testid="possible">{plural(b.possible, "possible disagreement")} not yet sure enough to list <Icon name="arrow-right" size={12} /> Findings</button>
      {/if}

      {#if earlier}
        <section class="earlier" aria-label="Earlier">
          <button type="button" class="fold" aria-expanded={B.earlierOpen} onclick={() => (B.earlierOpen = !B.earlierOpen)} data-testid="earlier-toggle">
            <Icon name={B.earlierOpen ? "chevron-down" : "chevron-right"} size={12} />{earlier} <span class="faint">({B.earlierOpen ? "hide" : "show"})</span>
          </button>
          {#if B.earlierOpen}
            <div class="earlier-body" data-testid="earlier-body">
              {#each earlierSections as s (s.key)}
                {@render sectionBlock(s, "be")}
              {/each}
            </div>
          {/if}
        </section>
      {/if}

      {#if working}
        <p class="working" role="status" data-testid="working-line">
          <span class="spin" aria-hidden="true"></span>{working}
        </p>
      {/if}
    {/if}
  </div>
</div>

<style>
  .briefing {
    position: absolute;
    inset: 0;
    overflow: auto;
  }
  .page {
    max-width: 1040px;
    margin: 0 auto;
    padding: 30px 36px 64px;
    display: grid;
    gap: 20px;
    align-content: start;
    min-width: 0;
  }
  .head {
    display: flex;
    align-items: flex-end;
    justify-content: space-between;
    gap: 20px;
    min-width: 0;
  }
  .h-text {
    min-width: 0;
  }
  h1 {
    margin: 0;
    font-size: var(--fs-24);
    font-weight: 600;
    letter-spacing: -0.02em;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .proj {
    font-weight: 400;
    color: var(--text-2);
  }
  .sub {
    margin: 5px 0 0;
    font-size: var(--fs-13);
    color: var(--text-1);
  }
  .head > .btn,
  .undo {
    flex: none;
  }
  .undo {
    display: inline-flex;
    align-items: center;
    gap: 10px;
    font-size: var(--fs-13);
    color: var(--text-1);
  }
  .pending {
    position: sticky;
    top: 8px;
    z-index: 5;
    justify-self: center;
    display: inline-flex;
    align-items: center;
    gap: 7px;
    height: 32px;
    padding: 0 16px;
    border-radius: 16px;
    border: 1px solid var(--accent);
    background: var(--bg-glass-strong);
    backdrop-filter: blur(12px);
    box-shadow: var(--shadow-2);
    color: var(--text-0);
    font-size: var(--fs-13);
    font-weight: 600;
  }
  .settled {
    margin: 0;
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 12px;
    border-radius: var(--r-panel);
    background: var(--ok-soft);
    color: var(--text-0);
    font-size: var(--fs-13);
    min-width: 0;
  }
  .settled .truncate {
    flex: 1 1 auto;
    min-width: 0;
  }
  .sk {
    display: grid;
    gap: 14px;
  }
  .sec {
    display: grid;
    gap: 8px;
    min-width: 0;
  }
  .sec-h {
    margin: 0;
    padding-left: 2px;
    font-size: var(--fs-11);
    font-weight: 650;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: var(--text-1);
  }
  .sec-note {
    font-weight: 500;
    letter-spacing: 0.02em;
    text-transform: none;
    color: var(--text-2);
  }
  .lines {
    list-style: none;
    margin: 0;
    padding: 0;
    border: 1px solid var(--line);
    border-radius: var(--r-panel);
    background: var(--bg-1);
    min-width: 0;
  }
  .lines :global(.bl:first-child) {
    border-top-left-radius: var(--r-panel);
    border-top-right-radius: var(--r-panel);
  }
  .lines :global(.bl:last-child) {
    border-bottom-left-radius: var(--r-panel);
    border-bottom-right-radius: var(--r-panel);
  }
  .more-link {
    justify-self: start;
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 2px 2px;
    font-size: var(--fs-13);
    color: var(--text-1);
  }
  .more-link:hover {
    color: var(--accent);
  }
  .possible {
    margin-top: -8px;
    color: var(--text-2);
    font-size: var(--fs-12);
  }
  .quiet {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 14px 16px;
    border-radius: var(--r-panel);
    border: 1px solid var(--line);
    background: var(--bg-1);
    min-width: 0;
  }
  .q-icon {
    flex: none;
    display: grid;
    place-items: center;
    width: 30px;
    height: 30px;
    border-radius: 50%;
    background: var(--ok-soft);
    color: var(--ok);
  }
  .q-text {
    flex: 1 1 auto;
    display: grid;
    gap: 2px;
    min-width: 0;
    font-size: var(--fs-13);
    color: var(--text-1);
  }
  .q-text b {
    font-size: var(--fs-15);
    color: var(--text-0);
    font-weight: 600;
  }
  .earlier {
    display: grid;
    gap: 12px;
  }
  .fold {
    justify-self: start;
    display: inline-flex;
    align-items: center;
    gap: 7px;
    height: 30px;
    font-size: var(--fs-13);
    color: var(--text-1);
  }
  .fold:hover {
    color: var(--text-0);
  }
  .earlier-body {
    display: grid;
    gap: 20px;
    padding-left: 14px;
    border-left: 2px solid var(--line);
    min-width: 0;
  }
  .working {
    margin: 0;
    display: flex;
    align-items: center;
    gap: 10px;
    font-size: var(--fs-13);
    color: var(--text-1);
  }
  .spin {
    flex: none;
    width: 12px;
    height: 12px;
    border-radius: 50%;
    border: 2px solid var(--line-strong);
    border-top-color: var(--accent);
    animation: spin 1.1s linear infinite;
  }
  @keyframes spin {
    to {
      transform: rotate(360deg);
    }
  }
  :global([data-reduced-motion="true"]) .spin {
    animation: none;
  }
</style>
