<script lang="ts">
  import Connections from "../components/Connections.svelte";
  import DocNotes from "../components/DocNotes.svelte";
  import RecallCheck from "../components/RecallCheck.svelte";
  import { conflictsStore } from "../lib/stores/conflicts.svelte";
  import { conflictsShown } from "../lib/features";
  import { conflictsApi, reliabilityLine, reliabilityTone, updatedWording, type Consistency } from "../lib/conflicts";

  // 2.3: how this document stands against the rest of the memory, and how reliable it has proven
  let cons = $state<Consistency | null>(null);
  const docRel = $derived(conflictsStore.reliability[library.detailId ?? ""]);
  const docRelTone = $derived(reliabilityTone(docRel));
  $effect(() => {
    const id = library.detailId;
    cons = null;
    if (!id || !conflictsShown()) return; // nothing is read for Conflicts while it is switched off
    untrack(() => {
      void conflictsStore.loadReliability();
      void conflictsApi.consistency(id).then((c) => {
        if (library.detailId === id) cons = c;
      }).catch(() => {});
    });
  });
  import { onMount, tick, untrack } from "svelte";
  import { flushQuiet } from "../lib/quiet";
  import Icon from "../components/Icon.svelte";
  import Waiting from "../components/Waiting.svelte";
  import QuietNote from "../components/QuietNote.svelte";
  import { callsStore } from "../lib/stores/calls.svelte";
  import Empty from "../components/Empty.svelte";
  import WatchedBadge from "../components/WatchedBadge.svelte";
  import { tablesStore } from "../lib/stores/tables.svelte";
  import { cellText, groupBySheet } from "../lib/stores/tables.svelte";
  import { library } from "../lib/stores/library.svelte";
  import { importer } from "../lib/stores/importer.svelte";
  import { memory } from "../lib/stores/memory.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { defaultHandoffMode, agentDisplayName } from "../lib/handoff";
  import { compactNumber, docDisplayName, documentKind, documentKindOf, formatBytes, formatRequestedAt, plural, relativeTime } from "../lib/format";
  import { spanSegments } from "../lib/citations";
  import { hasTauri } from "../lib/transport";
  import type { DocumentRow } from "../lib/types";
  import { isOurAnalysis, OUR_ANALYSIS_HELP } from "../lib/analysis";
  import { api } from "../lib/api";
  import { errorMessage } from "../lib/errors";
  import { readInPart, readInPartNote, readInPartShort } from "../lib/readinpart";
  import { asOfLabel, basisText, compareByDate, dateCounts, dateDetail, dateLine, matchesDateFilter, PRECISION_TEXT, type DateFilter } from "../lib/docdates";

  // CG 3.0: a workbook's sheets (hidden tabs, unreadable tabs, the tables on each) for its detail
  $effect(() => {
    const id = library.detailId;
    if (id && /\.(xlsx|xlsm)$/i.test(id) && !(id in tablesStore.sheetsByDoc)) untrack(() => void tablesStore.loadSheets(id));
  });
  const sheetGroups = $derived(library.detailId ? groupBySheet(tablesStore.sheetsByDoc[library.detailId] ?? [], tablesStore.forDoc(library.detailId)) : []);
  const isWorkbook = $derived(!!library.detailId && (tablesStore.sheetsByDoc[library.detailId]?.length ?? 0) > 0);

  // 2.6: correcting the open document's date
  let dateDraft = $state("");
  let dateEditing = $state(false);
  $effect(() => {
    void library.detailId;
    untrack(() => {
      dateEditing = false;
      dateDraft = "";
      library.dateEdit = { status: "idle", error: null };
    });
  });
  async function saveDate(value: string | null) {
    if (!library.detailId) return;
    if (await library.setDate(library.detailId, value)) {
      dateEditing = false;
      dateDraft = "";
    }
  }
  const counts = $derived(library.dateCounts ?? dateCounts(library.docs));
  const hasDates = $derived(library.docs.some((d) => d.as_of !== undefined));
  const DATE_FILTERS: { id: DateFilter; label: string }[] = [
    { id: "all", label: "All" },
    { id: "older", label: "Older" },
    { id: "undated", label: "Undated" },
  ];

  // cg115: a refresh that waited while another screen was open lands as this one opens
  onMount(() => {
    void callsStore.loadMovedAll();           // cg331: documents the call re-check moved, for "This is a call"
    flushQuiet("library");
    flushQuiet("tables");
  });

  let markEl: HTMLElement | undefined = $state();

  $effect(() => {
    if (library.status === "idle") void library.load();
  });

  // route → detail: `#/library/<doc_id>` opens that document (a citation opens it WITH a span first)
  $effect(() => {
    const p = ui.route.param;
    if (p && p !== library.detailId) void library.openDetail(p);
    if (!p && library.detailId) library.closeDetail();
  });

  $effect(() => {
    if (library.scrollPending && markEl && library.detailStatus === "loaded") {
      library.scrollPending = false;
      void tick().then(() => markEl?.scrollIntoView({ block: "center", behavior: ui.motionReduced ? "auto" : "smooth" }));
    }
  });

  const rows = $derived.by(() => {
    const q = library.query.trim().toLowerCase();
    let list = library.docs.filter((d) => (!q || docDisplayName(d).toLowerCase().includes(q) || d.doc_id.toLowerCase().includes(q)) && matchesDateFilter(d, library.dateFilter));
    list = [...list].sort((a, b) => {
      switch (library.sort) {
        case "date":
          return compareByDate(a, b);
        case "name":
          return docDisplayName(a).localeCompare(docDisplayName(b));
        case "chunks":
          return (b.chunk_count ?? 0) - (a.chunk_count ?? 0);
        default:
          return String(b.observed_at ?? "").localeCompare(String(a.observed_at ?? ""));
      }
    });
    return list;
  });

  const totals = $derived({
    chunks: library.docs.reduce((n, d) => n + (d.chunk_count ?? 0), 0),
  });

  const meta = $derived(library.detailMeta);
  const ourAnalysis = $derived(isOurAnalysis(meta));
  const segments = $derived(
    library.highlight ? spanSegments(library.detailText, library.detailBase, library.highlight.start, library.highlight.end) : null,
  );

  function extract(docId: string) {
    library.openHandoff(docId, defaultHandoffMode(memory.activeRow?.entities));
  }

  // cg165b: "Read it again" on a file read in part — queued afresh with the bundled reader
  let readAgainState = $state<{ docId: string; status: "asking" | "queued" | "error"; error?: string } | null>(null);
  async function readAgain(docId: string) {
    readAgainState = { docId, status: "asking" };
    try {
      await api.readAgain(docId);
      readAgainState = { docId, status: "queued" };
      await library.load();
    } catch (e) {
      readAgainState = { docId, status: "error", error: errorMessage(e) };
    }
  }

