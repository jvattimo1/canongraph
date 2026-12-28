<script lang="ts">
  // Conflicts (cg83) — where your documents disagree, called out in plain words so a person can see
  // each one and go verify it at the page or cell. Nothing waits on anyone: checking is optional,
  // quiet, and undoable. Differences that have an explanation (a different period, basis, rounding,
  // a newer version) are not listed — one collapsed line says how many there are.
  import { untrack } from "svelte";
  import Icon from "../components/Icon.svelte";
  import Waiting from "../components/Waiting.svelte";
  import QuietNote from "../components/QuietNote.svelte";
  import Empty from "../components/Empty.svelte";
  import TrustBadge from "../components/TrustBadge.svelte";
  import { conflictsStore as C } from "../lib/stores/conflicts.svelte";
  import { checkChoices, checkedLine, classLabel, explainedLine, extraSources, keptOlder, markIssueValue, openAtLabel, sameInChip, shown, updateSentence, valueLetter, type Issue, type IssueSource } from "../lib/conflicts";
  import { library } from "../lib/stores/library.svelte";
  import { graph } from "../lib/stores/graph.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { docDisplayName } from "../lib/format";
  import { usageEvent } from "../lib/usageEvent";

  $effect(() => {
    untrack(() => {
      void C.load();
      if (C.tab === "updates") void C.loadUpdates();
      if (library.status === "idle") void library.load();
    });
  });

  const L = $derived(C.issuesShown);
  const checked = $derived(C.checkedIssues ? C.checkedIssues.issues.filter((i) => !C.doc || i.values.some((v) => v.sources.some((s) => s.doc_id === C.doc))) : []);
  const explained = $derived(explainedLine(C.issues?.explained));
  const docName = (id: string | null | undefined) => {
    const r = id ? library.docs.find((d) => d.doc_id === id) : null;
    return r ? docDisplayName(r) : id || "a document";
  };

  /** the Library at the span the engine cites (page / cell / slide) */
  function openSource(s: Pick<IssueSource, "doc_id" | "char_start" | "char_end">) {
    usageEvent("source_opened");
    if (!s.doc_id) return;
    ui.go("library", s.doc_id);
    void library.openDetail(s.doc_id, s.char_start ?? undefined, s.char_end ?? undefined);
  }
  function openEntity(id: string) {
    ui.go("graph");
    graph.select(id);
  }
  function aspectLabel(a: string) {
    return a.replace(/^rel:/, "").replace(/_/g, " ");
  }
  function authorityOf(s: IssueSource) {
    return s.authority ?? null;
  }

  let notes = $state<Record<string, string>>({});
  let moreDocs = $state<Record<string, boolean>>({});
  let firstIssue = $derived(L?.issues[0]?.id ?? null);

  function check(issue: Issue, answer: "a" | "b" | "both" | "neither") {
    const note = notes[issue.id];
    void C.check(issue, answer, note);
    const { [issue.id]: _n, ...rest } = notes;
    notes = rest;
  }
</script>

