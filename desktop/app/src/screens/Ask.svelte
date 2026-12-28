<script lang="ts">
  import { citeGroups, focusRowsOf } from "../lib/tablecite";
  import { untrack } from "svelte";
  import { conflictsStore } from "../lib/stores/conflicts.svelte";
  import { conflictsShown } from "../lib/features";
  import { tidySpans } from "../lib/quote";
  import { preparingText } from "../lib/graphPrep";
  import Icon from "../components/Icon.svelte";
  import GraphCanvas from "../components/GraphCanvas.svelte";
  import Dossier from "../components/Dossier.svelte";
  import Empty from "../components/Empty.svelte";
  import Waiting from "../components/Waiting.svelte";
  import Welcome from "../components/Welcome.svelte";
  import { usageEvent } from "../lib/usageEvent";
  import DailyBrief from "../components/DailyBrief.svelte";
  import Graph2Card from "../components/Graph2Card.svelte";
  import WhatChangedCard from "../components/WhatChangedCard.svelte";
  import SinceCard from "../components/SinceCard.svelte";
  import { whatChanged } from "../lib/stores/whatChanged.svelte";
  import { autopilotStore as WC_AP } from "../lib/stores/autopilot.svelte";
  import { isNew as wcIsNew } from "../lib/whatChanged";
  import { trustExplain } from "../lib/autopilot";
  import { tablesStore, cellText } from "../lib/stores/tables.svelte";
  import { parseTableChunk } from "../lib/tablechunk";
  import { ask } from "../lib/stores/ask.svelte";
  import { graph } from "../lib/stores/graph.svelte";
  import { library } from "../lib/stores/library.svelte";
  import { importer } from "../lib/stores/importer.svelte";
  import { memory } from "../lib/stores/memory.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { modelsStore as M } from "../lib/stores/models.svelte";
  import { cardsCiting, citationBits, citationSource, citationTarget, highlightSegments, segmentsFromSpans, suggestQuestions } from "../lib/citations";
  import { typeColorRef, typeLabel } from "../lib/palette";
  import { documentKind, plural } from "../lib/format";
  import type { Passage } from "../lib/types";
  import { olderCitations, olderNote } from "../lib/docdates";
  import { CONNECT_CARD, readDismissed, showConnectCard, writeDismissed } from "../lib/firstRun";

  let input: HTMLTextAreaElement | undefined = $state();
  // u1: "Useful" / "Wrong" on a result. Only the verdict is counted in the local usage log (never the question
  // or the answer). The verdict lives in the Ask store: one per result, kept when this screen is left and re-opened.
  const markedNow = $derived(ask.marked);
  function mark(v: "useful" | "wrong") {
    if (ask.marked) return;
    ask.marked = v;
    usageEvent(v === "useful" ? "mark_useful" : "mark_wrong");
  }

  // cg115: after the first cited answer, once: "use this from your AI tools?" (a pointer to Settings → AI)
  let connectDismissed = $state(readDismissed());
  let clientsAsked = false;
  $effect(() => {
    if (ask.status === "loaded" && !clientsAsked) {
      clientsAsked = true;
      if (!memory.clients.length) untrack(() => void memory.loadClients());
    }
  });
  const connectCard = $derived(
    showConnectCard({
      answered: ask.status === "loaded" && ask.passages.length > 0,
      clientsKnown: memory.clients.length > 0,
      anyWired: memory.clients.some((c) => c.wired),
      dismissed: connectDismissed,
    }),
  );

  // First run: nothing in any memory yet, and the user hasn't chosen to skip the welcome.
  let welcomeSkipped = $state(readSkip());
  function readSkip() {
    try {
      return localStorage.getItem("cg.welcomeSkipped") === "1";
    } catch {
      return false;
    }
  }
  function skipWelcome() {
    welcomeSkipped = true;
    try {
      localStorage.setItem("cg.welcomeSkipped", "1");
    } catch {
      /* preference only */
    }
  }
  const firstRun = $derived(
    !welcomeSkipped &&
      memory.engineReachable === true &&
      !memory.memoryInUse &&
      memory.memories.length > 0 &&
      memory.memories.every((m) => !m.documents) &&
      library.status === "loaded" &&
      library.docs.length === 0 &&
      !importer.current.length,
  );
  let selected = $state<string | null>(null);
  let started = $state(0);
  let took = $state<number | null>(null);

  // cg49 — the latest import's "What changed" on Home
  $effect(() => {
    whatChanged.start();
  });
  $effect(() => {
    void ui.focusAsk;
    queueMicrotask(() => input?.focus());
  });

  const suggestions = $derived(suggestQuestions(graph.nodes, (id) => graph.degree.get(id) ?? 0));
  // 2.6: the cited sources that are badged "older — may be out of date"
  const olderCited = $derived(
    ask.answer ? olderCitations(ask.passages, ask.answer.sentences.flatMap((s) => s.citations), ask.answer.older_citations) : [],
  );
  const disputedTotal = $derived(ask.passages.filter((p) => p.disputed?.length).length);
  const showDisputed = $derived(conflictsShown());
  const maxScore = $derived(Math.max(1e-9, ...ask.passages.map((p) => p.score)));
  const minScore = $derived(Math.min(...ask.passages.map((p) => p.score), 0));
  const pulse = $derived(ask.hoveredCard != null ? (ask.perCard[ask.hoveredCard] ?? []) : null);
  const litTypes = $derived.by(() => {
    const c = new Map<string, number>();
    for (const id of ask.cited) {
      const n = graph.node(id);
      if (n) c.set(n.type, (c.get(n.type) ?? 0) + 1);
    }
    return [...c].sort((a, b) => b[1] - a[1]);
  });

  $effect(() => {
    // cited entities outside the capped snapshot are fetched with their neighbourhood
    const ids = ask.cited;
    if (ids.length && graph.data) void graph.ensureEntities(ids);
  });

  async function submit(q?: string) {
    if (q !== undefined) ask.query = q;
    if (!ask.query.trim()) return;
    selected = null;
    started = performance.now();
    took = null;
    await ask.ask();
    took = Math.round(performance.now() - started);
  }

  function onKey(e: KeyboardEvent) {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey || !e.shiftKey)) {
      e.preventDefault();
      void submit();
    }
    if (e.key === "Escape") input?.blur();
  }

  function open(p: Passage) {
    const t = citationTarget(p);
    if (!t) return;
    ui.go("library", t.docId);
    void library.openDetail(t.docId, t.charStart, t.charEnd);
  }

  function scorePct(p: Passage): number {
    const span = maxScore - minScore || 1;
    return Math.max(0.06, (p.score - minScore) / span);
  }

  function selectNode(id: string | null) {
    selected = id;
    if (id) void graph.loadDossier(id);
  }

  // auto-grow the question box
  function grow() {
    if (!input) return;
    input.style.height = "auto";
    input.style.height = Math.min(160, input.scrollHeight) + "px";
  }

  /** entity id → the distinct documents among these passages that name it (the "source count") */
  const docsCiting = $derived.by(() => {
    const m = new Map<string, Set<string>>();
    for (const p of ask.passages) {
      const doc = p.doc_id ?? p.source ?? "";
      for (const x of p.mentions ?? []) {
        if (!m.has(x.id)) m.set(x.id, new Set());
        m.get(x.id)!.add(doc);
      }
    }
    return m;
  });

  const NUM_CELL = /^-?[0-9.,]+%?$/;
  const BIG_INT = /^-?[0-9]{4,}$/;
  function isNumCell(v: string): boolean {
    return NUM_CELL.test(v);
  }
  function fmtCell(v: string): string {
    return BIG_INT.test(v) ? Number(v).toLocaleString("en-US") : v;
  }
