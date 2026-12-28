<script lang="ts">
  import Guard from "../components/Guard.svelte";
  import { clearPoll, pollTimeout } from "../lib/visibleTimer";
  // cg171 — Overview: the page a project opens on. A summary of the project and company in tabs
  // (At a glance, Financials, Technology, Locations, Customers and products, People and team,
  // Vendors and contracts). A page is tabs; a tab is blocks; the app's own tabs are ordinary blocks,
  // and the person can rename, reorder, hide and add (Edit page), add their own questions, panels,
  // notes and analyses, and approve what an AI app proposes. Every item says what it is: from the
  // documents, the app's view, or yours. Design: ~/CanonGraph/Overview — design (2026-12-01).md.
  import { tick, untrack } from "svelte";
  import Icon from "../components/Icon.svelte";
  import Empty from "../components/Empty.svelte";
  import Waiting from "../components/Waiting.svelte";
  import QuietNote from "../components/QuietNote.svelte";
  import BlockFrame from "../components/overview/BlockFrame.svelte";
  import PnlSource from "../components/overview/PnlSource.svelte";
  import DataTable from "../components/overview/DataTable.svelte";
  import AccountFocus from "../components/overview/AccountFocus.svelte";
  import ProjectKind from "../components/overview/ProjectKind.svelte";
  import Tiles from "../components/overview/Tiles.svelte";
  import KeyDocs from "../components/overview/KeyDocs.svelte";
  import About from "../components/overview/About.svelte";
  import ClosedGroup from "../components/overview/ClosedGroup.svelte";
  import KeyMeasures from "../components/overview/KeyMeasures.svelte";
  import SetAside from "../components/overview/SetAside.svelte";
  import OlderVersions from "../components/overview/OlderVersions.svelte";
  import ReadForPage from "../components/overview/ReadForPage.svelte";
  import FinancialsRead from "../components/overview/FinancialsRead.svelte";
  import Timeline from "../components/overview/Timeline.svelte";
  import Decisions from "../components/overview/Decisions.svelte";
  import NewSince from "../components/overview/NewSince.svelte";
  import Locations from "../components/overview/Locations.svelte";
  import Requests from "../components/overview/Requests.svelte";
  import Week from "../components/overview/Week.svelte";
  import QuestionBlock from "../components/overview/QuestionBlock.svelte";
  import NoteBlock from "../components/overview/NoteBlock.svelte";
  import PanelBlock from "../components/overview/PanelBlock.svelte";
  import AnalysisBlock from "../components/overview/AnalysisBlock.svelte";
  import AddBlock from "../components/overview/AddBlock.svelte";
  import TextBlock from "../components/overview/TextBlock.svelte";
  import DiagramBlock from "../components/overview/DiagramBlock.svelte";
  import TextView from "../components/overview/TextView.svelte";
  import DiagramView from "../components/overview/DiagramView.svelte";
  import WhatYouCanDo from "../components/overview/WhatYouCanDo.svelte";
  import NeedsAttention from "../components/overview/NeedsAttention.svelte";
  import RecentChanges from "../components/overview/RecentChanges.svelte";
  import AccountFacts from "../components/overview/AccountFacts.svelte";
  import SentimentChart from "../components/overview/SentimentChart.svelte";
  import PeopleTree from "../components/overview/PeopleTree.svelte";
  import CompaniesTable from "../components/overview/CompaniesTable.svelte";
  import OppsTable from "../components/overview/OppsTable.svelte";
  import LinkedWork from "../components/overview/LinkedWork.svelte";
  import { ACCOUNT_TITLES, countsFrom, isAccountKind, projectExists, type CompaniesData, type OppsData, type PeopleTreeData, type SentimentChartData, type AccountFactsData, type FocusData, type WorkData } from "../lib/account";
  import { accountUi } from "../lib/stores/account.svelte";
  import { memory } from "../lib/stores/memory.svelte";
  import PanelProposals from "../components/overview/PanelProposals.svelte";
  import { panelsStore } from "../lib/stores/panels.svelte";
  import { setStripHidden, stripHidden, type StripAction } from "../lib/workspaceStrip";
  import type { Diagram, TextDoc } from "../lib/workspace";
  import FactPop from "../components/overview/FactPop.svelte";
  import SubjectPage from "../components/overview/SubjectPage.svelte";
  import ChangePage from "../components/overview/ChangePage.svelte";
  import { CHANGE_LABEL } from "../lib/overviewChange";
  import { contractRows, nextPollMs, pageForPerson, pageForSystem, pageForVendor, pagesApi, POLL_MAX_ATTEMPTS, type PageRow } from "../lib/pages";
  import MarkLabel from "../components/overview/MarkLabel.svelte";
  import RemovedRows from "../components/overview/RemovedRows.svelte";
  import { overviewStore as S } from "../lib/stores/overview.svelte";
  import { RemoveAsk } from "../lib/removeAsk.svelte";
  import RemoveAskBar from "../components/RemoveAskBar.svelte";
  import { briefingStore as B } from "../lib/stores/briefing.svelte";
  import { peek } from "../lib/stores/peek.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { clockText, dayText, openingScreen, projectTitle } from "../lib/briefing";
  import { attentionItems, BLOCK_TITLES, PAGE_MARK_LINE, dateText, EARLIER_VERSION_WORDS, LONG_TEXT, proposalCard, UNDERSTANDING_MARKS, lastRunWithChanges, rereadingLine, customersTable, customerTypesTable, factLabels, financialsTable, headcountTable, OTHER_COSTS_NOTE, OTHER_COSTS_TITLE, otherCostsTable, markOfBlock, carriedLine, peopleTable, productsTable, removedFor, technologyTable, vendorsTable, type Mark, type Overview, type RowTable, type RowWrong } from "../lib/overview";
  import { SAMPLE_NO_AI, SAMPLE_NOTE, SAMPLE_TITLE } from "../lib/sampleProject";
  import type { Block, Tab } from "../lib/overviewLayout";
  import { shownBlocks } from "../lib/overviewLayout";

  $effect(() => {
    untrack(() => {
      S.start();
      B.start("overview");
      void S.load();
      // a dev-only affordance of the mock engine: the scenario's starting screen state
      if (import.meta.env.DEV && typeof location !== "undefined") {
        const q = new URLSearchParams(location.search);
        const sc = q.get("overview");
        if (sc === "edit" || sc === "add-block") S.editing = true;
        if (sc === "add-block") S.chooser = true;
        const t = q.get("tab") ?? (sc === "question" || sc === "custom" ? "t:1" : null);
        if (t) S.tabId = t;
      }
    });
    return () => {
      S.stop();                            // cg180: the poll belongs to this screen
      B.stop("overview");
    };
  });

  // cg255: the vendor and contract pages (an older engine has none: the rows are then not buttons)
  let pageRows = $state<PageRow[]>([]);
  let openPage = $state<string | null>(null);
  const vendorPage = (rowId: string): PageRow | null => {
    const v = S.data?.vendors.find((x) => x.id === rowId);
    return v ? pageForVendor(v.name, pageRows) : null;
  };
  const systemPage = (rowId: string): PageRow | null => {
    const v = S.data?.technology.find((x) => x.id === rowId);
    return v ? pageForSystem(v.name, pageRows) : null;
  };
  // cg270: a retired or planned system (the closed line under the table) opens its page as an in-use row does
  const closedSystemPage = (rowId: string): PageRow | null => {
    const v = S.data?.technology_closed?.find((x) => x.id === rowId);
    return v ? pageForSystem(v.name, pageRows) : null;
  };
  const personPage = (rowId: string): PageRow | null => {
    const v = S.data?.people.find((x) => x.id === rowId) ?? S.data?.people_other?.find((x) => x.id === rowId);
    return v ? pageForPerson(v.name, v.organisation, pageRows) : null;
  };
  $effect(() => {
    void S.data?.vendors.length;
    void S.data?.people.length;
    void S.data?.technology.length;
    // cg277: while the pages are being built for the first time the list says so; ask again (bounded) until they are
    let alive = true;
    let attempt = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const ask = () => {
      pagesApi.list().then((l) => {
        if (!alive) return;
        pageRows = l.pages;
        if (l.preparing && attempt < POLL_MAX_ATTEMPTS) timer = pollTimeout(ask, nextPollMs(attempt++));
      }, () => { if (alive) pageRows = []; });
    };
    untrack(ask);
    return () => { alive = false; clearPoll(timer); };
  });

  // cg318: "Wrong" on a row of a table, and the marks rows carry
  const wr = (table: RowTable): RowWrong => ({
    table, editing: S.editing, marks: S.data?.row_marks ?? {}, only: S.oneSourceOnly,
    onpreview: (id, re, n) => S.wrongPreview(table, id, re, n),
    onconfirm: (id, re, n, ex) => S.markWrong(table, id, re, n, ex),
  });
  const o = $derived(S.data);
  const tabs = $derived(S.shownTabs);
  const tab = $derived(S.tab);
  const building = $derived(o?.header.state === "building");
  const labels = $derived(o ? factLabels(o) : new Map<string, string>());
  const panelTitles = $state<Record<string, string>>({});
  // Remove this tab asks once, naming the tab; nothing goes until it is confirmed.
  const tabAsk = new RemoveAsk({
    remove: (id) => S.removeTab(id),
    restoreFocus: (opener) => void tick().then(() => (opener?.isConnected ? opener : document.getElementById(`ovt-${S.tabId}`))?.focus()),
  });
  $effect(() => {
    void tab?.id;
    void S.editing;
    untrack(() => tabAsk.dismiss());
  });
  let renameDraft = $state("");
  $effect(() => {
    renameDraft = tab?.title ?? "";
  });
  let newTab = $state("");
  let addingTab = $state(false);

  const titleOf = (b: Block): string => {
    if (b.kind === "builtin" && b.key) return BLOCK_TITLES[b.key];
    if (b.kind === "question") return "Your question";
    if (b.kind === "panel") return panelTitles[b.panel ?? ""] ?? "Panel";
    if (b.kind === "note") return "Your note";
    if (b.kind === "text") return "Written section";
    if (b.kind === "diagram") return "Diagram";
    if (isAccountKind(b.kind)) return ACCOUNT_TITLES[b.kind];
    return o?.analyses.find((a) => a.id === b.analysis)?.title ?? "Analysis";
  };
  const markOf = (b: Block): Mark => (b.kind === "builtin" ? (b.key === "ai" || b.key === "reading" ? "view" : b.key === "decisions" || b.key === "keydates" ? "yours" : "documents") : markOfBlock(b.kind));

  // cg375: the blocks of a client account. The engine gives each block its data; the page draws it.
  const accId = <T,>(id: string): T | null => S.dataOf<unknown>(id) as unknown as T | null;
  const acc = <T,>(b: Block): T | null => accId<T>(b.id);
  const accountBlock = (kind: string): Block | undefined => tabs.flatMap((t) => (t.hidden ? [] : t.blocks)).find((b) => b.kind === kind && !b.hidden);
  const accountTabOf = (kind: string): string | undefined => tabs.find((t) => !t.hidden && t.blocks.some((b) => b.kind === kind && !b.hidden))?.id;
  /** a bar of the chart filters the tree only when both are on the page */
  const chartFilters = $derived(!!accountBlock("people_tree") && !!accountBlock("sentiment_chart"));
  const readingOff = $derived(o?.header.reading === "off");
  const glanceCounts = $derived(
    countsFrom({
      people: accId<PeopleTreeData>("b:people_tree"),
      companies: accId<CompaniesData>("b:companies"),
      opps: accId<OppsData>("b:account_opps"),
      work: accId<WorkData>("b:linked_work"),
    }),
  );
  /** a stakeholder was chosen: the People tab opens on that person (or the person shows where the tree is) */
  function pickPerson(id: string) {
    accountUi.select(id);
    const t = accountTabOf("people_tree");
    if (t) S.setTab(t);
  }
  const openPeople = () => {
    const t = accountTabOf("people_tree");
    if (t) S.setTab(t);
  };
  async function openProject(name: string) {
    if (name !== memory.active) await memory.switchMemory(name);
    if (memory.active === name) ui.go(openingScreen(memory.activeRow?.documents));
  }
  // what the page remembers (chosen person, folds, filters) belongs to the project that is open
  $effect(() => {
    void memory.active;
    untrack(() => accountUi.reset());
  });

  /** an analysis point jumps to the fact it rests on */
  async function jump(id: string) {
    const w = S.where(id);
    if (!w) return;
    S.setTab(w.tab.id);
    await tick();
    const el = document.querySelector<HTMLElement>(`[data-fact="${CSS.escape(id)}"]`);
    if (!el) return;
    el.scrollIntoView({ block: "center", behavior: ui.motionReduced ? "auto" : "smooth" });
    el.focus({ preventScroll: true });
    el.setAttribute("data-flash", "");
    setTimeout(() => el.removeAttribute("data-flash"), 1800);
  }

  function tabKey(e: KeyboardEvent, t: Tab) {
    if (e.altKey && (e.key === "ArrowLeft" || e.key === "ArrowRight") && S.editing) {
      e.preventDefault();
      S.moveTab(t.id, e.key === "ArrowLeft" ? -1 : 1);
      void tick().then(() => document.getElementById(`ovt-${t.id}`)?.focus());
      return;
    }
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
    e.preventDefault();
    const list = tabs;
    const i = list.findIndex((x) => x.id === t.id);
    const j = e.key === "Home" ? 0 : e.key === "End" ? list.length - 1 : (i + (e.key === "ArrowRight" ? 1 : -1) + list.length) % list.length;
    S.setTab(list[j].id);
    void tick().then(() => document.getElementById(`ovt-${list[j].id}`)?.focus());
  }

  function outside(e: PointerEvent) {
    if (!peek.pinned) return;
    const t = e.target as HTMLElement;
    if (!t.closest?.("[data-testid=fact-pop]") && !t.closest?.(".fv")) peek.close(false);
  }

  function submitTab(e: Event) {
    e.preventDefault();
    if (newTab.trim()) S.addTab(newTab.trim());
    newTab = "";
    addingTab = false;
  }
  let dragTab = $state<string | null>(null);

  // cg324: "What you can do here" (put away with Hide this; back from the page's menu) and the panels waiting
  const store = typeof localStorage !== "undefined" ? localStorage : null;
  let stripOff = $state(stripHidden(store));
  function hideStrip(h: boolean) {
    stripOff = h;
    setStripHidden(store, h);
  }
  function strip(a: StripAction) {
    if (a === "page") {
      S.editing = true;
      addingTab = true;
    } else if (a === "change") S.openChange();
    else if (a === "text" || a === "table" || a === "diagram") S.openChooser(a);
  }
  const customTab = $derived(!!tab && !tab.builtin);
  const emptyTab = $derived(!!tab && !tab.blocks.some((b) => !b.hidden));
  $effect(() => {
    panelsStore.start();
  });
  $effect(() => {
    const want = ui.route.param;
    if (want === "panels" && tabs.some((t) => t.id === "panels")) untrack(() => S.setTab("panels"));
  });
  const isPanelBlock = (b: Block) => b.kind === "panel" && b.id.startsWith("b:panel:");
  function seeSettings() {
    ui.go("settings");
  }
  const asOf = (ov: Overview) => `${dayText(ov.header.as_of)}, ${clockText(ov.header.as_of)}`;