<div class="conflicts">
  <div class="page">
    <header class="head">
      <div>
        <h1>Conflicts</h1>
        <p class="sub" data-testid="conflicts-headline">{#if C.tab === "updates"}What newer documents changed.{:else if L}{L.headline}{:else if C.issuesLoad === "error"}&nbsp;{:else}Looking for disagreements…{/if}</p>
      </div>
      {#if C.doc || C.entity}
        <span class="narrow">
          {#if C.doc}From <b>{docName(C.doc)}</b>{/if}{#if C.entity}About <b>{C.entity}</b>{/if}
          <button type="button" class="btn btn--ghost btn--sm" onclick={() => C.setFilter({ doc: null, entity: null })}><Icon name="x" size={12} />Clear</button>
        </span>
      {/if}
    </header>

    <!-- 2.7: disagreements (the default) vs. updates — a newer source replaced an older value -->
    <div class="views" role="tablist" aria-label="View">
      <button type="button" role="tab" class="view" class:on={C.tab === "conflicts"} aria-selected={C.tab === "conflicts"} onclick={() => C.setTab("conflicts")}>Conflicts</button>
      <button type="button" role="tab" class="view" class:on={C.tab === "updates"} aria-selected={C.tab === "updates"} title="A newer document changed a value — the newer one is used, the older kept as history" onclick={() => C.setTab("updates")} data-testid="updates-tab">
        Updated{#if C.updatesCount}<span class="n mono num" data-testid="updates-count">{C.updatesCount}</span>{/if}
      </button>
    </div>

    {#if C.tab === "updates"}
      <p class="calm">When a newer document says something different, its value is used and the older one is kept as history. Nothing here is waiting on you — keep the older value only if the newer document is wrong.</p>
      {#if C.supported === false}
        <Empty icon="info" title="This engine does not track updates yet">Update CanonGraph to see what newer documents changed.</Empty>
      {:else if C.updatesLoad === "error" && !C.updates}
        <Empty icon="alert" title="Could not load updates">{C.error}<button type="button" class="btn btn--sm" onclick={() => C.loadUpdates()}>Try again</button></Empty>
      {:else if !C.updates && !C.kept.length}
        <div class="sk">{#each [0, 1] as i (i)}<span class="skeleton" style="height:44px"></span>{/each}</div>
      {:else if !C.updateRows.length}
        <Empty icon="history" title="Nothing updated">When a newer document changes a value an older one stated, it is listed here.</Empty>
      {:else}
        <ul class="updates" aria-label="Updated values">
          {#each C.updateRows as c (c.id)}
            {@const kept = keptOlder(c)}
            <li class="upd" class:kept data-testid="update-row">
              <Icon name="history" size={13} />
              <span class="u-line"><button type="button" class="ent" onclick={() => openEntity(c.entity_id)}>{c.entity ?? c.entity_id}</button> · <span class="u-asp">{aspectLabel(c.aspect)}</span>: {updateSentence(c)}</span>
              {#if kept}
                <span class="u-kept">Kept older</span>
                <button type="button" class="btn btn--ghost btn--sm" disabled={C.busy === c.id} onclick={() => C.undoKeep(c)}><Icon name="undo" size={12} />Undo</button>
              {:else}
                <button type="button" class="btn btn--ghost btn--sm" disabled={C.busy === c.id} title="The newer document is wrong — keep “{shown(c.sides[c.current === 0 ? 1 : 0])}”" onclick={() => C.keepOlder(c)}>Keep older</button>
              {/if}
            </li>
          {/each}
        </ul>
      {/if}
    {:else}

    <QuietNote text={C.note} />
    {#if C.supported === false}
      <Empty icon="info" title="This engine does not detect conflicts yet">Update CanonGraph to see where your documents disagree.</Empty>
    {:else if (C.waiting && !C.issues) || L?.building}
      <!-- cg163: a `building` answer is "not known yet", never "your documents agree" -->
      <Waiting retry={() => C.retryNow()} />
    {:else if C.issuesLoad === "error" && !C.issues}
      <Empty icon="alert" title="Could not load conflicts">{C.error}<button type="button" class="btn btn--sm" onclick={() => C.load()}>Try again</button></Empty>
    {:else if !L}
      <div class="sk">{#each [0, 1, 2] as i (i)}<span class="skeleton" style="height:190px"></span>{/each}</div>
    {:else if !L.issues.length}
      <Empty icon="check" title="Your documents agree">When two documents give different figures for the same thing, it is called out here with both quotes — and where to open each one.</Empty>
    {:else}
      {#each L.companies as co (co.entity_id)}
        <section class="company" aria-label={co.entity ?? co.entity_id} data-testid="company">
          <h2><button type="button" class="ent" onclick={() => openEntity(co.entity_id)}>{co.entity ?? co.entity_id}</button><span class="faint">{co.issues.length} {co.issues.length === 1 ? "disagreement" : "disagreements"}</span></h2>
          {#each co.issues as iss (iss.id)}
            {@const first = iss.id === firstIssue}
            {@const chip = sameInChip(iss)}
            <article class="issue" data-testid="issue" data-tour={first ? "conflict-item" : undefined} aria-label={iss.headline}>
              <div class="i-top">
                <span class="measure">{aspectLabel(iss.measure)}</span>
                {#if iss.difference}<span class="chip tiny diff" title="How far apart the two compared figures are">differs by {iss.difference.abs_display ?? ""}{iss.difference.pct_display ? ` (${iss.difference.pct_display})` : ""}</span>{/if}
                {#if chip}<span class="chip tiny dup" data-testid="same-in">{chip}</span>{/if}
              </div>
              <p class="headline" data-testid="issue-headline">{iss.headline}</p>
              <div class="vals" class:three={iss.values.length > 2}>
                {#each iss.values as v, vi (v.value)}
                  {@const extra = extraSources(v, 1)}
                  {@const open = !!moreDocs[iss.id + vi]}
                  <div class="val" data-testid="issue-value">
                    <div class="v-head"><span class="letter mono" aria-hidden="true">{valueLetter(vi)}</span><span class="v-val">{shown(v)}</span>{#if v.trust === "confirmed"}<TrustBadge trust="confirmed" compact />{/if}</div>
                    {#each open ? v.sources : v.sources.slice(0, 1) as s, si (si)}
                      {@const m = markIssueValue(s.quote, v)}
                      <div class="src" data-testid="issue-source">
                        {#if s.quote}<blockquote class="q selectable">{m.before}{#if m.hit}<mark class="amber">{m.hit}</mark>{/if}{m.after}</blockquote>{/if}
                        <div class="s-meta">
                          <span class="doc-name" title={s.name}><Icon name="file" size={12} /><span class="truncate">{s.name}</span></span>
                          {#if s.where}<span class="chip tiny where mono">{s.where}</span>{/if}
                          {#if s.document_date_display || s.document_date}<span class="faint">{s.document_date_display ?? s.document_date}</span>{/if}
                          {#if authorityOf(s)}<span class="chip tiny auth" title="This source's class in the project's source authority (Settings → Projects → Source authority)">{authorityOf(s)}</span>{/if}
                        </div>
                        <button type="button" class="btn btn--sm openat" disabled={!s.doc_id} onclick={() => openSource(s)} data-testid="open-at">{openAtLabel(s)} <Icon name="arrow-right" size={11} /></button>
                      </div>
                    {/each}
                    {#if extra.length && !open}
                      <button type="button" class="btn btn--ghost btn--sm more-docs" onclick={() => (moreDocs = { ...moreDocs, [iss.id + vi]: true })} data-testid="more-docs">+ {extra.length} more document{extra.length === 1 ? "" : "s"}</button>
                    {/if}
                  </div>
                {/each}
              </div>
              <div class="check" aria-label="Check this one (optional)">
                <input type="text" class="note" placeholder="Add a note (optional)" aria-label="Add a note" maxlength="400" bind:value={notes[iss.id]} />
                <span class="choices">
                  {#each checkChoices(iss) as ch, ci (ch.answer + "#" + ci)}
                    <button type="button" class="btn btn--ghost btn--sm" disabled={C.busy === iss.id} title={ch.title} data-tour={first && ci === 0 ? "conflict-check" : undefined} onclick={() => check(iss, ch.answer)}>{ch.label}</button>
                  {/each}
                </span>
              </div>
            </article>
          {/each}
        </section>
      {/each}
      {#if L.open > L.shown && !C.doc}<p class="faint">Showing the {L.shown} most important of {L.open}.</p>{/if}
    {/if}

    {#if checked.length}
      <section class="fold-sec">
        <button type="button" class="fold" aria-expanded={C.checkedOpen} onclick={() => (C.checkedOpen = !C.checkedOpen)} data-testid="checked-toggle"><Icon name={C.checkedOpen ? "chevron-down" : "chevron-right"} size={12} />Checked<span class="n mono num">{checked.length}</span></button>
        {#if C.checkedOpen}
          <ul class="checked" aria-label="Checked disagreements" data-testid="checked-list">
            {#each checked as iss (iss.id)}
              <li class="chk">
                <div class="chk-main">
                  <span><button type="button" class="ent" onclick={() => openEntity(iss.entity_id)}>{iss.entity}</button> · {aspectLabel(iss.measure)}</span>
                  <b>{checkedLine(iss.checked!, iss)}</b>
                  {#if iss.checked?.note}<span class="faint chk-note">“{iss.checked.note}”</span>{/if}
                </div>
                <button type="button" class="btn btn--ghost btn--sm" disabled={C.busy === iss.id} onclick={() => C.undoCheck(iss)}><Icon name="undo" size={12} />Undo</button>
              </li>
            {/each}
          </ul>
        {/if}
      </section>
    {/if}

    {#if explained}
      <section class="fold-sec">
        <button type="button" class="fold quiet" aria-expanded={C.explainedOpen} onclick={() => C.toggleExplained()} data-testid="explained-toggle"><Icon name={C.explainedOpen ? "chevron-down" : "chevron-right"} size={12} />{explained}</button>
        {#if C.explainedOpen}
          <p class="calm">These look different but have a reason — a different period or basis, rounding, a newer version of the same document. CanonGraph settled each one and says why.</p>
          {#if !C.listing}
            <div class="sk"><span class="skeleton" style="height:56px"></span></div>
          {:else if !C.listing.groups.length}
            <p class="faint">Nothing explained yet.</p>
          {:else}
            <ul class="auto" aria-label="Explained differences" data-testid="explained-list">
              {#each C.listing.groups as g (g.entity_id)}
                {#each g.conflicts as c (c.id)}
                  <li class="auto-row">
                    <div class="auto-main">
                      <span><button type="button" class="ent" onclick={() => openEntity(g.entity_id)}>{g.entity ?? g.entity_id}</button> · {aspectLabel(c.aspect)}: {c.sides.map((x) => shown(x)).join(" vs ")}</span>
                      {#if c.klass}<span class="chip tiny klass" title={c.klass_reason ?? ""}>{classLabel(c.klass)}</span>{/if}
                      <span class="faint why">{c.klass_reason ?? c.reason}</span>
                    </div>
                    <button type="button" class="btn btn--ghost btn--sm" disabled={C.busy === c.id} onclick={() => C.reopen(c)} title="Call this one out in the list above" data-testid="reopen">Call it out</button>
                  </li>
                {/each}
              {/each}
            </ul>
          {/if}
        {/if}
      </section>
    {/if}
    {/if}
  </div>
</div>

<style>
  .conflicts {
    position: absolute;
    inset: 0;
    overflow: auto;
  }
  .page {
    max-width: 1080px;
    margin: 0 auto;
    padding: 28px 36px 60px;
    display: grid;
    gap: 18px;
    align-content: start;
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
    font-size: var(--fs-14);
    color: var(--text-1);
  }
  .narrow {
    margin-left: auto;
    display: inline-flex;
    gap: 6px;
    align-items: center;
    font-size: var(--fs-12);
    color: var(--text-1);
  }
  .views {
    display: flex;
    gap: 18px;
    border-bottom: 1px solid var(--line);
    margin-top: -6px;
  }
  .view {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    height: 32px;
    padding: 0 2px;
    margin-bottom: -1px;
    border-bottom: 2px solid transparent;
    color: var(--text-1);
    font-size: var(--fs-13);
  }
  .view.on {
    color: var(--text-0);
    border-bottom-color: var(--text-0);
  }
  .n {
    min-width: 18px;
    height: 17px;
    padding: 0 5px;
    border-radius: var(--r-chip);
    background: var(--bg-3);
    color: var(--text-1);
    font-size: 10.5px;
    display: inline-grid;
    place-items: center;
  }
  .calm {
    margin: 0;
    font-size: var(--fs-12);
    color: var(--text-2);
  }
  .sk {
    display: grid;
    gap: 12px;
  }
  /* nothing runs off a card — long names ellipsize (full text on hover), quotes wrap */
  .val, .src, .s-meta, .issue { min-width: 0; }
  .q, .headline, .chk-note, .why { overflow-wrap: anywhere; word-break: break-word; }
  .company {
    display: grid;
    gap: 10px;
  }
  .company h2 {
    display: flex;
    align-items: baseline;
    gap: 10px;
    font-size: var(--fs-16);
    font-weight: 600;
  }
  .company h2 .faint {
    font-size: var(--fs-12);
    font-weight: 400;
  }
  .ent:hover {
    color: var(--accent);
  }
  .issue {
    display: grid;
    gap: 12px;
    padding: 16px 18px;
    border-radius: calc(12px * var(--radius-scale));
    border: 1px solid var(--line);
    border-left: 3px solid var(--warn);
    background: var(--bg-1);
  }
  .i-top {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
  }
  .measure {
    font-size: var(--fs-12);
    font-weight: 600;
    text-transform: capitalize;
    color: var(--text-1);
    letter-spacing: 0.01em;
  }
  .headline {
    margin: 0;
    font-size: var(--fs-15, 15px);
    font-weight: 600;
    line-height: 1.45;
    color: var(--text-0);
  }
  .vals {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px;
  }
  .vals.three {
    grid-template-columns: repeat(auto-fit, minmax(250px, 1fr));
  }
  .val {
    display: grid;
    gap: 8px;
    align-content: start;
    padding: 12px;
    border-radius: calc(10px * var(--radius-scale));
    background: var(--bg-2);
    border: 1px solid var(--line);
  }
  .v-head {
    display: flex;
    align-items: baseline;
    gap: 8px;
  }
  .letter {
    font-size: var(--fs-11, 11px);
    color: var(--text-2);
  }
  .v-val {
    font-size: var(--fs-16);
    font-weight: 600;
  }
  .src {
    display: grid;
    gap: 6px;
  }
  .src + .src {
    padding-top: 8px;
    border-top: 1px dashed var(--line);
  }
  .q {
    margin: 0;
    padding-left: 10px;
    border-left: 2px solid var(--warn);
    color: var(--text-1);
    font-size: var(--fs-13);
    line-height: 1.5;
  }
  mark.amber {
    background: var(--warn-soft);
    color: var(--warn);
    border-radius: calc(3px * var(--radius-scale));
    padding: 0 2px;
  }
  .s-meta {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    align-items: center;
    font-size: var(--fs-12);
    color: var(--text-1);
  }
  .doc-name {
    display: inline-flex;
    gap: 5px;
    align-items: center;
    max-width: 100%;
    min-width: 0;
    overflow: hidden;
  }
  .where {
    color: var(--text-0);
  }
  .openat {
    justify-self: start;
  }
  .more-docs {
    justify-self: start;
  }
  .dup, .diff {
    color: var(--text-1);
  }
  .check {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px 12px;
    padding-top: 10px;
    border-top: 1px solid var(--line);
  }
  .note {
    flex: 1 1 200px;
    min-width: 160px;
    max-width: 320px;
    height: 28px;
    padding: 0 10px;
    border-radius: calc(7px * var(--radius-scale));
    border: 1px solid var(--line);
    background: var(--bg-0);
    color: var(--text-0);
    font-size: var(--fs-12);
  }
  /* a bare field with no ringed wrapper: it draws its own (the global rule leaves bare fields to a wrapper) */
  input.note:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
  }
  .choices {
    display: inline-flex;
    flex-wrap: wrap;
    gap: 2px;
    margin-left: auto;
  }
  .fold-sec {
    display: grid;
    gap: 8px;
  }
  .fold {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    justify-self: start;
    height: 28px;
    color: var(--text-0);
    font-size: var(--fs-13);
    font-weight: 600;
  }
  .fold.quiet {
    color: var(--text-2);
    font-weight: 400;
    font-size: var(--fs-12);
  }
  .checked, .auto {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    border: 1px solid var(--line);
    border-radius: calc(10px * var(--radius-scale));
    background: var(--bg-1);
  }
  .chk, .auto-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 9px 14px;
    font-size: var(--fs-13);
    color: var(--text-1);
  }
  .chk + .chk, .auto-row + .auto-row {
    border-top: 1px solid var(--line);
  }
  .chk-main, .auto-main {
    display: grid;
    gap: 2px;
    min-width: 0;
  }
  .auto-main {
    justify-items: start;
  }
  .chk-main b {
    color: var(--text-0);
    font-weight: 600;
  }
  .why {
    font-size: var(--fs-12);
  }
  /* the Updated view (2.7) */
  .updates {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 2px;
    border: 1px solid var(--line);
    border-radius: calc(10px * var(--radius-scale));
    background: var(--bg-1);
  }
  .upd {
    display: flex;
    align-items: center;
    gap: 9px;
    min-height: 40px;
    padding: 6px 12px;
    font-size: var(--fs-13);
    color: var(--text-1);
  }
  .upd + .upd {
    border-top: 1px solid var(--line);
  }
  .upd :global(svg) {
    flex: none;
    color: var(--text-2);
  }
  .u-line {
    flex: 1;
    min-width: 0;
  }
  .u-line .ent {
    font-weight: 600;
    color: var(--text-0);
  }
  .u-asp {
    color: var(--text-0);
  }
  .upd.kept .u-line {
    color: var(--text-2);
  }
  .u-kept {
    font-size: var(--fs-12);
    color: var(--text-2);
  }
  @media (max-width: 760px) {
    .vals {
      grid-template-columns: 1fr;
    }
    .choices {
      margin-left: 0;
    }
  }
</style>