</script>

<div class="library">
  {#if !library.detailId}
    <div class="page">
      <header class="head">
        <div>
          <h1>Documents</h1>
          <p class="sub mono">
            {#if library.status === "loaded"}
              {plural(library.docsTotal ?? library.docs.length, "document")} · {compactNumber(totals.chunks)} passages{#if library.extractingCount}{" · "}<span class="xhead">extracting {library.extractingCount}</span>{/if}
            {:else}&nbsp;{/if}
          </p>
          <RecallCheck />
        </div>
        <div class="head-actions">
          {#if hasDates}
            <div class="seg" role="group" aria-label="Filter by date">
              {#each DATE_FILTERS as f (f.id)}
                <button type="button" class="seg-b" class:on={library.dateFilter === f.id} aria-pressed={library.dateFilter === f.id} onclick={() => (library.dateFilter = f.id)}
                  title={f.id === "older" ? "Documents well behind the newest documents about the same things" : f.id === "undated" ? "Documents nothing dates" : "Every document"}
                >{f.label}{#if f.id === "older"} <span class="mono num">{counts.older}</span>{:else if f.id === "undated"} <span class="mono num">{counts.undated}</span>{/if}</button>
              {/each}
            </div>
          {/if}
          <div class="filter">
            <Icon name="search" size={13} />
            <input bind:value={library.query} placeholder="Filter documents" aria-label="Filter documents" spellcheck="false" />
          </div>
          <select class="input sort" bind:value={library.sort} aria-label="Sort">
            <option value="added">Recently added</option>
            <option value="date">Document date</option>
            <option value="name">Name</option>
            <option value="chunks">Most passages</option>
          </select>
          <button type="button" class="btn btn--primary btn--sm" onclick={() => importer.chooseFiles()} disabled={!hasTauri() || importer.choosing} title={hasTauri() ? "" : "Drag files onto the window in the browser preview"}>
            <Icon name="upload" size={13} /> {importer.choosing ? "Choosing…" : "Import files"}
          </button>
        </div>
      </header>

      <div class="dropstrip" class:hot={importer.dragging}>
        <div class="ds-icon"><Icon name="upload" size={16} /></div>
        <div class="ds-text">
          <b>Drop files or folders anywhere in this window</b>
          <span>CanonGraph keeps its own copy on this Mac; your files stay as they are and nothing is uploaded. Hidden files and folders are always skipped.</span>
        </div>
      </div>

      {#if importer.dropError}
        <div class="banner danger">
          <Icon name="alert" size={15} /><span>{importer.dropError}</span>
          <button type="button" class="btn btn--ghost btn--sm" onclick={() => (importer.dropError = null)}>Dismiss</button>
        </div>
      {/if}
      {#if importer.note}
        {@const x = importer.note}
        <div class="banner" class:warn={x.capped.length}>
          <Icon name="folder" size={15} />
          <span>
            {x.filesAdded ? `${plural(x.filesAdded, "file")} from ${plural(x.foldersWalked, "folder")}` : "Nothing readable in that folder"}{x.hiddenSkipped ? ` · ${x.hiddenSkipped} hidden skipped` : ""}{x.symlinksSkipped ? ` · ${x.symlinksSkipped} shortcuts skipped` : ""}{x.unreadable ? ` · ${x.unreadable} unreadable` : ""}{x.capped.length ? ` — ${x.capped.join(" ")} Add the rest in smaller batches.` : ""}
          </span>
          <button type="button" class="btn btn--ghost btn--sm" onclick={() => (importer.note = null)}>Dismiss</button>
        </div>
      {/if}

      <QuietNote text={library.note} />
      {#if library.waiting}
        <Waiting retry={() => library.retryNow()} />
      {:else if library.status === "error"}
        <Empty icon="alert" title="Could not load documents">
          {library.error}
          {#snippet actions()}<button type="button" class="btn" onclick={() => library.load()}>Try again</button>{/snippet}
        </Empty>
      {:else if library.status !== "loaded"}
        <div class="table">
          {#each [0, 1, 2, 3, 4, 5] as i (i)}
            <div class="sk-row"><span class="skeleton" style="width:28px;height:28px;border-radius:7px"></span><span class="skeleton" style="height:12px;flex:1;max-width:{320 - i * 20}px"></span><span class="skeleton" style="height:12px;width:60px;margin-left:auto"></span></div>
          {/each}
        </div>
      {:else if !library.docs.length}
        <Empty icon="library" title="No documents yet">
          Drag a PDF, Word file, slide deck or folder onto this window. It becomes searchable and citable immediately,
          and reading then maps what it is about and how it links to your other documents.
          {#snippet actions()}
            {#if hasTauri()}<button type="button" class="btn btn--primary" onclick={() => importer.chooseFiles()}><Icon name="upload" size={14} /> Choose files…</button>{/if}
          {/snippet}
        </Empty>
      {:else}
        <div class="table" role="table" aria-label="Documents">
          <div class="thead" role="row">
            <span role="columnheader">Name</span>
            <span role="columnheader">Type</span>
            <span role="columnheader">As of</span>
            <span role="columnheader" class="r">Passages</span>
            <span role="columnheader" class="r">Size</span>
            <span role="columnheader" class="r">Added</span>
            <span role="columnheader"></span>
          </div>
          <ul class="stagger">
            {#each rows as d, di (d.doc_id)}
              {@const asked = formatRequestedAt(d.extraction_requested_at)}
              <li class="doc-row" role="row" style:--i={di}>
                <button type="button" class="doc-open" onclick={() => ui.go("library", d.doc_id)}>
                  <span class="fi kind-{documentKindOf(d).toLowerCase()}"><Icon name="file" size={14} /></span>
                  <span class="nm">
                    <span class="n1 truncate">{docDisplayName(d)}</span>
                    <span class="n2">
                      {#if asked}<span class="asked">Asked {agentDisplayName(d.extraction_requested_agent, memory.agents) ?? "an agent"} · {asked}</span>
                      {:else if d.doc_id !== docDisplayName(d)}<span class="mono path" title={d.doc_id}>{d.doc_id}</span>
                      {:else}<span>{d.page_count ? plural(d.page_count, "page") + " · " : ""}{d.chunk_count == null ? "? passages" : plural(d.chunk_count, "passage")}</span>{/if}
                      {#if d.extraction?.state === "queued" || d.extraction?.state === "running"}
                        <span class="xstate"><span class="spinner tiny-spin"></span>{d.extraction.state === "running" ? "finding items" : "waiting to extract"}</span>
                      {:else if readInPart(d.extraction)}
                        <span class="xstate warn" title={readInPartNote(d.extraction)}><Icon name="alert" size={11} />{readInPartShort(d.extraction)}</span>
                      {:else if d.extraction?.state === "failed" || d.extraction?.state === "skipped"}
                        <span class="xstate warn" title={d.extraction.reason ?? ""}><Icon name="alert" size={11} />extraction {d.extraction.state}</span>
                      {/if}
                      {#if d.older}<span class="chip chip--warn tiny older" title={d.older.sentence}>older — may be out of date</span>{/if}
                      {#if d.demoted}<span class="chip chip--warn tiny">demoted</span>{/if}
                      {#if d.asset_missing}<span class="chip chip--danger tiny">file missing</span>{/if}
                      <WatchedBadge docId={d.doc_id} />
                      {#if tablesStore.forDoc(d.doc_id).length}
                        {@const tl = tablesStore.forDoc(d.doc_id)}
                        <span class="tbadge" title="{tl.map((x) => x.title).join(', ')}"><Icon name="table" size={11} />{tl.length === 1 ? "1 table" : `${tl.length} tables`}</span>
                      {/if}
                    </span>
                  </span>
                </button>
                <span class="c type">{documentKindOf(d)}</span>
                <span class="c asof" title={dateDetail(d.as_of)}>
                  {#if d.as_of}<span class="ad">{d.as_of.display}</span><span class="ab">{d.as_of.basis === "user" ? "set by you" : basisText(d.as_of).replace(/^the /, "")}</span>
                  {:else if d.as_of === null}<span class="faint">Undated</span>
                  {:else}<span class="faint">—</span>{/if}
                </span>
                <span class="c r mono num">{d.chunk_count ?? "—"}</span>
                <span class="c r mono num faint">{formatBytes(d.byte_size)}</span>
                <span class="c r faint" title={d.observed_at ?? ""}>{relativeTime(d.observed_at)}</span>
                <span class="c acts">
                  {#if d.can_treat_as_call}<button type="button" class="btn btn--ghost btn--sm btn--icon" title="Treat as a call" aria-label="Treat as a call: {docDisplayName(d)}" data-testid="treat-as-call-row" onclick={() => void callsStore.treatAsCall(d.doc_id)}><Icon name="call" size={14} /></button>{/if}
                  {#if callsStore.movedFor(d.doc_id)}<button type="button" class="btn btn--ghost btn--sm btn--icon" title="This is a call" aria-label="This is a call: {docDisplayName(d)}" data-testid="this-is-a-call-row" onclick={() => void callsStore.thisIsACall(callsStore.movedFor(d.doc_id)!)}><Icon name="call" size={14} /></button>{/if}
                  <button type="button" class="btn btn--ghost btn--sm btn--icon" title="Build the graph from this" onclick={() => extract(d.doc_id)}><Icon name="brain" size={14} /></button>
                  <button type="button" class="btn btn--ghost btn--sm btn--icon" title="Remove…" onclick={() => library.previewRemoval(d.doc_id)}><Icon name="trash" size={14} /></button>
                </span>
              </li>
            {:else}
              <li class="none">No documents match “{library.query}”.</li>
            {/each}
          </ul>
          {#if library.docsTruncated}
            <div class="more-row">
              <span class="mono faint">{library.docs.length} of {library.docsTotal}</span>
              <button type="button" class="btn btn--sm" disabled={library.loadingMore} onclick={() => library.loadMoreDocs()}>{library.loadingMore ? "Loading…" : "Load more"}</button>
              {#if library.moreError}<span class="faint" role="alert">Could not load more: {library.moreError}</span>{/if}
            </div>
          {/if}
        </div>
      {/if}
    </div>
  {:else}
    <!-- document detail -->
    <div class="detail">
      <div class="reader">
        <div class="reader-head">
          <button type="button" class="btn btn--ghost btn--sm" onclick={() => ui.go("library")}><Icon name="chevron-left" size={14} /> Library</button>
          <div class="rh-title truncate">{meta ? docDisplayName(meta) : library.detailId}</div>
          {#if library.highlight}<span class="chip chip--evidence">cited passage</span>{/if}
        </div>
        <div class="reader-body">
          {#if library.detailStatus === "error"}
            <Empty icon="alert" title="Could not load this document">{library.detailError}</Empty>
          {:else if library.detailStatus === "loading" && !library.detailText}
            <div class="sk-text">
              {#each Array(14) as _, i (i)}<span class="skeleton" style="height:12px;width:{92 - ((i * 37) % 30)}%"></span>{/each}
            </div>
          {:else}
            {#if library.detailBase > 0}
              <div class="elide mono">… opened at the cited passage — the text before character {library.detailBase.toLocaleString()} is not shown</div>
            {/if}
            <pre class="doc-text selectable">{#if segments}{segments.before}<mark bind:this={markEl} class="cited">{segments.span}</mark>{segments.after}{:else}{library.detailText || "(this document has no text)"}{/if}</pre>
            {#if library.detailCapped}
              <p class="faint end">Showing the first 2,000,000 characters. The rest is stored and searchable — it is just not shown here.</p>
            {:else if library.detailTruncated}
              <button type="button" class="btn btn--sm more" onclick={() => library.loadMore()} disabled={library.detailStatus === "loading"}>
                {#if library.detailStatus === "loading"}<span class="spinner"></span>{/if} Load more
              </button>
            {/if}
          {/if}
        </div>
      </div>

      <aside class="side">
        <div class="label">Document</div>
        <dl class="facts">
          <dt>Type</dt><dd>{documentKindOf(meta ?? { doc_id: library.detailId ?? "" })}</dd>
          {#if meta}
            <dt>Source class</dt>
            <dd class="analysis-dd" data-tour="doc-analysis">
              {#if ourAnalysis}<span class="chip tiny chip--accent">Independent analysis</span>{:else}<span class="faint">Management / data room</span>{/if}
              <span class="date-acts">
                <button type="button" class="btn btn--ghost btn--sm" aria-pressed={ourAnalysis} disabled={library.analysisEdit.status === "saving"} title={OUR_ANALYSIS_HELP}
                  onclick={() => library.detailId && library.setOurAnalysis(library.detailId, !ourAnalysis)}>{ourAnalysis ? "Not an independent analysis" : "Mark as independent analysis"}</button>
              </span>
              {#if library.analysisEdit.error}<span class="small date-err" role="alert">{library.analysisEdit.error}</span>{/if}
            </dd>
          {/if}
          {#if meta?.page_count}<dt>Pages</dt><dd class="mono num">{meta.page_count}</dd>{/if}
          {#if meta?.extraction && readInPart(meta.extraction)}
            {@const ra = readAgainState?.docId === meta.doc_id ? readAgainState : null}
            <dt>Extraction</dt>
            <dd class="read-part">
              <span>{readInPartNote(meta.extraction)}</span>
              <span class="date-acts">
                <button type="button" class="btn btn--ghost btn--sm" disabled={ra?.status === "asking" || ra?.status === "queued"} onclick={() => readAgain(meta.doc_id)}>{ra?.status === "queued" ? "Waiting to be read" : "Read it again"}</button>
              </span>
              {#if ra?.status === "error"}<span class="small date-err" role="alert">{ra.error}</span>{/if}
            </dd>
          {:else if meta?.extraction}<dt>Extraction</dt><dd>{meta.extraction.state}{meta.extraction.reason ? ` — ${meta.extraction.reason}` : ""}</dd>{/if}
          <dt>Passages</dt><dd class="mono num">{meta?.chunk_count ?? "—"}</dd>
          <dt>Size</dt><dd class="mono num">{formatBytes(meta?.byte_size)}</dd>
          <dt>Characters</dt><dd class="mono num">{library.detailTotal?.toLocaleString() ?? "—"}</dd>
          <dt>As of</dt>
          <dd class="asof-dd" data-tour="doc-date">
            {#if meta?.as_of}
              <span class="ad">{meta.as_of.display}</span>
              <span class="faint small">{PRECISION_TEXT[meta.as_of.precision] ?? meta.as_of.precision} · from {basisText(meta.as_of)}</span>
              {#if meta.as_of.corroborated_by}<span class="faint small">matches {basisText({ basis: meta.as_of.corroborated_by.basis, label: "", display: "", precision: "day" })} ({meta.as_of.corroborated_by.display})</span>{/if}
              {#if meta.as_of.evidence}<span class="faint small mono ev" title={meta.as_of.evidence}>“{meta.as_of.evidence}”</span>{/if}
              {#if meta.as_of.note}<span class="faint small note">{meta.as_of.note}</span>{/if}
              {#if meta.as_of.basis === "user" && meta.as_of.automatic}<span class="faint small">automatic date: {meta.as_of.automatic.display}</span>{/if}
            {:else}
              <span class="faint">{asOfLabel(meta?.as_of)}</span>
            {/if}
            {#if meta?.older}<span class="chip chip--warn tiny older">older — may be out of date</span><span class="small older-why">{meta.older.sentence}</span>{/if}
            {#if meta && meta.as_of !== undefined}
              {#if !dateEditing}
                <span class="date-acts">
                  <button type="button" class="btn btn--ghost btn--sm" onclick={() => { dateEditing = true; dateDraft = ""; }}>Correct date</button>
                  {#if meta.as_of?.basis === "user"}<button type="button" class="btn btn--ghost btn--sm" disabled={library.dateEdit.status === "saving"} onclick={() => saveDate(null)}>Use automatic date</button>{/if}
                </span>
              {:else}
                <form class="date-form" onsubmit={(e) => { e.preventDefault(); void saveDate(dateDraft); }}>
                  <input class="input" bind:value={dateDraft} placeholder="Feb 2021 · 2021-02-15 · Q3 2025-26" aria-label="Document date" spellcheck="false" />
                  <button type="submit" class="btn btn--primary btn--sm" disabled={library.dateEdit.status === "saving"}>{library.dateEdit.status === "saving" ? "Saving…" : "Save"}</button>
                  <button type="button" class="btn btn--ghost btn--sm" onclick={() => { dateEditing = false; library.dateEdit = { status: "idle", error: null }; }}>Cancel</button>
                </form>
                {#if meta.as_of?.candidates?.length}
                  <span class="picks" aria-label="Other dates found">
                    {#each meta.as_of.candidates as c, ki (c.basis + c.label + "#" + ki)}
                      <button type="button" class="chip tiny pick" title="{c.display} · from {basisText({ basis: c.basis, label: c.label, display: c.display, precision: c.precision })}{c.rejected ? ` — ${c.rejected}` : ''}" onclick={() => void saveDate(c.label)}>{c.display}</button>
                    {/each}
                  </span>
                {/if}
                {#if library.dateEdit.error}<span class="small date-err" role="alert">{library.dateEdit.error}</span>{/if}
              {/if}
            {/if}
          </dd>
          <dt>Added</dt><dd>{relativeTime(meta?.observed_at)}</dd>
          {#if meta?.source}<dt>Source</dt><dd class="mono src selectable" title={meta.source}>{meta.source}</dd>{/if}
          <dt>ID</dt><dd class="mono selectable">{library.detailId}</dd>
          {#if conflictsShown()}
            <dt>Reliability</dt>
            <dd class="rel-dd" data-tour="doc-reliability">
              {#if docRelTone}<span class="chip tiny rel rel--{docRelTone}">{docRelTone === "reliable" ? "reliable" : "questioned"} · {Math.round((docRel?.reliability ?? 0.5) * 100)}%</span>{:else}<span class="faint">neutral</span>{/if}
              <span class="rel-why faint">{reliabilityLine(docRel)}</span>
            </dd>
          {/if}
        </dl>
        {#if conflictsShown() && cons && (cons.disagrees || cons.changes)}
          <button type="button" class="cons" onclick={() => conflictsStore.showForDocument(library.detailId!)}>
            <Icon name="split" size={13} /><span>{updatedWording(cons.summary)}</span><Icon name="arrow-right" size={12} />
          </button>
        {/if}
        <Connections docId={library.detailId!} />
        <DocNotes docId={library.detailId!} />
        <div class="side-actions">
          <button type="button" class="btn btn--primary btn--sm" onclick={() => extract(library.detailId!)}><Icon name="brain" size={13} /> {meta?.extraction_requested_at ? "Ask again" : "Build the graph from this"}</button>
          {#if meta?.can_treat_as_call}<button type="button" class="btn btn--ghost btn--sm" data-testid="treat-as-call" onclick={() => void callsStore.treatAsCall(library.detailId!)}><Icon name="call" size={13} /> Treat as a call</button>{/if}
          {#if callsStore.movedFor(library.detailId!)}<button type="button" class="btn btn--ghost btn--sm" data-testid="this-is-a-call" onclick={() => void callsStore.thisIsACall(callsStore.movedFor(library.detailId!)!)}><Icon name="call" size={13} /> This is a call</button>{/if}
          <button type="button" class="btn btn--ghost btn--sm" onclick={() => library.previewRemoval(library.detailId!)}><Icon name="trash" size={13} /> Remove…</button>
        </div>
        {#if meta?.extraction_requested_at}
          <p class="asked-line">Asked {agentDisplayName(meta.extraction_requested_agent, memory.agents) ?? "an agent"} to read this at {formatRequestedAt(meta.extraction_requested_at)}. What it adds shows up in Activity as it arrives.</p>
        {/if}

        {#if isWorkbook}
          {@const shs = tablesStore.sheetsByDoc[library.detailId!] ?? []}
          <div class="label findings-label">Sheets <span class="mono">{shs.length}</span> · Tables <span class="mono">{tablesStore.forDoc(library.detailId).length}</span></div>
          <ul class="sheetlist" aria-label="Sheets">
            {#each sheetGroups as g, gi (g.sheet?.name ?? `rest-${gi}`)}
              <li class="sheet">
                <div class="sh-h">
                  <Icon name="table" size={12} />
                  <b class="truncate">{g.sheet?.name ?? "Other tables"}</b>
                  {#if g.sheet && g.sheet.state !== "visible"}<span class="chip">hidden</span>{/if}
                  {#if g.sheet?.error}<span class="chip chip--warn" title={g.sheet.error}>not fully read</span>{/if}
                  <span class="mono faint">{g.tables.length ? plural(g.tables.length, "table") : "no table"}</span>
                </div>
                {#each g.tables as tb (tb.sql_name)}
                  <button type="button" class="tcard tcard--sheet" onclick={() => void tablesStore.show(tb.sql_name)}>
                    <span class="tc-h"><b class="truncate">{tb.caption || tb.title}</b><span class="mono faint">{tb.range ?? ""} · {tb.row_count}×{tb.columns.length}</span></span>
                    <span class="tc-grid" style:grid-template-columns="repeat({Math.min(4, tb.columns.length)}, minmax(0, 1fr))">
                      {#each tb.columns.slice(0, 4) as c, ki (c.name + "#" + ki)}<span class="th truncate">{c.label}{#if c.unit} <span class="faint">{c.unit}</span>{/if}</span>{/each}
                      {#each (tb.preview ?? []).slice(0, 3) as row, ri (ri)}
                        {#each row.slice(1, 5) as v, ci (ci)}<span class="td truncate" class:num={typeof v === "number"}>{cellText(v)}</span>{/each}
                      {/each}
                    </span>
                    <span class="tc-sub faint">{tb.totals ? `${plural(tb.totals, "total row")} kept out of sums · ` : ""}{tb.truncated ? "cut at the cell budget · " : ""}every cell cited</span>
                    <span class="tc-open">Open table <Icon name="arrow-right" size={11} /></span>
                  </button>
                {/each}
              </li>
            {/each}
          </ul>
        {:else if tablesStore.forDoc(library.detailId).length}
          <div class="label findings-label">Tables <span class="mono">{tablesStore.forDoc(library.detailId).length}</span></div>
          <ul class="tlist">
            {#each tablesStore.forDoc(library.detailId) as tb (tb.sql_name)}
              <li>
                <button type="button" class="tcard" onclick={() => void tablesStore.show(tb.sql_name)}>
                  <span class="tc-h"><Icon name="table" size={13} /><b class="truncate">{tb.title}</b><span class="mono faint">{tb.row_count}×{tb.columns.length}</span></span>
                  <span class="tc-sub faint">{tb.sheet ? `sheet ${tb.sheet}` : tb.page ? `page ${tb.page}` : "table"} · every cell cited</span>
                  <span class="tc-grid" style:grid-template-columns="repeat({Math.min(3, tb.columns.length)}, minmax(0, 1fr))">
                    {#each tb.columns.slice(0, 3) as c, ki (c.name + "#" + ki)}<span class="th truncate">{c.label}</span>{/each}
                    {#each (tb.preview ?? []).slice(0, 3) as row, ri (ri)}
                      {#each row.slice(1, 4) as v, ci (ci)}<span class="td truncate" class:num={typeof v === "number"}>{cellText(v)}</span>{/each}
                    {/each}
                  </span>
                  <span class="tc-open">Open table <Icon name="arrow-right" size={11} /></span>
                </button>
              </li>
            {/each}
          </ul>
        {/if}

      </aside>
    </div>
  {/if}
</div>

<style>
  .seg {
    display: inline-flex;
    border: 1px solid var(--line);
    border-radius: 999px;
    padding: 2px;
    gap: 2px;
    background: var(--bg-1);
  }
  .seg-b {
    border: 0;
    background: transparent;
    color: var(--text-1);
    font: inherit;
    font-size: var(--fs-12);
    padding: 3px 10px;
    border-radius: 999px;
    cursor: pointer;
  }
  .seg-b.on {
    background: var(--bg-3);
    color: var(--text-0);
  }
  .seg-b .num {
    margin-left: 4px;
    color: var(--text-2);
    font-size: var(--fs-11);
  }
  .asof {
    display: grid;
    gap: 1px;
    min-width: 0;
    font-size: var(--fs-12);
  }
  .asof .ad,
  .asof-dd .ad {
    color: var(--text-0);
  }
  .asof .ad {
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .asof .ab {
    color: var(--text-2);
    font-size: var(--fs-11);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .asof-dd,
  .read-part {
    display: grid;
    gap: 3px;
    justify-items: start;
  }
  .asof-dd .ev {
    max-width: 100%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .older-why {
    color: var(--warn);
  }
  .date-acts {
    display: flex;
    gap: 4px;
    margin-left: -8px;
  }
  .date-form {
    display: flex;
    gap: 6px;
    width: 100%;
  }
  .date-form .input {
    flex: 1;
    min-width: 0;
  }
  .picks {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
  }
  .pick {
    cursor: pointer;
    font: inherit;
    font-size: var(--fs-11);
  }
  .date-err {
    color: var(--danger);
  }
  .tbadge {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: var(--fs-11);
    color: var(--accent);
  }
  .sheetlist {
    list-style: none;
    margin: 0 0 12px;
    padding: 0;
    display: grid;
    gap: 10px;
  }
  .sheet {
    display: grid;
    gap: 6px;
  }
  .sh-h {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: var(--fs-12);
    color: var(--text-1);
    min-width: 0;
  }
  .sh-h .mono {
    margin-left: auto;
  }
  .tcard--sheet {
    margin-left: 18px;
    width: calc(100% - 18px);
  }
  .tlist {
    list-style: none;
    margin: 0 0 6px;
    padding: 0;
    display: grid;
    gap: 8px;
  }
  .tcard {
    width: 100%;
    display: grid;
    gap: 6px;
    padding: 10px 12px;
    border-radius: calc(10px * var(--radius-scale));
    border: 1px solid var(--line);
    background: var(--bg-1);
    text-align: left;
    color: inherit;
    font: inherit;
    cursor: pointer;
    transition: border-color var(--dur-1) var(--ease);
  }
  .tcard:hover {
    border-color: var(--accent-ring);
  }
  .tc-h {
    display: flex;
    align-items: center;
    gap: 7px;
    color: var(--accent);
    font-size: var(--fs-13);
    min-width: 0;
  }
  .tc-h b {
    color: var(--text-0);
    font-weight: 600;
    flex: 1;
    min-width: 0;
  }
  .tc-h .mono {
    font-size: var(--fs-11);
  }
  .tc-sub {
    font-size: var(--fs-11);
  }
  .tc-grid {
    display: grid;
    gap: 0;
    border: 1px solid var(--line);
    border-radius: calc(6px * var(--radius-scale));
    overflow: hidden;
    font-size: var(--fs-11);
  }
  .tc-grid .th {
    background: var(--bg-2);
    color: var(--text-2);
    padding: 4px 6px;
    font-family: var(--font-mono);
  }
  .tc-grid .td {
    padding: 4px 6px;
    border-top: 1px solid var(--line);
    color: var(--text-1);
  }
  .tc-grid .td.num {
    text-align: right;
    font-variant-numeric: tabular-nums;
  }
  .tc-open {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: var(--fs-12);
    color: var(--accent);
  }
  .library {
    position: absolute;
    inset: 0;
    overflow: auto;
  }
  .page {
    max-width: 1180px;
    margin: 0 auto;
    padding: 28px 36px 60px;
  }
  .head {
    display: flex;
    justify-content: space-between;
    align-items: flex-end;
    gap: 20px;
  }
  h1 {
    font-size: var(--fs-24);
    font-weight: 600;
    letter-spacing: -0.02em;
  }
  .sub {
    margin-top: 4px;
    font-size: var(--fs-12);
    color: var(--text-2);
  }
  .head-actions {
    display: flex;
    gap: 8px;
    align-items: center;
  }
  .filter {
    display: flex;
    align-items: center;
    gap: 8px;
    height: 26px;
    padding: 0 10px;
    width: 200px;
    border-radius: var(--r-control);
    background: var(--bg-1);
    border: 1px solid var(--line-strong);
    color: var(--text-2);
  }
  .filter:focus-within {
    border-color: var(--accent-ring);
    box-shadow: var(--glow-focus);
  }
  .filter input {
    border: 0;
    background: none;
    flex: 1;
    min-width: 0;
    font-size: var(--fs-12);
  }
  .sort {
    height: 26px;
    width: auto;
    font-size: var(--fs-12);
    padding: 0 10px;
  }
  .dropstrip {
    display: flex;
    align-items: center;
    gap: 14px;
    margin-top: 22px;
    padding: 14px 16px;
    border-radius: calc(12px * var(--radius-scale));
    border: 1px dashed var(--line-strong);
    background: linear-gradient(90deg, var(--accent-softer), transparent 60%);
    transition:
      border-color var(--dur-2) var(--ease),
      background var(--dur-2) var(--ease);
  }
  .dropstrip.hot {
    border-color: var(--accent);
    background: var(--accent-soft);
  }
  .ds-icon {
    width: 34px;
    height: 34px;
    border-radius: calc(9px * var(--radius-scale));
    display: grid;
    place-items: center;
    color: var(--accent);
    background: var(--accent-soft);
  }
  .ds-text {
    display: flex;
    flex-direction: column;
    font-size: var(--fs-12);
    color: var(--text-2);
  }
  .ds-text b {
    font-size: var(--fs-13);
    color: var(--text-0);
    font-weight: 550;
  }
  .banner {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-top: 12px;
    padding: 10px 12px;
    border-radius: calc(10px * var(--radius-scale));
    background: var(--bg-2);
    border: 1px solid var(--line);
    color: var(--text-1);
    font-size: var(--fs-12);
  }
  .banner span {
    flex: 1;
  }
  .banner.danger {
    color: var(--danger);
    background: var(--danger-soft);
    border-color: transparent;
  }
  .banner.warn {
    color: var(--warn);
    background: var(--warn-soft);
    border-color: transparent;
  }
  .table {
    margin-top: 22px;
    border: 1px solid var(--line);
    border-radius: calc(12px * var(--radius-scale));
    background: var(--bg-1);
    overflow: hidden;
  }
  .thead,
  .doc-row {
    display: grid;
    grid-template-columns: minmax(0, 1fr) 90px 108px 80px 84px 96px 84px;
    align-items: center;
  }
  .thead {
    height: 36px;
    padding: 0 12px 0 16px;
    font-family: var(--font-mono);
    font-size: 10.5px;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: var(--text-2);
    border-bottom: 1px solid var(--line);
    background: var(--bg-0);
  }
  .r {
    text-align: right;
  }
  .doc-row {
    min-height: 58px;
    padding: 0 12px 0 10px;
    border-bottom: 1px solid var(--line);
    transition: background var(--dur-1) var(--ease);
    animation: fade-up var(--dur-2) var(--ease) backwards;
  }
  .doc-row:last-child {
    border-bottom: 0;
  }
  .doc-row:hover {
    background: var(--bg-2);
  }
  .doc-open {
    display: flex;
    align-items: center;
    gap: 12px;
    min-width: 0;
    max-width: 100%;
    overflow: hidden;
    padding: 10px 6px;
    text-align: left;
    border-radius: calc(8px * var(--radius-scale));
  }
  .fi {
    width: 30px;
    height: 30px;
    flex: none;
    border-radius: calc(8px * var(--radius-scale));
    display: grid;
    place-items: center;
    color: var(--text-1);
    background: var(--bg-3);
    border: 1px solid var(--line);
  }
  .fi.kind-pdf {
    color: var(--type-0);
  }
  .fi.kind-word {
    color: var(--type-4);
  }
  .fi.kind-slides {
    color: var(--type-8);
  }
  .fi.kind-sheet {
    color: var(--type-2);
  }
  .fi.kind-markdown {
    color: var(--type-6);
  }
  .nm {
    display: flex;
    flex-direction: column;
    flex: 1 1 auto;
    min-width: 0;
  }
  .n1 {
    font-weight: 550;
    color: var(--text-0);
  }
  .doc-open:hover .n1 {
    color: var(--accent);
  }
  /* cg158: nothing in the name cell may paint outside it. The path clips with an ellipsis (its full
     text is the title); the chips wrap onto a further line inside the cell instead of running on. */
  .n2 {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 2px 6px;
    font-size: var(--fs-11);
    color: var(--text-2);
    min-width: 0;
    max-width: 100%;
    white-space: nowrap;
    overflow: hidden;
  }
  .n2 > * {
    max-width: 100%;
    min-width: 0;
  }
  .n2 .path {
    flex: 0 1 100%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .asked {
    color: var(--info);
  }
  .tiny {
    height: 17px;
    padding: 0 6px;
    font-size: 10.5px;
  }
  .c {
    font-size: var(--fs-12);
  }
  .type {
    color: var(--text-1);
  }
  .findings {
    padding: 2px 8px;
    border-radius: var(--r-chip);
    color: var(--text-0);
    background: var(--bg-3);
    border: 1px solid var(--line-strong);
    font-size: var(--fs-12);
  }
  .findings.has-pending {
    border-color: var(--accent-ring);
    color: var(--accent);
  }
  .xstate {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    color: var(--info);
  }
  .xstate.warn {
    color: var(--warn);
  }
  .tiny-spin {
    width: 10px;
    height: 10px;
  }
  .xhead {
    color: var(--info);
  }
  .more-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 10px 16px;
    border-top: 1px solid var(--line);
    font-size: var(--fs-11);
  }
  .findings:hover {
    border-color: var(--accent-ring);
    color: var(--accent);
  }
  .acts {
    display: flex;
    justify-content: flex-end;
    gap: 2px;
    opacity: 0;
    transition: opacity var(--dur-1) var(--ease);
  }
  .doc-row:hover .acts,
  .doc-row:focus-within .acts {
    opacity: 1;
  }
  .none {
    padding: 28px;
    text-align: center;
    color: var(--text-2);
  }
  .trunc {
    padding: 10px 16px;
    font-size: var(--fs-11);
    color: var(--warn);
    border-top: 1px solid var(--line);
  }
  .sk-row {
    display: flex;
    align-items: center;
    gap: 14px;
    height: 58px;
    padding: 0 16px;
    border-bottom: 1px solid var(--line);
  }
  /* ---- detail ---- */
  .detail {
    position: absolute;
    inset: 0;
    display: grid;
    grid-template-columns: 1fr 340px;
  }
  .reader {
    display: flex;
    flex-direction: column;
    min-height: 0;
    min-width: 0;
  }
  .reader-head {
    display: flex;
    align-items: center;
    gap: 10px;
    height: 48px;
    padding: 0 20px 0 12px;
    border-bottom: 1px solid var(--line);
  }
  .rh-title {
    font-weight: 600;
    flex: 1;
  }
  .reader-body {
    flex: 1;
    overflow: auto;
    padding: 36px 48px 80px;
  }
  .doc-text {
    max-width: 720px;
    margin: 0 auto;
    white-space: pre-wrap;
    word-wrap: break-word;
    font-family: var(--font-sans);
    font-size: var(--fs-15);
    line-height: 1.8;
    color: var(--text-1);
  }
  .doc-text mark.cited {
    padding: 2px 3px;
    border-radius: calc(4px * var(--radius-scale));
    box-shadow: var(--glow-evidence);
    color: var(--text-0);
    background: var(--evidence-soft);
  }
  .elide {
    max-width: 720px;
    margin: 0 auto 18px;
    font-size: var(--fs-11);
    color: var(--text-2);
  }
  .sk-text {
    max-width: 720px;
    margin: 0 auto;
    display: grid;
    gap: 12px;
  }
  .more {
    display: flex;
    margin: 24px auto 0;
  }
  .end {
    max-width: 720px;
    margin: 20px auto 0;
  }
  .side {
    min-width: 0;
    overflow-x: hidden;
    border-left: 1px solid var(--line);
    background: var(--bg-1);
    padding: 20px;
    overflow: auto;
  }
  .facts {
    display: grid;
    grid-template-columns: 84px 1fr;
    gap: 7px 10px;
    margin: 10px 0 0;
    font-size: var(--fs-12);
  }
  .facts dt {
    color: var(--text-2);
  }
  .facts dd {
    margin: 0;
    color: var(--text-0);
    min-width: 0;
    overflow-wrap: anywhere;
  }
  .facts .src {
    font-size: var(--fs-11);
    color: var(--text-1);
  }
  .side-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-top: 18px;
  }
  .asked-line {
    margin-top: 10px;
    font-size: var(--fs-12);
    color: var(--info);
  }
  .findings-label {
    margin: 26px 0 8px;
    display: flex;
    justify-content: space-between;
  }
  .small {
    font-size: var(--fs-12);
  }
  .flist {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 2px;
  }
  .finding {
    display: flex;
    align-items: center;
    gap: 8px;
    width: 100%;
    padding: 7px 8px;
    border-radius: calc(7px * var(--radius-scale));
    text-align: left;
    font-size: var(--fs-12);
  }
  .finding:hover {
    background: var(--bg-3);
  }
  .fdot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--c);
    flex: none;
  }
  .finding {
    min-width: 0;
  }
  .ft {
    flex: 1;
    min-width: 0;
    color: var(--text-0);
  }
  .fk {
    color: var(--text-2);
    font-size: var(--fs-11);
    white-space: nowrap;
    max-width: 64px;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .rel-dd {
    display: grid;
    gap: 3px;
  }
  .rel-why {
    font-size: 11px;
  }
  .rel--questioned {
    color: var(--warn);
    background: var(--warn-soft);
  }
  .rel--reliable {
    color: var(--ok);
  }
  .cons {
    display: flex;
    align-items: center;
    gap: 8px;
    width: 100%;
    margin-top: 10px;
    padding: 9px 11px;
    border-radius: calc(9px * var(--radius-scale));
    background: var(--warn-soft);
    color: var(--warn);
    font-size: var(--fs-12);
    text-align: left;
  }
  .cons span {
    flex: 1;
  }
</style>