</script>

{#if firstRun}
  <Welcome ondismiss={skipWelcome} />
{:else}
<div class="ask">
  <section class="answers">
    <div class="qwrap">
      <div class="q" class:busy={ask.status === "loading"}>
        <Icon name="ask" size={18} />
        <textarea
          data-tour="ask-input"
          bind:this={input}
          bind:value={ask.query}
          oninput={grow}
          onkeydown={onKey}
          rows="1"
          placeholder="Ask anything about {memory.active ?? 'this project'}…"
          aria-label="Ask a question"
          spellcheck="false"
        ></textarea>
        <button type="button" class="send" onclick={() => submit()} disabled={!ask.query.trim() || ask.status === "loading"} aria-label="Ask">
          {#if ask.status === "loading"}<span class="spinner"></span>{:else}<Icon name="arrow-right" size={16} stroke={2} />{/if}
        </button>
      </div>
      <div class="qmeta">
        {#if ask.status === "loaded"}
          <span class="mono">{plural(ask.passages.length, "passage")}</span>
          {#if ask.reranked === true}<span class="dotsep"></span><span class="mono">ranked</span>{:else if ask.reranked === false}<span class="dotsep"></span><span class="mono warn" title="The ranking model is not loaded, so results are in search order.">not ranked</span>{/if}
          {#if took != null}<span class="dotsep"></span><span class="mono">{took} ms</span>{/if}
          {#if ask.cited.length}<span class="dotsep"></span><span class="mono">{plural(ask.cited.length, "item")} lit</span>{/if}
          {#if ask.lastQuery && ask.status === "loaded"}<button type="button" class="packbtn" onclick={() => { ui.contextPackSeed = ask.lastQuery ?? ""; ui.contextPackOpen = true; }} title="A cited Markdown brief of this answer to paste anywhere"><Icon name="package" size={12} /> Context pack</button>{/if}
          {#if ask.lastQuery}
            <span class="markrow" data-testid="marks" role="group" aria-label="Was this result useful?">
              <button type="button" class="markbtn" class:on={markedNow === "useful"} aria-pressed={markedNow === "useful"} aria-disabled={markedNow ? "true" : undefined} onclick={() => mark("useful")} data-testid="mark-useful" title="Count this result as useful. Only your choice is counted, never what you asked.">Useful</button><button type="button" class="markbtn" class:on={markedNow === "wrong"} aria-pressed={markedNow === "wrong"} aria-disabled={markedNow ? "true" : undefined} onclick={() => mark("wrong")} data-testid="mark-wrong" title="Count this result as wrong. Only your choice is counted, never what you asked.">Wrong</button>
              <span class="markdone faint" role="status" aria-live="polite">{markedNow ? `Marked ${markedNow}` : ""}</span>
            </span>
          {/if}
        {:else}
          <span><span class="kbd">/</span> to focus</span>
          <span><span class="kbd">↵</span> to ask</span>
          <span><span class="kbd">⇧↵</span> new line</span>
        {/if}
      </div>
    </div>

    <div class="results">
      {#if ask.status === "idle"}
        <div class="hero">
          <Graph2Card />
          <SinceCard />
          {#if whatChanged.latest}
            <WhatChangedCard cs={whatChanged.latest} compact checked={whatChanged.checked}
              fresh={wcIsNew(whatChanged.latest, WC_AP.seen[memory.active ?? ""])} />
          {/if}
          <DailyBrief />
          <div class="hero-mark"><Icon name="ask" size={22} /></div>
          <h1>Ask your project</h1>
          <p class="muted">
            Answers are passages from your own documents, each with the exact quote it came from. The items they mention
            light up in the graph beside you.
          </p>
          {#if suggestions.length}
            <div class="label sugg-label">Try</div>
            <div class="suggestions">
              {#each suggestions as s, i (s + "#" + i)}
                <button type="button" class="suggestion" style:animation-delay="{80 + i * 60}ms" onclick={() => submit(s)}>
                  <span>{s}</span>
                  <Icon name="arrow-right" size={14} />
                </button>
              {/each}
            </div>
          {:else if graph.status === "loaded"}
            <button type="button" class="drop-cta" onclick={() => ui.go("library")}>
              <span class="dc-icon"><Icon name="upload" size={18} /></span>
              <span class="dc-text">
                <b>Start by dropping in a few documents</b>
                <span>PDFs, Word files, decks, notes or a whole folder — anywhere in this window. Example questions built from your own items appear here once they are read.</span>
              </span>
              <Icon name="arrow-right" size={14} />
            </button>
          {/if}
          {#if ask.history.length}
            <div class="label sugg-label">Recent</div>
            <div class="recent">
              {#each ask.history as h, ki (h + "#" + ki)}<button type="button" class="chip" onclick={() => submit(h)}>{h}</button>{/each}
            </div>
          {/if}
        </div>
      {:else if ask.status === "loading" && !ask.passages.length}
        {#each [0, 1, 2] as i (i)}
          <div class="card sk-card" style:animation-delay="{i * 80}ms">
            <span class="skeleton" style="width:22px;height:22px;border-radius:6px"></span>
            <div class="sk-body">
              <span class="skeleton" style="height:12px;width:96%"></span>
              <span class="skeleton" style="height:12px;width:88%"></span>
              <span class="skeleton" style="height:12px;width:64%"></span>
              <span class="skeleton" style="height:10px;width:40%;margin-top:10px"></span>
            </div>
          </div>
        {/each}
      {:else if ask.status === "error"}
        <div class="banner danger">
          <Icon name="alert" size={16} />
          <div><b>Search failed</b><div class="muted">{ask.error}</div></div>
        </div>
      {:else if ask.status === "loaded" && !ask.passages.length && !ask.tableResult}
        <Empty icon="search" title="No passages matched “{ask.lastQuery}”">
          Nothing in this project's documents mentions that. Try the name of a person, company or product that appears in them.
        </Empty>
      {:else}
        {#if ask.tableResult}
          {@const tr = ask.tableResult}
          {@const tinfo = tr.table ? tablesStore.byName(tr.table) : null}
          <section class="tres" aria-label="Answer from a table">
            <div class="synth-h">
              <span class="synth-icon"><Icon name="table" size={13} /></span>
              <span class="label">From a table</span>
              <span class="mono faint synth-m">computed by SQLite{tr.basis === "model_sql" ? " · SQL written by the local model" : ""}</span>
            </div>
            {#if tr.answer}<p class="tres-a selectable">{tr.answer}</p>{/if}
            <div class="tres-grid-wrap">
              <table class="tres-grid">
                <thead><tr>{#each tr.columns as c, ki (c + "#" + ki)}<th>{c.replace(/_/g, " ")}</th>{/each}<th class="srcs">Source cells</th></tr></thead>
                <tbody>
                  {#each tr.rows.slice(0, 12) as row, ri (ri)}
                    {@const byRow = citeGroups(row.citations)}
                    <tr>
                      {#each row.values as v, vi (vi)}<td class:num={typeof v === "number"}>{cellText(v)}</td>{/each}
                      <td class="srcs">
                        {#each byRow.slice(0, 5) as g, ki (g.key + "#" + ki)}
                          <button type="button" class="cellcite mono" title={g.cites.map((c) => `${c.column}: ${c.raw}`).join(" · ")} onclick={() => tr.table && void tablesStore.show(tr.table, focusRowsOf(row.citations))}>{g.label}</button>
                        {/each}
                        {#if byRow.length > 5}<span class="more mono">+{byRow.length - 5}</span>{/if}
                      </td>
                    </tr>
                  {/each}
                </tbody>
              </table>
            </div>
            <div class="tres-foot">
              {#if tr.table}<button type="button" class="btn btn--sm" onclick={() => tr.table && void tablesStore.show(tr.table, tr.rows.flatMap((r) => focusRowsOf(r.citations)))}><Icon name="table" size={12} /> Open {tr.title ?? tinfo?.title ?? "the table"}</button>{/if}
              <details class="sqlx"><summary class="mono">SQL</summary><code class="mono selectable">{tr.sql}</code></details>
            </div>
          </section>
        {/if}
        {#if ask.writing}
          <section class="synth writing" aria-label="Writing an answer" aria-busy="true">
            <div class="synth-h">
              <span class="synth-icon"><span class="spinner"></span></span>
              <span class="label">Answer</span>
              <span class="mono faint synth-m">{M.llm?.model_id ?? "local model"} · writing</span>
            </div>
            <p class="writing-note muted">The local model is writing an answer from the passages below — every sentence will cite one.</p>
            <div class="sk-lines">
              <span class="skeleton" style="height:12px;width:94%"></span>
              <span class="skeleton" style="height:12px;width:81%"></span>
              <span class="skeleton" style="height:12px;width:58%"></span>
            </div>
          </section>
        {:else if ask.answer}
          <!-- The written answer (Phase 5b). Every [n] maps to a numbered card below; hovering one
               lights that card and its items in the graph. A sentence the model could not tie to
               a passage is shown, but flagged — never silently passed off as sourced. -->
          <section class="synth" aria-label="Written answer">
            <div class="synth-h">
              <span class="synth-icon"><Icon name="ask" size={13} /></span>
              <span class="label">Answer</span>
              <span class="mono faint synth-m">{ask.answer.model_id ?? "local model"}{#if ask.timings?.model_ms ?? ask.timings?.generate_ms} · {(((ask.timings?.model_ms ?? ask.timings?.generate_ms) ?? 0) / 1000).toFixed(1)} s{/if}</span>
            </div>
            {#if ask.answer.insufficient || !ask.answer.sentences.length}
              <p class="insufficient">The documents don't say enough to write an answer to this. The closest passages are below.</p>
            {:else}
              <p class="synth-text selectable">
                {#each ask.answer.sentences as s, si (si)}
                  <span class="sent" class:ungrounded={!s.grounded} title={s.grounded ? "" : "Not supported by any cited passage — treat as the model's inference"}>{#if !s.grounded}<span class="ug"><Icon name="alert" size={11} /></span>{/if}{s.text}{#each s.citations.filter((n) => n >= 1 && n <= ask.passages.length) as n, ki (n + "#" + ki)}<button type="button" class="cite-inline mono" class:on={ask.hoveredCard === n - 1} onmouseenter={() => (ask.hoveredCard = n - 1)} onmouseleave={() => (ask.hoveredCard = null)} onfocus={() => (ask.hoveredCard = n - 1)} onblur={() => (ask.hoveredCard = null)} aria-label="Source {n}">{n}</button>{/each}</span>{" "}
                {/each}
              </p>
              {#if ask.answer.sentences.some((s) => !s.grounded)}
                <p class="ug-note"><Icon name="alert" size={11} /> Underlined sentences are not backed by a cited passage.</p>
              {/if}
              {#if olderCited.length}
                <p class="older-note" role="note"><Icon name="history" size={11} /> {olderNote(ask.passages, olderCited)}</p>
              {/if}
            {/if}
          </section>
        {:else if ask.answerSupported && ask.answerReason}
          <button type="button" class="llm-hint" onclick={() => ui.go("settings", "models")}>
            <Icon name="cpu" size={13} />
            <span>Turn on the local model for written answers</span>
            <span class="faint">{ask.answerReason}</span>
            <Icon name="arrow-right" size={12} />
          </button>
        {/if}
        {#if connectCard}
          <aside class="connect-card" aria-label={CONNECT_CARD.title} data-testid="connect-card">
            <div class="cc-t"><b>{CONNECT_CARD.title}</b><span>{CONNECT_CARD.body}</span></div>
            <button type="button" class="btn btn--sm btn--primary" onclick={() => ui.go("settings", "connections")}>{CONNECT_CARD.connect}</button>
            <button type="button" class="btn btn--sm btn--ghost" onclick={() => { connectDismissed = true; writeDismissed(); }}>{CONNECT_CARD.later}</button>
          </aside>
        {/if}
        {#if showDisputed && disputedTotal}
          <div class="disagree-banner" role="note"><Icon name="split" size={13} /> <span><b>Sources disagree</b> — {disputedTotal === 1 ? "one of these passages states" : `${disputedTotal} of these passages state`} a fact another document contradicts. Both sides are shown below.</span></div>
        {/if}
        <ol class="cards" class:stale={ask.status === "loading"} data-tour="ask-cards">
          {#each ask.passages as p, i (p.chunk_id ?? i)}
            {@const bits = citationBits(p)}
            <li
              class="card"
              data-tour={i === 0 ? "citation" : undefined}
              class:hover={ask.hoveredCard === i}
              style:animation-delay="{Math.min(i, 8) * 45}ms"
              onmouseenter={() => (ask.hoveredCard = i)}
              onmouseleave={() => (ask.hoveredCard = null)}
            >
              <span class="n mono">{i + 1}</span>
              <div class="card-body">
                {#if parseTableChunk(p.text)}
                  {@const tc = parseTableChunk(p.text)!}
                  {@const tlink = tablesStore.forDoc(p.doc_id)[0] ?? null}
                  {@const qterms = (ask.lastQuery ?? "").toLowerCase().split(/[^a-z0-9]+/).filter((w) => w.length > 2)}
                  <div class="tchunk">
                    <table>
                      <thead><tr>{#each tc.columns as c, ki (c + "#" + ki)}<th>{c.replace(/_/g, " ")}</th>{/each}</tr></thead>
                      <tbody>
                        {#each tc.rows.slice(0, 6) as r, ri (ri)}
                          <tr>{#each r as v, vi (vi)}<td class:num={isNumCell(v)} class:hit={qterms.some((w) => v.toLowerCase().includes(w))}>{fmtCell(v)}</td>{/each}</tr>
                        {/each}
                      </tbody>
                    </table>
                    <div class="tc-foot">
                      <span class="faint">{tc.rows.length > 6 ? `${tc.rows.length - 6} more rows in this passage · ` : ""}rows from a table</span>
                      {#if tlink}<button type="button" class="linkbtn2" onclick={() => void tablesStore.show(tlink.sql_name)}><Icon name="table" size={11} /> Open {tlink.title}</button>{/if}
                    </div>
                  </div>
                {:else}
                  {@const tp = tidySpans(p.text, p.matched_terms)}
                  <p class="text selectable">
                    {#each p.matched_terms?.length ? segmentsFromSpans(tp.text, tp.spans) : highlightSegments(tp.text, ask.lastQuery ?? "") as seg}{#if seg.hit}<mark>{seg.text}</mark>{:else}{seg.text}{/if}{/each}
                  </p>
                {/if}
                {#if showDisputed && p.disputed?.length}
                  {@const dd = p.disputed[0]}
                  <div class="disputed" role="note">
                    <div class="dz-h"><Icon name="split" size={12} /> <b>Sources disagree</b>{#if dd.entity} about {dd.entity}{dd.aspect ? `'s ${dd.aspect.replace(/_/g, " ")}` : ""}{/if}{#if p.disputed.length > 1}<span class="faint"> · and {p.disputed.length - 1} more</span>{/if}</div>
                    <div class="dz-b">
                      This passage says <mark class="amber">{dd.this_side}</mark>; {dd.other_side.document ?? "another document"} says <mark class="amber">{dd.other_side.value}</mark>{#if dd.other_side.quote}: <q class="selectable">{dd.other_side.quote}</q>{/if}
                    </div>
                    <button type="button" class="linkbtn2" onclick={() => { conflictsStore.setFilter({ entity: dd.entity ?? null, doc: null, verdict: "conflict", status: "open" }); usageEvent("conflict_opened"); ui.go("conflicts"); }}>Resolve it <Icon name="arrow-right" size={11} /></button>
                  </div>
                {/if}
                <div class="meta">
                  <button type="button" class="src" onclick={() => open(p)} title={p.cited ? "Open the document at this passage" : "Open the document"}>
                    <Icon name="file" size={12} />
                    <span class="src-name truncate">{citationSource(p)}</span>
                    <span class="kind">{documentKind(p.source ?? p.doc_id)}</span>
                  </button>
                  {#if p.as_of}<span class="asof mono" title="The source document is as of {p.as_of.display}">{p.as_of.display}</span>{/if}
                  {#if p.older}<span class="chip chip--warn tiny older" title={p.older}>older</span>{/if}
                  {#each bits as b}<span class="bit truncate">{b}</span>{/each}
                  <span class="score" title="Relevance {p.score.toFixed(3)}">
                    <span class="score-bar"><span style:width="{scorePct(p) * 100}%"></span></span>
                  </span>
                </div>
                {#if p.mentions?.length}
                  <div class="mentions">
                    {#each p.mentions.slice(0, 8) as m, mi (m.id)}
                      {@const srcN = docsCiting.get(m.id)?.size ?? 0}
                      <button type="button" data-tour={i === 0 && mi === 0 ? "entity-chip" : undefined} class="mention" class:inferred={m.inferred} data-trust={m.trust ?? ""} title={m.inferred ? "Matched by name — the engine did not link this passage to entities" : [trustExplain(m.trust), srcN > 1 ? `named in ${srcN} of these documents` : ""].filter(Boolean).join(" · ")} onclick={() => selectNode(m.id)} style:--c={typeColorRef(m.type ?? "entity")}>
                        <span class="md"></span>{m.name}{#if m.trust === "confirmed"}<span class="mc"><Icon name="check" size={9} stroke={2.4} /></span>{/if}{#if srcN > 1}<span class="msrc mono">{srcN}</span>{/if}
                      </button>
                    {/each}
                    {#if p.mentions.length > 8}<span class="more mono">+{p.mentions.length - 8}</span>{/if}
                  </div>
                {/if}
              </div>
            </li>
          {/each}
        </ol>
      {/if}
    </div>
  </section>

  <section class="pane" aria-label="Graph of the answer">
    {#if graph.status === "loaded" && graph.nodes.length}
      <GraphCanvas
        variant="pane"
        spotlight={ask.cited.length ? ask.cited : null}
        pulse={pulse}
        flourish={ask.landed}
        onselect={selectNode}
      />
      <div class="pane-head">
        {#if ask.cited.length}
          <div class="label">Lit by this answer{#if ask.passages.some((p) => p.mentions?.some((m) => m.inferred))}{" · matched by name"}{/if}</div>
          <div class="lit">
            {#each litTypes as [t, n], ki (t + "#" + ki)}
              <span class="lit-chip" style:--c={typeColorRef(t)}><span class="md"></span>{typeLabel(t)} <span class="mono">{n}</span></span>
            {/each}
          </div>
        {:else}
          <div class="label">{memory.active}</div>
          <div class="pane-sub">{plural(graph.entityCount, "item")} · hover a dot to see what it links to</div>
        {/if}
      </div>
      {#if selected}
        <Dossier id={selected} onclose={() => (selected = null)} onmoved={(to) => (selected = to)} citedBy={cardsCiting(ask.passages, selected).map((i) => i + 1)} />
      {/if}
    {:else if graph.waiting}
      <Waiting retry={() => graph.retryNow()} />
    {:else if graph.status === "error"}
      <Empty icon="graph" title="The graph could not be loaded" compact>{graph.error}</Empty>
    {:else if graph.status === "loaded"}
      <div class="pane-empty"><Empty icon="graph" title="No graph yet" compact>Import a document and its items will appear here as they are found.</Empty></div>
    {:else if graph.status === "preparing"}
      <div class="pane-loading" role="status"><span class="spinner"></span><span class="mono faint">{preparingText(graph.building)}</span></div>
    {:else}
      <div class="pane-loading"><span class="spinner"></span></div>
    {/if}
  </section>
</div>
{/if}

<style>
  .ask {
    position: absolute;
    inset: 0;
    display: grid;
    grid-template-columns: minmax(420px, 46%) minmax(0, 1fr);
  }
  .answers {
    min-width: 0;
    display: flex;
    flex-direction: column;
    min-height: 0;
    border-right: 1px solid var(--line);
    background: var(--bg-0);
  }
  .qwrap {
    padding: 22px 28px 14px;
    border-bottom: 1px solid var(--line);
    background: linear-gradient(180deg, var(--bg-1), var(--bg-0));
  }
  .q {
    display: flex;
    align-items: flex-start;
    gap: 12px;
    padding: 13px 10px 13px 16px;
    border-radius: calc(12px * var(--radius-scale));
    background: var(--bg-1);
    border: 1px solid var(--line-strong);
    color: var(--text-2);
    box-shadow: var(--shadow-2);
    transition:
      border-color var(--dur-2) var(--ease),
      box-shadow var(--dur-2) var(--ease);
  }
  .q:focus-within {
    border-color: var(--accent-ring);
    box-shadow: var(--glow-focus), var(--shadow-2);
    color: var(--accent);
  }
  .q.busy {
    border-color: var(--accent-ring);
  }
  .q :global(.icon) {
    margin-top: 3px;
  }
  textarea {
    flex: 1;
    resize: none;
    border: 0;
    background: none;
    font-size: var(--fs-18);
    line-height: 1.45;
    letter-spacing: -0.01em;
    color: var(--text-0);
    min-height: 26px;
    max-height: 160px;
    padding: 0;
    font-family: var(--font-sans);
  }
  textarea:focus-visible {
    box-shadow: none;
  }
  textarea::placeholder {
    color: var(--text-2);
  }
  .send {
    width: 32px;
    height: 32px;
    border-radius: calc(9px * var(--radius-scale));
    display: grid;
    place-items: center;
    color: var(--text-on-accent);
    background: var(--accent);
    box-shadow: 0 0 18px var(--accent-glow);
    transition:
      opacity var(--dur-1) var(--ease),
      transform var(--dur-1) var(--ease);
    flex: none;
  }
  .send:disabled {
    opacity: 0.25;
    box-shadow: none;
  }
  .send:not(:disabled):hover {
    transform: translateX(1px);
  }
  .qmeta {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-top: 10px;
    padding-left: 2px;
    font-size: var(--fs-11);
    color: var(--text-2);
    min-height: 18px;
  }
  .qmeta span {
    display: inline-flex;
    align-items: center;
    gap: 5px;
  }
  .qmeta .warn {
    color: var(--warn);
  }
  .dotsep {
    width: 3px;
    height: 3px;
    border-radius: 50%;
    background: var(--text-3);
  }
  .results {
    flex: 1;
    overflow: auto;
    padding: 18px 28px 40px;
  }
  .hero {
    max-width: 520px;
    padding-top: 7vh;
    animation: fade-up var(--dur-3) var(--ease);
  }
  .hero-mark {
    width: 44px;
    height: 44px;
    border-radius: calc(12px * var(--radius-scale));
    display: grid;
    place-items: center;
    color: var(--accent);
    background: var(--accent-soft);
    box-shadow: var(--glow-focus);
    margin-bottom: 20px;
  }
  .hero h1 {
    font-size: var(--fs-32);
    font-weight: 600;
    letter-spacing: -0.025em;
    line-height: 1.1;
  }
  .hero p {
    margin-top: 12px;
    font-size: var(--fs-15);
    line-height: 1.6;
  }
  .sugg-label {
    margin-top: 32px;
    margin-bottom: 10px;
  }
  .suggestions {
    display: grid;
    gap: 8px;
  }
  .suggestion {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 12px 14px;
    border-radius: calc(10px * var(--radius-scale));
    background: var(--bg-1);
    border: 1px solid var(--line);
    color: var(--text-1);
    text-align: left;
    font-size: var(--fs-13);
    animation: fade-up var(--dur-3) var(--ease) backwards;
    transition:
      border-color var(--dur-1) var(--ease),
      color var(--dur-1) var(--ease),
      background var(--dur-1) var(--ease);
  }
  .suggestion :global(.icon) {
    color: var(--text-3);
    transition: transform var(--dur-2) var(--ease);
  }
  .suggestion:hover {
    border-color: var(--line-strong);
    background: var(--bg-2);
    color: var(--text-0);
  }
  .suggestion:hover :global(.icon) {
    color: var(--accent);
    transform: translateX(2px);
  }
  .recent {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }
  .recent .chip {
    cursor: pointer;
  }
  .drop-cta {
    display: flex;
    align-items: center;
    gap: 14px;
    width: 100%;
    margin-top: 32px;
    padding: 16px;
    border-radius: calc(12px * var(--radius-scale));
    border: 1px dashed var(--accent-ring);
    background: linear-gradient(90deg, var(--accent-softer), transparent 70%);
    text-align: left;
    color: var(--text-2);
    transition: background var(--dur-2) var(--ease);
  }
  .drop-cta:hover {
    background: var(--accent-soft);
  }
  .dc-icon {
    width: 38px;
    height: 38px;
    flex: none;
    border-radius: calc(10px * var(--radius-scale));
    display: grid;
    place-items: center;
    color: var(--accent);
    background: var(--accent-soft);
  }
  .dc-text {
    display: flex;
    flex-direction: column;
    gap: 2px;
    font-size: var(--fs-12);
    line-height: 1.5;
  }
  .dc-text b {
    font-size: var(--fs-13);
    color: var(--text-0);
    font-weight: 550;
  }
  .pane-empty {
    position: absolute;
    inset: 0;
    display: grid;
    place-items: center;
    background:
      radial-gradient(ellipse at 50% 45%, transparent 30%, var(--graph-vignette) 100%),
      linear-gradient(var(--graph-grid) 1px, transparent 1px) 0 0 / 28px 28px,
      linear-gradient(90deg, var(--graph-grid) 1px, transparent 1px) 0 0 / 28px 28px,
      var(--graph-bg);
  }
  .banner {
    display: flex;
    gap: 12px;
    padding: 14px;
    border-radius: calc(10px * var(--radius-scale));
  }
  .banner.danger {
    color: var(--danger);
    background: var(--danger-soft);
  }
  .banner b {
    color: var(--text-0);
  }
  .synth {
    padding: 16px 18px 14px;
    margin-bottom: 16px;
    border-radius: calc(12px * var(--radius-scale));
    background: linear-gradient(180deg, var(--bg-2), var(--bg-1));
    border: 1px solid var(--line-strong);
    box-shadow: var(--shadow-2);
    animation: fade-up var(--dur-3) var(--ease);
  }
  .writing-note {
    margin-top: 10px;
    font-size: var(--fs-13);
  }
  .sk-lines {
    display: grid;
    gap: 8px;
    margin-top: 12px;
  }
  .tchunk {
    border: 1px solid var(--line);
    border-radius: calc(8px * var(--radius-scale));
    overflow: hidden;
  }
  .tchunk table {
    width: 100%;
    border-collapse: collapse;
    font-size: var(--fs-12);
  }
  .tchunk th {
    text-align: left;
    font-weight: 500;
    font-family: var(--font-mono);
    font-size: 10.5px;
    color: var(--text-2);
    background: var(--bg-2);
    padding: 5px 9px;
    white-space: nowrap;
  }
  .tchunk td {
    padding: 5px 9px;
    border-top: 1px solid var(--line);
    color: var(--text-0);
    white-space: nowrap;
  }
  .tchunk td.num {
    text-align: right;
    font-variant-numeric: tabular-nums;
  }
  .tchunk td.hit {
    color: var(--evidence-text);
    background: var(--evidence-softer);
  }
  .tc-foot {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 6px 9px;
    border-top: 1px solid var(--line);
    font-size: var(--fs-11);
  }
  .linkbtn2 {
    margin-left: auto;
    display: inline-flex;
    align-items: center;
    gap: 4px;
    border: 0;
    background: none;
    color: var(--accent);
    font: inherit;
    cursor: pointer;
  }
  .packbtn {
    margin-left: auto;
    display: inline-flex;
    align-items: center;
    gap: 5px;
    border: 1px solid var(--line-strong);
    background: var(--bg-1);
    color: var(--text-1);
    border-radius: var(--r-chip);
    height: 22px;
    padding: 0 9px;
    font: inherit;
    font-size: var(--fs-11);
    cursor: pointer;
  }
  .packbtn:hover {
    color: var(--accent);
    border-color: var(--accent-ring);
  }
  .markrow {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    margin-left: 8px;
  }
  .markbtn {
    border: 0;
    background: transparent;
    color: var(--faint, var(--muted));
    font-size: 11px;
    padding: 2px 6px;
    border-radius: 6px;
    cursor: pointer;
  }
  .markbtn:hover {
    color: var(--accent);
  }
  .markbtn.on {
    color: var(--accent);
    font-weight: 600;
  }
  .markbtn[aria-disabled="true"]:not(.on) {
    opacity: 0.5;
    cursor: default;
  }
  .markdone {
    font-size: 11px;
  }
  .tres {
    padding: 16px 18px 14px;
    margin-bottom: 16px;
    border-radius: calc(12px * var(--radius-scale));
    background: linear-gradient(180deg, var(--bg-2), var(--bg-1));
    border: 1px solid var(--line-strong);
    box-shadow: var(--shadow-2);
    animation: fade-up var(--dur-3) var(--ease);
  }
  .tres-a {
    margin: 10px 0 12px;
    font-size: var(--fs-15);
    line-height: 1.6;
    color: var(--text-0);
  }
  .tres-grid-wrap {
    overflow-x: auto;
    border: 1px solid var(--line);
    border-radius: calc(8px * var(--radius-scale));
  }
  .tres-grid {
    border-collapse: collapse;
    width: 100%;
    font-size: var(--fs-13);
  }
  .tres-grid th {
    text-align: left;
    font-weight: 500;
    font-size: var(--fs-11);
    font-family: var(--font-mono);
    color: var(--text-2);
    background: var(--bg-2);
    padding: 6px 10px;
    white-space: nowrap;
  }
  .tres-grid td {
    padding: 6px 10px;
    border-top: 1px solid var(--line);
    color: var(--text-0);
    white-space: nowrap;
  }
  .tres-grid td.num {
    text-align: right;
    font-variant-numeric: tabular-nums;
  }
  .tres-grid .srcs {
    width: 1%;
  }
  .cellcite {
    font-size: 10px;
    height: 18px;
    padding: 0 6px;
    margin-right: 3px;
    border-radius: calc(4px * var(--radius-scale));
    border: 1px solid var(--evidence-line);
    background: var(--evidence-softer);
    color: var(--evidence-text);
    cursor: pointer;
  }
  .cellcite:hover {
    background: var(--evidence-soft);
  }
  .tres-foot {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-top: 10px;
  }
  .sqlx {
    font-size: var(--fs-11);
    color: var(--text-2);
    min-width: 0;
  }
  .sqlx summary {
    cursor: pointer;
  }
  .sqlx code {
    display: block;
    margin-top: 6px;
    white-space: pre-wrap;
    word-break: break-word;
    color: var(--text-1);
  }
  .synth-h {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .synth-icon {
    width: 22px;
    height: 22px;
    border-radius: calc(6px * var(--radius-scale));
    display: grid;
    place-items: center;
    color: var(--accent);
    background: var(--accent-soft);
  }
  .synth-m {
    margin-left: auto;
    font-size: var(--fs-11);
  }
  .synth-text {
    margin-top: 10px;
    font-size: var(--fs-15);
    line-height: 1.75;
    color: var(--text-0);
  }
  .sent.ungrounded {
    text-decoration: underline dotted var(--warn);
    text-underline-offset: 4px;
    color: var(--text-1);
  }
  .ug {
    display: inline-flex;
    color: var(--warn);
    margin-right: 4px;
    vertical-align: -1px;
  }
  .ug-note,
  .insufficient {
    display: flex;
    align-items: center;
    gap: 6px;
    margin-top: 10px;
    font-size: var(--fs-12);
    color: var(--text-2);
  }
  .insufficient {
    color: var(--text-1);
    font-size: var(--fs-13);
  }
  .disputed {
    display: grid;
    gap: 5px;
    margin: 8px 0 2px;
    padding: 9px 11px;
    border-radius: calc(9px * var(--radius-scale));
    border: 1px solid var(--warn-soft);
    background: var(--warn-soft);
    font-size: var(--fs-12);
    color: var(--text-1);
  }
  .dz-h {
    display: flex;
    align-items: center;
    gap: 5px;
    color: var(--warn);
  }
  .dz-b q {
    color: var(--text-1);
    font-style: italic;
  }
  .disputed mark.amber {
    background: transparent;
    color: var(--warn);
    font-weight: 600;
  }
  .disputed .linkbtn2 {
    justify-self: start;
  }
  .disagree-banner {
    display: flex;
    gap: 8px;
    align-items: center;
    margin-bottom: 10px;
    padding: 8px 12px;
    border-radius: calc(9px * var(--radius-scale));
    background: var(--warn-soft);
    color: var(--text-1);
    font-size: var(--fs-12);
  }
  .disagree-banner b {
    color: var(--warn);
  }
  .cite-inline.on {
    background: var(--evidence);
    color: var(--bg-0);
  }
  .connect-card {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-bottom: 12px;
    padding: 10px 12px;
    border-radius: calc(10px * var(--radius-scale));
    border: 1px solid var(--line-strong);
    background: var(--bg-1);
    font-size: var(--fs-12);
    color: var(--text-1);
  }
  .connect-card .cc-t {
    flex: 1;
    display: grid;
    gap: 2px;
    min-width: 0;
  }
  .connect-card .cc-t b {
    color: var(--text-0);
    font-size: var(--fs-13);
    font-weight: 550;
  }
  .llm-hint {
    display: flex;
    align-items: center;
    gap: 8px;
    width: 100%;
    margin-bottom: 12px;
    padding: 9px 12px;
    border-radius: calc(10px * var(--radius-scale));
    border: 1px dashed var(--line-strong);
    font-size: var(--fs-12);
    color: var(--text-1);
    text-align: left;
  }
  .llm-hint:hover {
    border-color: var(--accent-ring);
    color: var(--text-0);
  }
  .llm-hint .faint {
    margin-left: auto;
  }
  .cite-inline {
    display: inline-grid;
    place-items: center;
    min-width: 17px;
    height: 17px;
    margin: 0 2px;
    font-size: 10px;
    color: var(--evidence);
    background: var(--evidence-soft);
    border-radius: calc(4px * var(--radius-scale));
    vertical-align: 2px;
  }
  .cards {
    display: grid;
    gap: 10px;
    transition: opacity var(--dur-2) var(--ease);
  }
  .cards.stale {
    opacity: 0.5;
  }
  .card {
    min-width: 0;
    display: flex;
    gap: 14px;
    padding: 14px 16px 12px 14px;
    border-radius: calc(12px * var(--radius-scale));
    background: var(--bg-1);
    border: 1px solid var(--line);
    animation: fade-up var(--dur-3) var(--ease) backwards;
    transition:
      border-color var(--dur-1) var(--ease),
      background var(--dur-1) var(--ease),
      box-shadow var(--dur-2) var(--ease);
  }
  .card.hover {
    border-color: var(--evidence-line);
    background: var(--bg-2);
    box-shadow: var(--glow-evidence);
  }
  .sk-card {
    align-items: flex-start;
  }
  .sk-body {
    flex: 1;
    display: grid;
    gap: 8px;
  }
  .n {
    flex: none;
    width: 22px;
    height: 22px;
    display: grid;
    place-items: center;
    font-size: 11px;
    font-weight: 600;
    color: var(--evidence);
    background: var(--evidence-soft);
    border-radius: calc(6px * var(--radius-scale));
    margin-top: 1px;
    transition:
      background var(--dur-1) var(--ease),
      color var(--dur-1) var(--ease);
  }
  .card.hover .n {
    background: var(--evidence);
    color: var(--bg-0);
  }
  .card-body {
    flex: 1;
    min-width: 0;
  }
  .text {
    font-size: var(--fs-13);
    line-height: 1.7;
    color: var(--text-1);
  }
  .card.hover .text {
    color: var(--text-0);
  }
  .meta {
    display: flex;
    align-items: center;
    flex-wrap: wrap;            /* the document and the page are the citation: they wrap, they are not cut */
    gap: 4px 10px;
    margin-top: 10px;
    font-size: var(--fs-12);
    color: var(--text-2);
    min-width: 0;
  }
  .src {
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
    max-width: 100%;
    padding: 2px 6px 2px 4px;
    margin-left: -4px;
    border-radius: calc(6px * var(--radius-scale));
    color: var(--text-1);
  }
  .src:hover {
    background: var(--bg-3);
    color: var(--accent);
  }
  .src-name {
    font-weight: 500;
  }
  .kind {
    font-size: 10px;
    font-family: var(--font-mono);
    color: var(--text-2);
    padding: 0 4px;
    border: 1px solid var(--line-strong);
    border-radius: calc(4px * var(--radius-scale));
    flex: none;
  }
  .bit {
    max-width: 100%;
  }
  .asof {
    font-size: var(--fs-11);
    color: var(--text-1);
    flex: none;
  }
  .older {
    flex: none;
  }
  .older-note {
    display: flex;
    align-items: center;
    gap: 6px;
    margin: 6px 0 0;
    font-size: var(--fs-12);
    color: var(--warn);
  }
  .score {
    margin-left: auto;
    flex: none;
  }
  .score-bar {
    display: block;
    width: 48px;
    height: 3px;
    border-radius: calc(2px * var(--radius-scale));
    background: var(--bg-3);
    overflow: hidden;
  }
  .score-bar span {
    display: block;
    height: 100%;
    background: var(--text-2);
    border-radius: calc(2px * var(--radius-scale));
  }
  .card.hover .score-bar span {
    background: var(--accent);
  }
  .mentions {
    display: flex;
    flex-wrap: wrap;
    gap: 5px;
    margin-top: 10px;
  }
  .mention,
  .lit-chip {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    height: 22px;
    padding: 0 8px;
    border-radius: var(--r-chip);
    font-size: var(--fs-11);
    color: var(--text-1);
    background: var(--bg-2);
    border: 1px solid var(--line);
    transition:
      border-color var(--dur-1) var(--ease),
      color var(--dur-1) var(--ease);
  }
  .mention.inferred {
    border-style: dashed;
  }
  .mention[data-trust="tentative"] .md {
    background: transparent;
    border: 1.2px dashed var(--c);
    width: 7px;
    height: 7px;
  }
  .mc {
    display: inline-grid;
    place-items: center;
    width: 12px;
    height: 12px;
    border-radius: 50%;
    background: var(--ok-soft);
    color: var(--ok);
    margin-left: -2px;
  }
  .msrc {
    font-size: 10px;
    color: var(--text-2);
    padding-left: 5px;
    border-left: 1px solid var(--line-strong);
  }
  .mention:hover {
    border-color: var(--c);
    color: var(--text-0);
  }
  .md {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--c);
  }
  .more {
    font-size: var(--fs-11);
    color: var(--text-2);
    align-self: center;
  }
  .pane {
    position: relative;
    min-width: 0;
    overflow: hidden;
  }
  .pane-head {
    position: absolute;
    top: 14px;
    left: 16px;
    right: 400px;
    pointer-events: none;
  }
  .pane-sub {
    margin-top: 2px;
    font-size: var(--fs-12);
    color: var(--text-2);
  }
  .lit {
    display: flex;
    flex-wrap: wrap;
    gap: 5px;
    margin-top: 8px;
  }
  .lit-chip {
    background: var(--bg-glass);
    backdrop-filter: blur(12px);
  }
  .lit-chip .mono {
    color: var(--text-2);
  }
  .pane-loading {
    position: absolute;
    inset: 0;
    display: grid;
    place-items: center;
  }
</style>