</script>

<svelte:window onpointerdown={outside} />

{#snippet drawn(v: { k: string; kind?: unknown; content?: unknown })}
  <div class="p-draw" data-testid="proposal-drawn"><span class="faint">{v.k}:</span>
    {#if v.kind === "text"}<TextView doc={(v.content ?? { blocks: [] }) as TextDoc} />{:else if v.kind === "diagram"}<DiagramView diagram={v.content as Diagram} />{/if}</div>
{/snippet}

{#snippet body(b: Block, t: Tab, ov: Overview)}
  {#if b.kind === "builtin"}
    {#if b.key === "reading"}
      <div class="readoff" role="note" data-testid="reading-off">
        <Icon name="info" size={16} />
        <div>
          <b>The numbers and the summary need Reading switched on.</b>
          <span>Until then this page shows the key documents and the people named on your calls. Nothing is sent anywhere without your say.</span>
        </div>
        <button type="button" class="btn btn--sm" onclick={seeSettings}>Open Reading settings</button>
      </div>
    {:else if b.key === "tiles"}<Tiles tiles={ov.tiles} {building} ongo={(id) => S.setTab(id)} />
    {:else if b.key === "keydocs"}<KeyDocs docs={ov.key_documents} />{#if ov.other_companies?.length}<SetAside companies={ov.other_companies} subject={ov.header.subject} />{/if}{#if ov.left_out?.older_version_only?.length}<OlderVersions versions={ov.left_out.older_version_only} />{/if}{#if ov.read_for_page?.rows?.length}<ReadForPage read={ov.read_for_page} />{/if}
    {:else if b.key === "keydates"}<Timeline dates={ov.key_dates} suggestions={ov.date_suggestions ?? []} reading={ov.header.reading === "off" ? "off" : "on"} />
    {:else if b.key === "newsince"}<NewSince />
    {:else if b.key === "decisions"}<Decisions items={ov.decisions ?? []} />
    {:else if b.key === "ai" && ov.header.sample}
      <p class="faint" data-testid="sample-no-ai">{SAMPLE_NO_AI}</p>
    {:else if b.key === "ai"}
      <div class="cta" data-testid="ai-cta">
        <div><b>AI opportunities and risks</b><span>Written on request from the facts on this page, marked as the app's view. Nothing is written until you ask.</span></div>
        <button type="button" class="btn" disabled={S.analysing} onclick={() => void S.writeAnalysis()}>{#if S.analysing}<span class="spin" aria-hidden="true"></span>Writing…{:else}<Icon name="sparkle" size={14} />Write it{/if}</button>
      </div>
    {:else if b.key === "financials" && (ov.financials || ov.key_measures || ov.financials_note)}{#if !ov.financials && ov.financials_note}<p class="pq" data-testid="financials-note">{ov.financials_note}</p>{/if}{#if ov.financials}{#if ov.financials.passages}<p class="pq" data-testid="from-passages"><strong>{ov.financials.passages.label}.</strong> {ov.financials.passages.note}</p>{/if}<DataTable model={financialsTable(ov.financials)} {building} />{#if ov.financials.pnl?.spine}<PnlSource pnl={ov.financials.pnl} />{/if}{@const oc = otherCostsTable(ov.financials)}{#if oc}<section class="oc" data-testid="other-costs"><h4>{OTHER_COSTS_TITLE}</h4><p class="ocn">{OTHER_COSTS_NOTE}</p><DataTable model={oc} /></section>{/if}{/if}{#if ov.read_for_page?.financials}<FinancialsRead read={ov.read_for_page.financials} />{/if}{#if ov.key_measures}<KeyMeasures km={ov.key_measures} {building} wrong={wr("measures")} onhide={(id, h) => void S.hideMeasure(id, h)} />{/if}
    {:else if b.key === "technology"}<DataTable model={technologyTable(ov.technology)} canOpen={(id) => systemPage(id) !== null} onopen={(id) => (openPage = systemPage(id)?.id ?? null)} wrong={wr("systems")} />{#if ov.technology_closed?.length}<ClosedGroup kind="systems" items={ov.technology_closed} canOpen={(id) => closedSystemPage(id) !== null} onopen={(id) => (openPage = closedSystemPage(id)?.id ?? null)} />{/if}
    {:else if b.key === "locations"}<Locations sites={ov.locations} more={ov.location_more} {building} onexclude={(c, x) => void S.excludeColumn(c, x)} />{#if ov.location_more?.closed?.length}<ClosedGroup kind="sites" items={ov.location_more.closed} />{/if}
    {:else if b.key === "customers"}<DataTable model={customersTable(ov.customers)} {building} wrong={wr("customers")} />
    {:else if b.key === "customer_types"}<DataTable model={customerTypesTable(ov.customer_segments ?? [])} wrong={wr("customer_types")} />
    {:else if b.key === "products"}<DataTable model={productsTable(ov.products)} wrong={wr("products")} />
    {:else if b.key === "people"}<DataTable model={peopleTable(ov.people)} canOpen={(id) => personPage(id) !== null} onopen={(id) => (openPage = personPage(id)?.id ?? null)} wrong={wr("people")} />{#if ov.people_other?.length}<ClosedGroup kind="people" items={ov.people_other} />{/if}
    {:else if b.key === "headcount"}<DataTable model={headcountTable(ov.headcount)} {building} wrong={wr("team")} />
    {:else if b.key === "requests" && ov.requests}<Requests view={ov.requests} />
    {:else if b.key === "week"}<Week />
    {:else if b.key === "vendors"}<DataTable model={vendorsTable(ov.vendors)} {building} wrong={wr("vendors")} canOpen={(id) => vendorPage(id) !== null} onopen={(id) => (openPage = vendorPage(id)?.id ?? null)} />{#if contractRows(pageRows).length}<section class="cpages" data-testid="contract-pages"><h4>Contract documents</h4><ul>{#each contractRows(pageRows) as c (c.id)}<li><button type="button" class="cp" onclick={() => (openPage = c.id)}>{c.title}</button></li>{/each}</ul></section>{/if}
    {/if}
  {:else if b.kind === "account_facts"}
    <AccountFacts data={acc<AccountFactsData>(b)} counts={ov.tiles.length ? undefined : glanceCounts} {readingOff} />
  {:else if b.kind === "account_focus"}
    <AccountFocus data={acc<FocusData>(b)} onopen={(k) => { const id = accountTabOf(k); if (id) S.setTab(id); }} onperson={pickPerson} />
  {:else if b.kind === "sentiment_chart"}
    <SentimentChart data={acc<SentimentChartData>(b)} filterable={chartFilters} onopenpeople={openPeople} />
  {:else if b.kind === "people_tree"}
    <PeopleTree data={acc<PeopleTreeData>(b)} {readingOff} canEdit={true} oncorrect={(f, v) => S.correct(f, v)} onundo={(id) => S.undoCorrection(id)} />
  {:else if b.kind === "companies"}
    <CompaniesTable data={acc<CompaniesData>(b)} {readingOff} onperson={pickPerson} />
  {:else if b.kind === "account_opps"}
    <OppsTable data={acc<OppsData>(b)} {readingOff} />
  {:else if b.kind === "linked_work"}
    <LinkedWork data={acc<WorkData>(b)} canOpen={(n) => projectExists(n, memory.memories)} onopen={(n) => void openProject(n)} />
  {:else if b.kind === "question" && ov.header.sample}
    <p class="faint" data-testid="sample-no-ai">{SAMPLE_NO_AI}</p>
  {:else if b.kind === "question"}
    <QuestionBlock block={b} answer={ov.answers[b.id] ?? null} editing={S.editing} onask={(q, sh) => S.reask(t.id, b.id, q, sh)} />
  {:else if b.kind === "panel"}
    <PanelBlock name={b.panel ?? ""} editing={S.editing} onpoint={(x) => S.editBlock(t.id, b.id, { panel: x })} onTitle={(x) => (panelTitles[b.panel ?? ""] = x)} />
  {:else if b.kind === "text"}
    <TextBlock block={b} />
  {:else if b.kind === "diagram"}
    <DiagramBlock block={b} />
  {:else if b.kind === "note"}
    <NoteBlock block={b} editing={S.editing} onsave={(x) => S.editBlock(t.id, b.id, { text: x })} />
  {:else if b.kind === "analysis"}
    {@const a = ov.analyses.find((x) => x.id === b.analysis)}
    {#if a}
      <AnalysisBlock analysis={a} {labels} onjump={(id) => void jump(id)} onkeep={() => void S.analysisAct(a, "keep")} ondiscard={() => void S.analysisAct(a, "discard")} onsave={(pts) => void S.analysisAct(a, "edit", pts)} />
    {:else}
      <p class="faint">This analysis is no longer saved.</p>
    {/if}
  {/if}
{/snippet}

<div class="ov">
  <div class="page">
    <header class="head">
      <div class="h-text">
        <h1>{o?.header.sample ? SAMPLE_TITLE : o?.header.project ? (o.header.kind === "account" ? o.header.project : projectTitle(o.header.project)) : "Overview"}</h1>
        {#if o?.header.sample}<p class="sample-note" data-testid="sample-note">{o.header.sample_note || SAMPLE_NOTE}</p>{/if}
        {#if o && o.header.state !== "empty" && (o.header.subject || o.header.kind === "deal")}<About subject={o.header.subject} />{/if}
        {#if o && !o.header.sample && o.header.state !== "empty"}<ProjectKind kind={o.header.kind} why={o.header.account_why} />{/if}
        {#if o?.one_line}
          <p class="line" data-testid="one-line">{o.one_line.value}</p>
        {:else if building}
          <p class="line faint">The first overview is being prepared.</p>
        {/if}
        {#if o && o.header.state !== "empty"}<p class="from" data-testid="page-mark">{PAGE_MARK_LINE}</p>{/if}
      </div>
      {#if o && o.header.state !== "empty"}
        <div class="h-side">
          <span class="asof" data-testid="as-of">As of {asOf(o)}</span>
          {#if stripOff}<button type="button" class="btn btn--sm btn--ghost" onclick={() => hideStrip(false)} data-testid="what-show">What you can do here</button>{/if}
          {#if o?.header.change_on}<button type="button" class="btn btn--sm" aria-expanded={S.change.open} onclick={() => (S.change.open ? S.closeChange() : S.openChange())} data-testid="change-page-open"><Icon name="edit" size={13} />{CHANGE_LABEL}</button>{/if}
          <button type="button" class="btn btn--sm" class:btn--primary={S.editing} aria-pressed={S.editing} onclick={() => { S.editing = !S.editing; S.chooser = false; }} data-testid="edit-page"><Icon name={S.editing ? "check" : "edit"} size={13} />{S.editing ? "Done" : "Edit page"}</button>
        </div>
      {/if}
    </header>

    <QuietNote text={S.note} />

    {#if o && carriedLine(o.carried)}
      <p class="carried" data-testid="carried-line">{carriedLine(o.carried)}{#if o.carried?.undo} <button type="button" class="linkish" data-testid="carried-undo" onclick={() => void S.undoCarried()}>Undo</button>{/if}</p>
    {/if}

    {#if o && o.header.state !== "empty" && S.change.open}
      <ChangePage {S} />
    {/if}

    {#if o}<PanelProposals />{/if}

    {#if o && o.proposals.length}
      <section class="props" aria-label="Changes waiting for your approval" data-testid="proposals">
        {#each o.proposals as p (p.id)}
          {@const busy = S.answering.includes(p.id)}
          {@const c = proposalCard(p)}
          {@const shown = c.after !== undefined ? [{ k: "Now", t: c.before ?? "" }, { k: "Proposed", t: c.after }] : (c.lines ?? [])}
          <article class="prop" class:prop--gone={c.gone} data-testid="proposal">
            <p class="p-line" data-testid="proposal-line">{c.headline}</p>
            {#if c.steps && c.steps.length > 1}
              <ol class="p-steps" data-testid="proposal-steps">
                {#each c.steps as st, k (k)}
                  <li data-testid="proposal-step">{st.text}
                    {#if st.after !== undefined}<span class="p-text"><span class="faint">Now:</span> {st.before || "(empty)"}</span><span class="p-text"><span class="faint">Proposed:</span> {st.after}</span>{/if}
                    {#each st.lines ?? [] as v, j (j)}{#if v.kind}{@render drawn(v)}{:else}<span class="p-text"><span class="faint">{v.k}:</span> {v.t || "(empty)"}</span>{/if}{/each}
                  </li>
                {/each}
              </ol>
            {:else if c.steps && c.steps.length === 1}
              {#each (c.steps[0].after !== undefined ? [{ k: "Now", t: c.steps[0].before ?? "" }, { k: "Proposed", t: c.steps[0].after ?? "" }] : []).concat(c.steps[0].lines ?? []) as v, i (i)}
                {#if "kind" in v && v.kind}{@render drawn(v)}{:else}<p class="p-text" data-testid="proposal-text"><span class="faint">{v.k}:</span> {v.t || "(empty)"}</p>{/if}
              {/each}
            {/if}
            {#if shown.length}
              {#each shown as v, i (i)}
                {#if "kind" in v && v.kind}
                  {@render drawn(v)}
                {:else if v.t.length > LONG_TEXT}
                  <details class="p-text" data-testid="proposal-text"><summary>{v.k}: {v.t.slice(0, 80)}&hellip;</summary><p>{v.t}</p></details>
                {:else}
                  <p class="p-text" data-testid="proposal-text"><span class="faint">{v.k}:</span> {v.t || "(empty)"}</p>
                {/if}
              {/each}
            {/if}
            {#if p.summary && p.drafted}<p class="p-why" data-testid="proposal-why"><span class="faint">In the draft's words (not checked by CanonGraph):</span> {p.summary}</p>{:else if p.summary}<p class="p-why" data-testid="proposal-why"><span class="faint">In {p.by}'s words (not checked by CanonGraph):</span> {p.summary}</p>{/if}
            {#if p.held?.length}
              <div class="p-held" data-testid="proposal-held"><span class="faint">CanonGraph could not check this well enough to save it without asking:</span>
                <ul>{#each p.held as h, i (i)}<li>{h}</li>{/each}</ul></div>
            {/if}
            <p class="p-by faint">{p.drafted ? "Drafted from your request" : `Proposed by ${p.by}`}{p.at ? `, ${dateText(p.at.slice(0, 10))}` : ""}. {c.gone ? "This no longer applies: what it points at has gone. You can dismiss it." : "Nothing changes until you approve it."}</p>
            <div class="p-btns">
              {#if !c.gone}<button type="button" class="btn btn--sm btn--primary" disabled={busy} onclick={() => void S.answerProposal(p, "approve")} aria-label="Approve: {c.headline}">Approve</button>{/if}
              <button type="button" class="btn btn--sm btn--ghost" disabled={busy} onclick={() => void S.answerProposal(p, "decline")} aria-label="{c.gone ? 'Dismiss' : 'Decline'}: {c.headline}">{c.gone ? "Dismiss" : "Decline"}</button>
            </div>
          </article>
        {/each}
      </section>
    {/if}

    {#if o?.understanding && (o.understanding.statements.length || o.understanding.questions.length)}
      {@const un = o.understanding}
      <section class="und" aria-label="What we understand so far" data-testid="understanding">
        <h2 class="u-head">What we understand so far</h2>
        <ul class="u-list">
          {#each un.statements as s (s.id)}
            <li class="u-row" data-testid="statement" data-mark={s.mark}>
              <span class="u-mark u-mark--{s.mark}" data-testid="statement-mark">{UNDERSTANDING_MARKS[s.mark]}</span>
              <span class="u-text">{s.text}</span>
              {#if s.earlier}<span class="u-mark" data-testid="statement-earlier">{EARLIER_VERSION_WORDS}</span>{/if}
              {#if (s.mark === "stated" || s.mark === "note") && s.source}
                <span class="u-src faint">{s.source.name}{s.source.where ? `, ${s.source.where}` : ""}: &ldquo;{s.source.quote}&rdquo;
                  {#if s.source.doc_id}<button type="button" class="btn btn--sm btn--ghost" onclick={() => ui.go("library", s.source?.doc_id ?? undefined)} data-testid="statement-open">Open</button>{/if}</span>
              {:else if s.mark === "deduced"}
                <span class="u-src faint">From: {(s.from ?? []).join("; ")}. {s.why}</span>
              {:else}
                <span class="u-src faint">{s.why} To confirm: {s.confirm}</span>
              {/if}
              {#if s.history.length}<details class="u-hist"><summary class="faint">History</summary>{#each s.history as h, i (i)}<p class="faint">{dateText(h.at)}: {h.note}</p>{/each}</details>{/if}
              <button type="button" class="btn btn--sm btn--ghost" onclick={() => void S.notRight(s)} data-testid="statement-notright">Not right</button>
            </li>
          {/each}
        </ul>
        {#if un.questions.length}
          <h3 class="u-sub">Still open</h3>
          <ul class="u-list">{#each un.questions as q (q.id)}<li class="u-row" data-testid="open-question">{q.text}</li>{/each}</ul>
        {/if}
        {#if un.changes.n || un.changes.recent.length}
          <details class="u-changes" data-testid="rereading-changes">
            <summary class="faint" data-testid="rereading-line">{rereadingLine(un.changes)}</summary>
            {#each un.changes.recent as c (c.id)}
              <div class="u-change" class:u-change--undone={c.undone} data-testid="rereading-change">
                <p>{c.summary}</p>
                {#each c.evidence as e, i (i)}{#if e.quote}<p class="faint">{e.name}{e.where ? `, ${e.where}` : ""}: &ldquo;{e.quote}&rdquo;</p>{/if}{/each}
                {#if !c.undone}<button type="button" class="btn btn--sm btn--ghost" onclick={() => void S.undoReread({ change: c.id })} data-testid="rereading-undo">Undo</button>{:else}<span class="faint">Undone</span>{/if}
              </div>
            {/each}
            {#if lastRunWithChanges(un.changes)}<button type="button" class="btn btn--sm" onclick={() => void S.undoReread({ run: lastRunWithChanges(un.changes) ?? "" })} data-testid="rereading-undo-run">Undo this run</button>{/if}
          </details>
        {/if}
      </section>
    {/if}

    {#if S.waiting && !o}
      <Waiting retry={() => S.retryNow()} />
    {:else if S.status === "error" && !o}
      <Empty icon="alert" title="Could not load the overview">{S.error}{#snippet actions()}<button type="button" class="btn btn--sm" onclick={() => void S.load()}>Try again</button>{/snippet}</Empty>
    {:else if !o}
      <div class="sk" aria-hidden="true">{#each [44, 120, 220] as h (h)}<span class="skeleton" style="height:{h}px"></span>{/each}</div>
    {:else if o.header.state === "empty" && o.header.documents}
      <Empty icon="library" title="{o.header.documents.toLocaleString()} {o.header.documents === 1 ? 'document is' : 'documents are'} in this project">None of them reads as a key document yet, so there is no overview to show. It fills in as more are added or read.{#snippet actions()}<button type="button" class="btn btn--primary" onclick={() => ui.go("library")}>Go to Documents</button>{/snippet}</Empty>
    {:else if o.header.state === "empty"}
      <Empty icon="library" title="No documents in this project yet">Add documents and the overview fills in: what the project is, its key numbers, where to look and who is involved.{#snippet actions()}<button type="button" class="btn btn--primary" onclick={() => ui.go("library")}>Go to Documents</button>{/snippet}</Empty>
    {:else}
      {#if building}
        <p class="building" role="status" aria-live="polite" data-testid="building">
          <span class="spin" aria-hidden="true"></span>
          <span><b>Preparing the first overview.</b>{#if o.header.documents && o.header.importing} <span data-testid="arriving">Documents are arriving: {o.header.documents.toLocaleString()} so far.</span>{:else if o.header.documents} <span data-testid="arriving">{o.header.documents.toLocaleString()} {o.header.documents === 1 ? "document is" : "documents are"} in the project.</span>{/if} {#if o.header.progress && o.header.progress.of > 0}{o.header.progress.answered} of {o.header.progress.of} questions answered so far.{:else}Reading the key documents first.{/if} What is known already is shown; the rest fills in on its own.</span>
        </p>
      {/if}

      <NeedsAttention items={attentionItems(o)} only={S.oneSourceOnly} onone={() => S.toggleOneSource()} onjump={(id) => void jump(id)} />

      {#if o.recent_changes?.length}<RecentChanges rows={o.recent_changes} onundo={(id) => void S.undoDirect(id)} />{/if}

      {#if !stripOff && !building && !(customTab && emptyTab && !S.editing)}<WhatYouCanDo changeOn={!!o.header.change_on} onact={strip} onhide={() => hideStrip(true)} />{/if}

      {#if S.editing}
        <div class="editbar" role="region" aria-label="Edit this page" data-testid="editbar">
          <span class="e-t"><Icon name="edit" size={13} />Editing this page</span>
          <span class="sp"></span>
          {#if addingTab}
            <form class="addtab" onsubmit={submitTab}><label class="sr" for="newtab">Name of the new tab</label><input id="newtab" type="text" bind:value={newTab} placeholder="Name of the new tab" /><button type="submit" class="btn btn--sm btn--primary">Add</button><button type="button" class="btn btn--sm btn--ghost" onclick={() => (addingTab = false)}>Cancel</button></form>
          {:else}
            <button type="button" class="btn btn--sm" onclick={() => (addingTab = true)}><Icon name="plus" size={13} />Add a tab</button>
          {/if}
          <button type="button" class="btn btn--sm btn--ghost" disabled={S.isDefault} onclick={() => S.restoreDefault()} data-testid="restore-default"><Icon name="undo" size={13} />Restore the default layout</button>
        </div>
      {/if}

      {#if tabs.length}
        <div class="tabs" role="tablist" aria-label="Overview" data-testid="overview-tabs">
          {#each tabs as t (t.id)}
            {@const on = tab?.id === t.id}
            <button
              type="button"
              role="tab"
              id="ovt-{t.id}"
              class="tab"
              class:on
              class:dim={t.hidden}
              aria-selected={on}
              aria-controls="ovp"
              tabindex={on ? 0 : -1}
              draggable={S.editing}
              onclick={() => S.setTab(t.id)}
              onkeydown={(e) => tabKey(e, t)}
              ondragstart={(e) => { dragTab = t.id; e.dataTransfer?.setData("text/x-overview-tab", t.id); }}
              ondragover={(e) => { if (S.editing && dragTab) e.preventDefault(); }}
              ondrop={(e) => { if (S.editing && dragTab && dragTab !== t.id) { e.preventDefault(); S.placeTab(dragTab, t.id); } dragTab = null; }}
            >{t.title}{#if t.hidden}<span class="hid"> (hidden)</span>{/if}</button>
          {/each}
        </div>

        {#if S.editing && tab}
          <div class="tabtools" role="group" aria-label="This tab" data-testid="tabtools">
            <label class="rn">Tab name<input type="text" bind:value={renameDraft} onchange={() => S.renameTab(tab.id, renameDraft)} /></label>
            <button type="button" class="btn btn--sm btn--ghost" aria-label="Move the tab {tab.title} left" onclick={() => S.moveTab(tab.id, -1)}><Icon name="chevron-left" size={13} />Move left</button>
            <button type="button" class="btn btn--sm btn--ghost" aria-label="Move the tab {tab.title} right" onclick={() => S.moveTab(tab.id, 1)}>Move right<Icon name="chevron-right" size={13} /></button>
            {#if tab.hidden}
              <button type="button" class="btn btn--sm btn--ghost" onclick={() => S.showTab(tab.id)}><Icon name="eye" size={13} />Show this tab</button>
            {:else}
              <button type="button" class="btn btn--sm btn--ghost" onclick={() => S.hideTab(tab.id)}><Icon name="eye-off" size={13} />Hide this tab</button>
            {/if}
            {#if !tab.builtin}<button type="button" class="btn btn--sm btn--ghost" data-testid="remove-tab" onclick={(e) => tabAsk.open(tab.title, "Remove tab", e.currentTarget, tab.id)}><Icon name="trash" size={13} />Remove this tab</button>{/if}
            {#if tabAsk.state}<RemoveAskBar testid="remove-tab-ask" question={RemoveAsk.question("tab", tabAsk.state.what)} verb={tabAsk.state.verb} onconfirm={() => void tabAsk.confirm()} oncancel={() => tabAsk.cancel()} />{/if}
          </div>
        {/if}

        {#if tab}
          <div class="grid" id="ovp" role="tabpanel" aria-labelledby="ovt-{tab.id}" data-testid="tab-panel" data-tab={tab.id}>
            {#each tab.blocks as b, i (b.id)}
              {#if !b.hidden}
                {@const vis = shownBlocks(tab)}
                {@const vi = vis.findIndex((x) => x.id === b.id)}
                <BlockFrame
                  block={b}
                  title={titleOf(b)}
                  mark={markOf(b)}
                  direct={S.directOf(b.id)}
                  onundo={() => { const d = S.directOf(b.id); if (d) void S.undoDirect(d.pid); }}
                  editing={S.editing}
                  first={vi === 0}
                  last={vi === vis.length - 1}
                  removable={b.kind !== "builtin" && (!b.id.startsWith("b:") || isPanelBlock(b))}
                  onmove={(d) => S.moveBlock(tab.id, b.id, d)}
                  onwidth={(w) => S.setWidth(tab.id, b.id, w)}
                  onhide={() => S.hideBlock(tab.id, b.id)}
                  onremove={() => (isPanelBlock(b) ? void panelsStore.remove(b.panel ?? "") : S.removeBlock(tab.id, b.id))}
                  ondrop={(from) => S.placeBlock(tab.id, from, b.id)}
                >
                  {@render body(b, tab, o)}
                </BlockFrame>
              {:else if S.editing}
                <div class="hidblk" data-testid="hidden-block"><span>{titleOf(b)} <span class="faint">(hidden)</span></span><button type="button" class="btn btn--sm btn--ghost" onclick={() => S.showBlock(tab.id, b.id)}><Icon name="eye" size={13} />Show</button></div>
              {/if}
              {#if false}{i}{/if}
            {/each}
            {#if !tab.blocks.some((b) => !b.hidden) && !S.editing}
              {#if customTab}<WhatYouCanDo variant="empty" changeOn={!!o.header.change_on} onact={strip} />{:else}<p class="emptytab faint">Nothing on this tab yet. Choose Edit page, then Add to this page.</p>{/if}
            {/if}
            {#if S.editing}
              {#if S.chooser}
                <AddBlock tabId={tab.id} onclose={() => (S.chooser = false)} />
              {:else}
                <div class="addrow"><button type="button" class="btn" onclick={() => S.openChooser(null)} data-testid="add-block-btn"><Icon name="plus" size={14} />Add to this page</button></div>
              {/if}
            {/if}
          </div>
          <RemovedRows rows={removedFor(o?.removed_rows, tab.id)} onundo={(r) => void S.undoWrong(r)} busy={(r) => S.undoingWrong.includes(r)} />
        {/if}
      {:else}
        <p class="faint">Nothing to show yet.</p>
      {/if}
    {/if}
  </div>
</div>

<Guard label="The fact pop-up" float><FactPop /></Guard>
{#if openPage}<SubjectPage id={openPage} onclose={() => (openPage = null)} onopen={(i) => (openPage = i)} />{/if}

<style>
  .carried { margin: 0 0 8px; font-size: var(--fs-12); color: var(--text-2); }
  .from { margin: 6px 0 0; font-size: var(--fs-12); color: var(--text-2); }
  .linkish { border: 0; background: transparent; padding: 0; font: inherit; color: var(--evidence-text); cursor: pointer; text-decoration: underline; }
  .linkish:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
  .cpages { margin-top: 12px; }
  .cpages h4 { margin: 0 0 6px; font-size: var(--fs-12); color: var(--text-2); }
  .cpages ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; }
  .cp { border: 0; background: transparent; padding: 0; font: inherit; color: var(--evidence-text); cursor: pointer; text-align: left; }
  .cp:hover { text-decoration: underline; }
  .pq { margin: 0 0 8px; font-size: var(--fs-12); color: var(--text-2); }
  .pq strong { color: var(--text-1); font-weight: 600; }
  .oc { margin-top: 16px; }
  .oc h4 { margin: 0 0 2px; font-size: var(--fs-13); font-weight: 600; color: var(--text-1); }
  .ocn { margin: 0 0 8px; font-size: var(--fs-12); color: var(--text-2); }
  .ov { position: absolute; inset: 0; overflow: auto; }
  .page { max-width: 1240px; margin: 0 auto; padding: 28px 36px 72px; display: grid; gap: 18px; align-content: start; min-width: 0; }
  .head { display: flex; justify-content: space-between; align-items: flex-start; gap: 24px; min-width: 0; }
  .h-text { min-width: 0; }
  h1 { margin: 0; font-size: var(--fs-24); font-weight: 600; letter-spacing: -0.02em; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .sample-note { margin: 6px 0 0; font-size: var(--fs-12); color: var(--warn); max-width: 760px; }
  .line { margin: 6px 0 0; font-size: var(--fs-15); line-height: 1.45; color: var(--text-1); max-width: 760px; }
  .h-side { display: flex; align-items: center; gap: 12px; flex: none; }
  .asof { font-size: var(--fs-12); color: var(--text-2); white-space: nowrap; }
  .sk { display: grid; gap: 14px; }
  .props { display: grid; gap: 10px; }
  .prop { display: grid; gap: 6px; padding: 14px 16px; border: 1px solid var(--accent-ring); border-radius: var(--r-panel); background: var(--accent-softer); }
  .p-line { margin: 0; font-size: var(--fs-13); color: var(--text-0); line-height: 1.5; overflow-wrap: anywhere; }
  .p-by { margin: 0; font-size: var(--fs-12); }
  .p-held { margin: 0; font-size: var(--fs-12); color: var(--text-1); }
  .p-held ul { margin: 2px 0 0; padding-left: 18px; display: grid; gap: 2px; }
  .p-why { margin: 0; font-size: var(--fs-12); color: var(--text-1); overflow-wrap: anywhere; }
  .p-text { margin: 0; font-size: var(--fs-12); color: var(--text-0); overflow-wrap: anywhere; white-space: pre-wrap; padding: 6px 8px; border-radius: var(--r-small); background: var(--bg-1); }
  .p-text summary { cursor: pointer; }
  .p-steps { list-style: decimal; margin: 0; padding-left: 20px; display: grid; gap: 6px; font-size: var(--fs-13); color: var(--text-0); }
  .p-steps .p-text { display: block; margin-top: 4px; }
  .prop--gone { border-color: var(--line); background: var(--bg-1); }
  .p-btns { display: flex; gap: 6px; }
  .p-draw { display: grid; gap: 4px; padding: 8px 10px; border-radius: var(--r-small); background: var(--bg-1); font-size: var(--fs-12); min-width: 0; }
  .und { display: grid; gap: 8px; padding: 14px 16px; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); }
  .u-head { margin: 0; font-size: var(--fs-15); font-weight: 600; color: var(--text-0); }
  .u-sub { margin: 4px 0 0; font-size: var(--fs-13); font-weight: 600; }
  .u-list { margin: 0; padding: 0; list-style: none; display: grid; gap: 8px; }
  .u-row { display: flex; flex-wrap: wrap; gap: 6px 10px; align-items: baseline; font-size: var(--fs-13); overflow-wrap: anywhere; }
  .u-mark { font-size: var(--fs-12); font-weight: 600; padding: 1px 8px; border-radius: 999px; border: 1px solid var(--line); }
  .u-mark--stated { border-color: var(--accent-ring); }
  .u-mark--deduced, .u-mark--assumed { font-style: italic; }
  .u-text { color: var(--text-0); }
  .u-src, .u-hist, .u-change p { font-size: var(--fs-12); margin: 2px 0; }
  .u-change { padding: 6px 0; border-top: 1px solid var(--line); }
  .u-change--undone { opacity: 0.6; }
  .building { margin: 0; display: flex; gap: 10px; align-items: center; padding: 10px 14px; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); font-size: var(--fs-13); color: var(--text-1); }
  .building b { color: var(--text-0); font-weight: 600; }
  .editbar { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; padding: 8px 12px; border: 1px dashed var(--accent-ring); border-radius: var(--r-panel); background: var(--accent-softer); }
  .e-t { display: inline-flex; gap: 6px; align-items: center; font-size: var(--fs-13); font-weight: 600; }
  .sp { flex: 1 1 auto; }
  .addtab { display: inline-flex; gap: 6px; align-items: center; }
  input[type="text"] { height: 30px; padding: 0 9px; border: 1px solid var(--line-strong); border-radius: var(--r-control); background: var(--bg-1); color: var(--text-0); font: inherit; font-size: var(--fs-13); }
  .tabs { display: flex; gap: 2px; border-bottom: 1px solid var(--line); overflow-x: auto; }
  .tab { position: relative; flex: none; height: 38px; padding: 0 14px; font-size: var(--fs-13); font-weight: 500; color: var(--text-2); border: 0; border-bottom: 2px solid transparent; margin-bottom: -1px; background: transparent; cursor: pointer; white-space: nowrap; transition: color var(--dur-1) var(--ease), border-color var(--dur-1) var(--ease); }
  .tab:hover { color: var(--text-0); }
  .tab.on { color: var(--text-0); border-bottom-color: var(--accent); font-weight: 600; }
  .tab.dim { font-style: italic; }
  .tab:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: -2px; border-radius: var(--r-small); }
  .hid { font-weight: 400; color: var(--text-2); }
  .tabtools { display: flex; gap: 6px; align-items: end; flex-wrap: wrap; }
  .rn { display: grid; gap: 3px; font-size: var(--fs-12); color: var(--text-1); }
  .grid { container-type: inline-size; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 22px 20px; align-items: start; min-width: 0; }
  .hidblk, .addrow, .emptytab { grid-column: span 2; }
  .hidblk { display: flex; justify-content: space-between; align-items: center; padding: 6px 12px; border: 1px dashed var(--line-strong); border-radius: var(--r-panel); font-size: var(--fs-13); color: var(--text-1); }
  .emptytab { margin: 0; font-size: var(--fs-13); }
  .readoff { display: flex; gap: 12px; align-items: center; padding: 14px 16px; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); font-size: var(--fs-13); color: var(--text-1); }
  .readoff div { display: grid; gap: 2px; flex: 1; min-width: 0; }
  .readoff b { color: var(--text-0); font-weight: 600; }
  .cta { display: flex; gap: 16px; align-items: center; justify-content: space-between; padding: 14px 16px; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); }
  .cta div { display: grid; gap: 2px; font-size: var(--fs-13); color: var(--text-1); min-width: 0; }
  .cta b { color: var(--text-0); font-weight: 600; }
  .spin { flex: none; width: 12px; height: 12px; border-radius: 50%; border: 2px solid var(--line-strong); border-top-color: var(--accent); animation: spin 1.1s linear infinite; }
  @keyframes spin { to { transform: rotate(360deg); } }
  :global([data-reduced-motion="true"]) .spin { animation: none; }
  :global([data-flash]) { outline: 2px solid var(--accent) !important; outline-offset: 3px; border-radius: 4px; }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
</style>
