<script lang="ts">
  import { untrack } from "svelte";
  // The node dossier: glass, floating over the graph. Evidence first — "why do you believe this?"
  // outranks "what is it near?" for someone checking a claim.
  import Icon from "./Icon.svelte";
  import Quote from "./Quote.svelte";
  import TrustBadge from "./TrustBadge.svelte";
  import FactActions from "./FactActions.svelte";
  import PossibleSame from "./PossibleSame.svelte";
  import { facts } from "../lib/api";
  import { bus, EVENTS } from "../lib/bus";
  import { errorMessage } from "../lib/errors";
  import { historyLine, scopeLabel } from "../lib/autopilot";
  import { schemaStore } from "../lib/stores/schema.svelte";
  import { tablesStore } from "../lib/stores/tables.svelte";
  import { insightsStore } from "../lib/stores/insights.svelte";
  import { graph } from "../lib/stores/graph.svelte";
  import { library } from "../lib/stores/library.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { typeColorRef, typeLabel } from "../lib/palette";
  import { docDisplayName, relativeTime } from "../lib/format";
  import type { EntityNeighbor } from "../lib/types";
  import { subjectStore } from "../lib/stores/subject.svelte";
  import { weakLinkOf, weakLinkText } from "../lib/subject";
  import { endedLine } from "../lib/graph/edges";
  import { conflictsShown } from "../lib/features";
  import { asOfPhrase } from "../lib/docdates";

  interface Props {
    id: string;
    onclose: () => void;
    /** 1-based card numbers citing this entity (Ask) */
    citedBy?: number[];
    /** the entity now lives under another id (a merge) — default: select it in the graph */
    onmoved?: (id: string) => void;
  }
  let { id, onclose, citedBy = [], onmoved }: Props = $props();

  // one relationship, removed from the Relations tab (armed first: it is a real delete)
  let relArmed = $state<string | null>(null);
  let relBusy = $state(false);
  async function retractRel(n: EntityNeighbor) {
    const from = n.direction === "out" ? id : n.entity_id;
    const to = n.direction === "out" ? n.entity_id : id;
    relBusy = true;
    try {
      await facts.retractRelationship(n.rel_key, from, to);
      ui.toast("ok", `Removed “${n.rel_key.replace(/_/g, " ")}” ${n.direction === "out" ? "→" : "←"} ${n.name}`);
      relArmed = null;
      bus.emit(EVENTS.GRAPH_CHANGED);
      bus.emit(EVENTS.ACTIVITY_CHANGED);
      void graph.loadDossier(id, true);
    } catch (e) {
      ui.toast("danger", "Could not remove that relationship", errorMessage(e));
    } finally {
      relBusy = false;
    }
  }

  // cg26: a weak link is context ("appears in <subject>'s documents"), never a relationship — it is
  // shown apart from Relations, and removing it retracts nothing.
  const weak = $derived(weakLinkOf(graph.edges, id));
  const isSubject = $derived(!!graph.subject && graph.subject.entity_id === id);
  let weakArmed = $state(false);
  $effect(() => {
    void id;
    weakArmed = false;
  });

  let tab = $state<"evidence" | "relations" | "history">("evidence");
  const node = $derived(graph.node(id));
  const entry = $derived(graph.dossiers[id]);
  const d = $derived(entry?.data ?? null);
  const isDoc = $derived(id.startsWith("doc::"));
  const docId = $derived(isDoc ? id.slice(5) : null);
  const docRow = $derived(docId ? library.docs.find((x) => x.doc_id === docId) : null);

  $effect(() => {
    const target = id;
    const doc = isDoc;
    const missing = !graph.dossiers[target];   // cleared on GRAPH_CHANGED → load again
    // Loads run UNTRACKED: a load that reads and writes its own status inside a tracking effect re-runs
    // itself on every failure — with the engine down that is a tight loop (the 2.3 error sweep froze here).
    untrack(() => {
      if (!doc && missing) void graph.loadDossier(target);
      void insightsStore.load();
    });
  });
  const gap = $derived(insightsStore.gapFor(id));
  const disputes = $derived(insightsStore.contradictionsFor(d?.name ?? node?.label, d?.entity_type ?? node?.type).filter((c) => !c.history));

  const extraKeys = $derived(new Set(d?.undeclared_properties ?? []));
  const propList = $derived(Object.entries(d?.properties ?? (node?.props as Record<string, unknown>) ?? {}).filter(([k]) => k !== "name" && !extraKeys.has(k)));
  const extraList = $derived(Object.entries(d?.properties ?? {}).filter(([k]) => extraKeys.has(k)));
  const trust = $derived(d?.trust ?? node?.trust ?? null);
  const sourceCount = $derived(new Set((d?.evidence ?? []).map((e) => e.doc_id)).size);
  const etype = $derived(node?.type ?? d?.entity_type ?? "entity");

  // cg38: a long value (a dataset's column list, a pasted paragraph) shows its first lines and a
  // "Show all", so one property cannot take the whole panel
  let openProps = $state<Record<string, boolean>>({});
  const toggleProp = (k: string) => (openProps = { ...openProps, [k]: !openProps[k] });
  const isLong = (t: string) => t.length > 240 || t.split("\n").length > 6;
  const busy = (section: "evidence" | "neighbors" | "history") => !!graph.moreBusy[id + section];

  function track(key: string) {
    ui.go("schema");
    void schemaStore.propose("add_property", { type: etype, property: key, property_type: "string" });
  }

  const groups = $derived.by(() => {
    const m = new Map<string, EntityNeighbor[]>();
    for (const n of d?.neighbors ?? []) {
      const k = `${n.rel_key}\u0000${n.direction}`;
      if (!m.has(k)) m.set(k, []);
      m.get(k)!.push(n);
    }
    return [...m].map(([k, list]) => {
      const [rel, dir] = k.split("\u0000");
      return { rel, dir, list };
    });
  });

  const docName = (doc: string) => {
    const r = library.docs.find((x) => x.doc_id === doc);
    return r ? docDisplayName(r) : doc;
  };

  function openAt(doc: string, start?: number | null, end?: number | null) {
    ui.go("library", doc);
    void library.openDetail(doc, start ?? undefined, end ?? undefined);
  }

  function jump(target: string) {
    graph.select(target);
    tab = "evidence";
  }
</script>

<aside class="dossier glass" aria-label="Entity details">
  <header class="head">
    <div class="kind" style:color={typeColorRef(node?.type ?? d?.entity_type ?? "entity")}>
      <span class="swatch"></span>
      <span class="label">{typeLabel(node?.type ?? d?.entity_type ?? "entity")}</span>
      {#if d?.demoted}<span class="chip chip--warn">demoted</span>{/if}
      {#if trust && !isDoc}<TrustBadge {trust} sources={sourceCount || undefined} />{/if}
    </div>
    <button type="button" class="btn btn--ghost btn--sm btn--icon" onclick={onclose} aria-label="Close details"><Icon name="x" size={14} /></button>
  </header>
  <!-- cg38: everything under the header scrolls as ONE column (min-height: 0 down the flex chain). A
       dataset's properties box used to be taller than the window and, with only the tab list
       scrolling, pushed Evidence / Relations / History out of reach. -->
  <div class="pbody">
  <h2 class="name selectable">{d?.name ?? node?.label ?? "…"}</h2>
  {#if citedBy.length}
    <div class="cited">
      Cited by
      {#each citedBy as n}<span class="cite-n mono">{n}</span>{/each}
    </div>
  {/if}

  {#if isDoc}
    <div class="section">
      <p class="muted">A document in this project{docRow?.chunk_count != null ? `, split into ${docRow.chunk_count} passages` : ""}. Its links go to the items it mentions.</p>
      <button type="button" class="btn btn--sm open-doc" onclick={() => docId && openAt(docId)}><Icon name="file" size={13} /> Open in Library</button>
    </div>
  {:else}
    {#if propList.length}
      <dl class="props">
        {#each propList as [k, written] (k)}
          {@const pt = d?.property_trust?.[k]}
          {@const hist = d?.property_history?.[k]}
          {@const byDate = d?.current_by_date && k in d.current_by_date}
          {@const v = byDate ? d!.current_by_date![k] : (hist?.find((h) => h.current)?.value ?? written)}
          {@const curScope = hist?.find((h) => h.current)?.time_scope ?? pt?.time_scope}
          {@const sugg = d?.suggested_history?.[k]}
          <dt class="mono">{k}</dt>
          {@const sv = String(v)}
          {@const long = isLong(sv)}
          <dd class="selectable">
            <span class="pv">
              <span class="ptext" class:clamp={long && !openProps[k]}>{sv}</span>
              {#if long}<button type="button" class="showall" aria-expanded={!!openProps[k]} onclick={() => toggleProp(k)}>{openProps[k] ? "Show less" : "Show all"}</button>{/if}
              {#if curScope}<span class="scope">{scopeLabel(curScope)}</span>{/if}
              {#if pt?.as_of}<span class="asof" title={pt.sources_as_of?.length ? pt.sources_as_of.map((x) => `${x.source ?? docName(x.doc_id)}: ${x.display}`).join("\n") : `The newest source of this value is as of ${pt.as_of.display}`}>{asOfPhrase(pt.as_of)}</span>{/if}
              {#if hist?.find((h) => h.current)?.current_by === "newer_source"}<span class="chip tiny bydate" title={conflictsShown() ? "Sources disagree; the newer document's value is current and the older one is kept as history" : "The newer document's value is current and the older one is kept as history"}>newer source</span>{/if}
              {#if byDate}<span class="chip tiny bydate" title="The dated history makes this the current value; the graph last wrote “{String(written)}” without a date">by date</span>{/if}
              {#if pt?.trust}<TrustBadge trust={pt.trust} sources={pt.independent_sources} compact />{/if}
              {#if conflictsShown() && (pt?.reopened || pt?.contested)}<button type="button" class="chip chip--warn lowc contested" title="Another document disagrees — see Conflicts" onclick={() => ui.go("conflicts")}>contested</button>{/if}
              {#if d?.low_confidence?.[k]}<span class="chip chip--warn lowc">low confidence</span>{/if}
            </span>
            {#if sugg?.length}
              {#if conflictsShown()}
                <button type="button" class="sugg" onclick={() => ui.go("conflicts")} title="A dated finding is held quietly">
                  <Icon name="history" size={11} /> Suggested: {String(sugg[0].value)}{scopeLabel(sugg[0].time_scope) ? ` ${scopeLabel(sugg[0].time_scope)}` : ""} — held quietly
                </button>
              {/if}
            {/if}
            {#if hist?.length}
              <details class="hwrap">
                <summary class="hline mono">{historyLine(hist)}</summary>
                <ol class="timeline" aria-label="{k} over time">
                  {#each hist as h, i (i)}
                    <li class:cur={h.current}>
                      <span class="tdot"></span>
                      <span class="tb2">
                        <span class="tv">{String(h.value)}</span>
                        <span class="ts">{scopeLabel(h.time_scope) || (h.current ? "now" : "earlier")}{#if h.as_of} · {asOfPhrase(h.as_of)}{/if}{#if h.current} · <span class="now">current</span>{/if}</span>
                      </span>
                    </li>
                  {/each}
                </ol>
              </details>
            {/if}
          </dd>
        {/each}
      </dl>
    {/if}
    {#if (node?.type ?? d?.entity_type) === "dataset" && (node?.props?.sql_table ?? d?.properties?.sql_table)}
      <div class="section ds">
        <p class="muted">A table extracted from {String(node?.props?.source_document ?? d?.properties?.source_document ?? "a document")} — {String(node?.props?.row_count ?? d?.properties?.row_count ?? "?")} rows, every cell cited.</p>
        <button type="button" class="btn btn--sm btn--primary" onclick={() => void tablesStore.show(String(node?.props?.sql_table ?? d?.properties?.sql_table))}><Icon name="table" size={13} /> Open table</button>
      </div>
    {/if}
    {#if disputes.length || gap?.missing?.length}
      <div class="insights">
        {#each disputes as c, ki (c.property + "#" + ki)}
          <div class="ins ins--dispute">
            <Icon name="split" size={12} />
            <span><b>{c.property.replace(/_/g, " ")}</b> differs across documents: {c.values.map((v) => String(v.value)).join(" · ")}{c.reason ? ` — ${c.reason}` : ""}</span>
          </div>
        {/each}
        {#if gap}
          {#each gap.missing.slice(0, 3) as m, ki (m.kind + m.attribute + "#" + ki)}
            <div class="ins ins--gap" title={m.evidence}>
              <Icon name="search" size={12} />
              <span>No <b>{m.attribute.replace(/_/g, " ")}</b> yet — {m.peers_with} of {m.peers_total} similar {typeLabel(etype).toLowerCase()}s have one</span>
            </div>
          {/each}
        {/if}
      </div>
    {/if}
    {#if extraList.length}
      <div class="extra">
        <div class="extra-h"><span class="label">Extra details</span></div>
        <p class="extra-note faint">Found in the documents but not tracked on every {typeLabel(etype).toLowerCase()} yet.</p>
        <dl>
          {#each extraList as [k, v] (k)}
            <dt class="mono">{k}</dt>
            <dd class="selectable"><span class="ptext" class:clamp={isLong(String(v)) && !openProps["x:" + k]}>{String(v)}</span>{#if isLong(String(v))}<button type="button" class="showall" aria-expanded={!!openProps["x:" + k]} onclick={() => toggleProp("x:" + k)}>{openProps["x:" + k] ? "Show less" : "Show all"}</button>{/if}<button type="button" class="btn btn--sm btn--ghost track" title="Track “{k}” on every {typeLabel(etype).toLowerCase()} — previewed first" onclick={() => track(k)}><Icon name="plus" size={11} /> Track</button></dd>
          {/each}
        </dl>
      </div>
    {/if}

    {#if weak}
      <div class="weak" data-testid="weak-link">
        <span class="wl" aria-hidden="true"></span>
        <div class="wt">
          <span><b>{weakLinkText(graph.subject?.name)}</b>{#if weak.documents}{" · "}{weak.documents} document{weak.documents === 1 ? "" : "s"}{/if}</span>
          <span class="faint">Not a fact — no relationship to it has been found yet. Drawn dashed.</span>
        </div>
        {#if weakArmed}
          <button type="button" class="btn btn--sm btn--danger" disabled={subjectStore.busy} onclick={() => void subjectStore.removeLink(id, d?.name ?? node?.label).then(() => (weakArmed = false))}>Remove</button>
          <button type="button" class="btn btn--sm btn--ghost" onclick={() => (weakArmed = false)}>Keep</button>
        {:else}
          <button type="button" class="btn btn--sm btn--ghost" title="Stop drawing this link — no fact changes" onclick={() => (weakArmed = true)}>Remove this link</button>
        {/if}
      </div>
    {:else if isSubject && graph.weakCount}
      <div class="weak">
        <span class="wl" aria-hidden="true"></span>
        <div class="wt">
          <span><b>What this project is about.</b> {graph.weakCount} thing{graph.weakCount === 1 ? "" : "s"} {graph.weakCount === 1 ? "appears" : "appear"} in its documents with no relationship found yet — the dashed lines.</span>
        </div>
      </div>
    {/if}

    <PossibleSame {id} />

    <div class="tabs" role="tablist">
      <button type="button" role="tab" aria-selected={tab === "evidence"} class:on={tab === "evidence"} onclick={() => (tab = "evidence")}>
        Evidence {#if d}<span class="n mono">{d.evidence_total ?? d.evidence?.length ?? 0}</span>{/if}
      </button>
      <button type="button" role="tab" aria-selected={tab === "relations"} class:on={tab === "relations"} onclick={() => (tab = "relations")}>
        Relations {#if d}<span class="n mono">{d.neighbors_total ?? d.neighbors.length}</span>{/if}
      </button>
      <button type="button" role="tab" aria-selected={tab === "history"} class:on={tab === "history"} onclick={() => (tab = "history")}>
        History
      </button>
    </div>

    <div class="scroll">
      {#if !entry || (entry.status === "loading" && !d)}
        <div class="sk">
          <span class="skeleton" style="height:64px"></span>
          <span class="skeleton" style="height:64px"></span>
        </div>
      {:else if entry.status === "error" && !d}
        <p class="state-err">Could not reach the engine for this entity's sources — {entry.error}</p>
      {:else if d && tab === "evidence"}
        {#if d.evidence?.length}
          <ul class="evidence">
            {#each d.evidence as ev, i (ev.evidence_id ?? i)}
              <li>
                {#if typeof ev.char_start === "number" && typeof ev.char_end === "number"}
                  <Quote docId={ev.doc_id} start={ev.char_start} end={ev.char_end} compact />
                {/if}
                <button type="button" class="src" onclick={() => openAt(ev.doc_id, ev.char_start, ev.char_end)}>
                  <Icon name="file" size={12} />
                  <span class="truncate">{docName(ev.doc_id)}</span>
                  {#if ev.as_of}<span class="asof" title="The source document is as of {ev.as_of.display}">{asOfPhrase(ev.as_of)}</span>{/if}
                  {#if ev.older}<span class="chip chip--warn tiny" title={ev.older}>older</span>{/if}
                  {#if typeof ev.char_start === "number"}<span class="mono span">@{ev.char_start}</span>{/if}
                  <Icon name="arrow-right" size={12} />
                </button>
              </li>
            {/each}
          </ul>
          {#if d.evidence_truncated}
            <button type="button" class="btn btn--sm btn--ghost more" disabled={busy("evidence")} onclick={() => void graph.loadDossierMore(id, "evidence")}>{busy("evidence") ? "Loading…" : `Show more (${d.evidence.length} of ${d.evidence_total ?? "?"})`}</button>
          {/if}
        {:else}
          <p class="plain">No document backs this — it was asserted directly, not extracted from a source.</p>
          {#if d.documents?.length}
            <div class="label mentioned">Mentioned in</div>
            {#each d.documents as doc, ki (doc.doc_id + "#" + ki)}
              <button type="button" class="src" onclick={() => openAt(doc.doc_id)}>
                <Icon name="file" size={12} /><span class="truncate">{docName(doc.doc_id)}</span>{#if doc.as_of}<span class="asof">{asOfPhrase(doc.as_of)}</span>{/if}{#if doc.older}<span class="chip chip--warn tiny" title={doc.older}>older</span>{/if}<Icon name="arrow-right" size={12} />
              </button>
            {/each}
          {/if}
        {/if}
      {:else if d && tab === "relations"}
        {#if groups.length}
          {#each groups as grp (grp.rel + grp.dir)}
            <div class="rel-group">
              <div class="label rel-head">{grp.dir === "out" ? "" : "← "}{grp.rel.replace(/_/g, " ")}{grp.dir === "out" ? " →" : ""} <span class="n mono">{grp.list.length}</span></div>
              {#each grp.list as n, ki (n.entity_id + grp.rel + "#" + ki)}
                {@const rk = `${grp.rel}|${grp.dir}|${n.entity_id}`}
                <div class="rel-row">
                  <button type="button" class="rel" class:ended={!!n.ended} onclick={() => jump(n.entity_id)} title={n.ended ? `History — this relationship has ended (${endedLine(n.ended)})` : undefined}>
                    <span class="dot" style:color={typeColorRef(n.entity_type ?? "entity")}></span>
                    <span class="truncate">{n.name}</span>
                    {#if n.ended}<span class="chip tiny ended-chip">{endedLine(n.ended)}</span>{/if}
                    <span class="rel-type">{typeLabel(n.entity_type ?? "")}</span>
                  </button>
                  <button type="button" class="btn btn--ghost btn--sm rel-x" title="Show where this link comes from" aria-label="Show the source of the relationship to {n.name}" onclick={() => void graph.openEdge({ kind: "rel", rel: n.rel_key, from: n.direction === "out" ? id : n.entity_id, to: n.direction === "out" ? n.entity_id : id })}>Source</button>
                  {#if relArmed === rk}
                    <button type="button" class="btn btn--danger btn--sm rel-x" disabled={relBusy} onclick={() => retractRel(n)}>{relBusy ? "…" : "Remove"}</button>
                    <button type="button" class="btn btn--ghost btn--sm rel-x" onclick={() => (relArmed = null)} aria-label="Keep this relationship"><Icon name="x" size={12} /></button>
                  {:else}
                    <button type="button" class="btn btn--ghost btn--sm btn--icon rel-x" title="Remove this relationship (cannot be undone)" aria-label="Remove the relationship to {n.name}" onclick={() => (relArmed = rk)}><Icon name="trash" size={12} /></button>
                  {/if}
                </div>
              {/each}
            </div>
          {/each}
          {#if d.neighbors_truncated}
            <p class="plain">Showing {d.neighbors.length} of {d.neighbors_total}.</p>
            <button type="button" class="btn btn--sm btn--ghost more" disabled={busy("neighbors")} onclick={() => void graph.loadDossierMore(id, "neighbors")}>{busy("neighbors") ? "Loading…" : "Show more"}</button>
          {/if}
        {:else}
          <p class="plain">No relationships yet.</p>
        {/if}
      {:else if d && tab === "history"}
        {#if d.history?.length}
          <ol class="history">
            {#each [...d.history].reverse() as h (h.event_id)}
              <li class:current={!h.superseded_at}>
                <div class="h-when mono">{relativeTime(h.observed_at ?? h.ts)} · event {h.event_id}{#if typeof h.confidence === "number"} · conf {h.confidence.toFixed(2)}{/if}</div>
                <div class="h-props">
                  {#each Object.entries(h.properties ?? {}).filter(([k]) => k !== "name") as [k, v] (k)}
                    <span class="h-kv"><span class="mono">{k}</span> {String(v)}</span>
                  {:else}
                    <span class="faint">created</span>
                  {/each}
                </div>
              </li>
            {/each}
          </ol>
          {#if d.history_total && d.history.length < d.history_total}
            <button type="button" class="btn btn--sm btn--ghost more" disabled={busy("history")} onclick={() => void graph.loadDossierMore(id, "history")}>{busy("history") ? "Loading…" : `Show older (${d.history.length} of ${d.history_total})`}</button>
          {/if}
        {:else}
          <p class="plain">No recorded history.</p>
        {/if}
      {/if}
    </div>

  {/if}
  </div>
  {#if !isDoc && d}
    <FactActions {id} name={d.name ?? node?.label ?? id} type={etype} ongone={onclose} onmoved={(to) => (onmoved ? onmoved(to) : graph.select(to))} />
  {/if}
</aside>

<style>
  .dossier {
    /* reading surface: near-opaque, so canvas labels never show through the evidence text */
    background: var(--bg-glass-strong);
    position: absolute;
    top: 12px;
    right: 12px;
    bottom: 12px;
    width: 368px;
    display: flex;
    flex-direction: column;
    z-index: 20;
    padding: 14px 0 0;
    animation: slide-in var(--dur-3) var(--ease);
  }
  @keyframes slide-in {
    from {
      opacity: 0;
      transform: translateX(14px);
    }
  }
  .head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 0 10px 0 18px;
  }
  .kind {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .kind .label {
    color: inherit;
  }
  .swatch {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: currentColor;
    box-shadow: 0 0 10px currentColor;
  }
  .name {
    padding: 6px 18px 0;
    font-size: var(--fs-18);
    font-weight: 600;
    letter-spacing: -0.01em;
    line-height: 1.3;
  }
  .cited {
    display: flex;
    align-items: center;
    gap: 5px;
    padding: 8px 18px 0;
    font-size: var(--fs-12);
    color: var(--text-2);
  }
  .cite-n {
    min-width: 18px;
    height: 18px;
    padding: 0 5px;
    display: inline-grid;
    place-items: center;
    font-size: 10.5px;
    color: var(--evidence);
    background: var(--evidence-soft);
    border-radius: calc(5px * var(--radius-scale));
  }
  .section {
    padding: 14px 18px;
  }
  .open-doc {
    margin-top: 12px;
  }
  .props {
    display: grid;
    grid-template-columns: max-content 1fr;
    gap: 6px 14px;
    margin: 14px 18px 0;
    padding: 12px 14px;
    background: var(--bg-1);
    border: 1px solid var(--line);
    border-radius: var(--r-control);
  }
  dt {
    font-size: var(--fs-11);
    color: var(--text-2);
    padding-top: 1px;
  }
  dd {
    margin: 0;
    font-size: var(--fs-13);
    color: var(--text-0);
    word-break: break-word;
  }
  .pv {
    display: inline-flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
  }
  .scope {
    font-size: var(--fs-11);
    color: var(--text-2);
  }
  .contested {
    cursor: pointer;
    font: inherit;
  }
  .timeline {
    list-style: none;
    margin: 8px 0 2px;
    padding: 0 0 0 2px;
    display: grid;
    gap: 0;
  }
  .bydate {
    height: 18px;
    font-size: 10.5px;
    color: var(--info);
    background: var(--info-soft);
    border-color: transparent;
  }
  .sugg {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    margin-top: 6px;
    padding: 0;
    border: 0;
    background: none;
    color: var(--info);
    font: inherit;
    font-size: var(--fs-11);
    cursor: pointer;
  }
  .hwrap summary {
    cursor: pointer;
    list-style: none;
  }
  .hwrap summary::-webkit-details-marker {
    display: none;
  }
  .hwrap summary::after {
    content: " ▸";
    color: var(--text-3);
  }
  .hwrap[open] summary::after {
    content: " ▾";
  }
  .tb2 {
    display: grid;
    gap: 1px;
    min-width: 0;
  }
  .timeline li {
    display: grid;
    grid-template-columns: 12px minmax(0, 1fr);
    align-items: start;
    gap: 8px;
    position: relative;
    padding: 3px 0;
    font-size: var(--fs-12);
    color: var(--text-2);
  }
  .timeline li + li::before {
    content: "";
    position: absolute;
    left: 5px;
    top: -8px;
    height: 14px;
    border-left: 1px solid var(--line-strong);
  }
  .tdot {
    margin-top: 5px;
    width: 7px;
    height: 7px;
    border-radius: 50%;
    border: 1.3px solid var(--text-3);
    margin-left: 2px;
  }
  .timeline li.cur .tdot {
    background: var(--accent);
    border-color: var(--accent);
  }
  .tv {
    color: var(--text-1);
  }
  .timeline li.cur .tv {
    color: var(--text-0);
    font-weight: 500;
  }
  .timeline li:not(.cur) .tv {
    text-decoration: line-through;
    text-decoration-color: var(--text-3);
  }
  .ts {
    font-size: var(--fs-11);
    white-space: nowrap;
  }
  .hline {
    margin-top: 6px;
    font-size: var(--fs-11);
    color: var(--accent);
    letter-spacing: 0.02em;
  }
  .now {
    font-size: 10px;
    color: var(--accent);
    font-family: var(--font-mono);
    text-transform: uppercase;
    letter-spacing: 0.06em;
  }
  .insights {
    margin: 10px 18px 0;
    display: grid;
    gap: 6px;
  }
  .ins {
    display: flex;
    gap: 8px;
    align-items: flex-start;
    font-size: var(--fs-12);
    line-height: 1.45;
    padding: 8px 10px;
    border-radius: calc(8px * var(--radius-scale));
  }
  .ins :global(svg) {
    margin-top: 2px;
    flex: none;
  }
  .ins--dispute {
    color: var(--danger);
    background: var(--danger-soft);
  }
  .ins--dispute span,
  .ins--gap span {
    color: var(--text-1);
  }
  .ins--gap {
    color: var(--warn);
    background: var(--warn-soft);
  }
  .ds {
    display: grid;
    gap: 8px;
    justify-items: start;
  }
  .extra {
    margin: 10px 18px 0;
    padding: 10px 14px;
    border: 1px dashed var(--line-strong);
    border-radius: var(--r-control);
  }
  .extra-h {
    display: flex;
  }
  .extra-note {
    margin: 2px 0 8px;
    font-size: var(--fs-11);
    line-height: 1.45;
  }
  .extra dl {
    display: grid;
    grid-template-columns: max-content 1fr;
    gap: 4px 14px;
    margin: 0;
  }
  .extra dd {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    color: var(--text-1);
  }
  .track {
    opacity: 0.8;
  }
  .lowc {
    margin-left: 6px;
    height: 18px;
    font-size: 10.5px;
  }
  .tabs {
    display: flex;
    gap: 2px;
    margin: 14px 18px 0;
    border-bottom: 1px solid var(--line);
  }
  .tabs button {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 8px 10px;
    font-size: var(--fs-12);
    font-weight: 500;
    color: var(--text-2);
    border-bottom: 1.5px solid transparent;
    margin-bottom: -1px;
  }
  .tabs button.on {
    color: var(--text-0);
    border-bottom-color: var(--accent);
  }
  .n {
    font-size: 10.5px;
    color: var(--text-2);
  }
  /* cg38: the whole body under the header is the one scroller — `min-height: 0` is what lets a
     flex child shrink below its content so `overflow` can bite */
  .pbody {
    flex: 1 1 auto;
    min-height: 0;
    overflow-y: auto;
    overflow-x: hidden;
    overscroll-behavior: contain;
  }
  .scroll {
    padding: 14px 18px 18px;
  }
  .ptext.clamp {
    display: -webkit-box;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 6;
    line-clamp: 6;
    overflow: hidden;
  }
  .showall {
    border: 0;
    background: none;
    padding: 0;
    color: var(--info);
    font: inherit;
    font-size: var(--fs-11);
    cursor: pointer;
  }
  .more {
    margin-top: 10px;
  }
  .sk {
    display: grid;
    gap: 10px;
  }
  .evidence {
    display: grid;
    gap: 14px;
  }
  .src {
    display: flex;
    align-items: center;
    gap: 6px;
    width: 100%;
    margin-top: 6px;
    padding: 4px 6px;
    border-radius: calc(6px * var(--radius-scale));
    font-size: var(--fs-12);
    color: var(--text-1);
    text-align: left;
  }
  .src:hover {
    background: var(--bg-3);
    color: var(--text-0);
  }
  .src .truncate {
    flex: 1;
  }
  .span {
    font-size: 10.5px;
    color: var(--text-2);
  }
  .plain,
  .state-err {
    color: var(--text-1);
    line-height: 1.6;
  }
  .state-err {
    color: var(--warn);
  }
  .mentioned {
    margin: 14px 0 4px;
  }
  .rel-group + .rel-group {
    margin-top: 14px;
  }
  .rel-head {
    margin-bottom: 4px;
  }
  .rel {
    display: flex;
    align-items: center;
    gap: 9px;
    width: 100%;
    padding: 6px 8px;
    border-radius: calc(7px * var(--radius-scale));
    text-align: left;
  }
  .rel:hover {
    background: var(--bg-3);
  }
  .rel .truncate {
    flex: 1;
  }
  .rel .dot {
    width: 7px;
    height: 7px;
  }
  .rel-type {
    font-size: var(--fs-11);
    color: var(--text-2);
  }
  .rel.ended .truncate {
    color: var(--text-2);
  }
  .ended-chip {
    height: 18px;
    font-size: 10.5px;
    color: var(--text-2);
    background: var(--bg-3);
    border-color: transparent;
  }
  .asof {
    font-size: var(--fs-11);
    color: var(--text-2);
    white-space: nowrap;
  }
  .history {
    list-style: none;
    padding: 0;
    margin: 0;
    border-left: 1px solid var(--line-strong);
  }
  .history li {
    position: relative;
    padding: 0 0 14px 14px;
  }
  .history li::before {
    content: "";
    position: absolute;
    left: -4px;
    top: 5px;
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--bg-4);
    border: 1px solid var(--line-strong);
  }
  .history li.current::before {
    background: var(--accent);
    border-color: var(--accent);
    box-shadow: 0 0 8px var(--accent);
  }
  .h-when {
    font-size: var(--fs-11);
    color: var(--text-2);
  }
  .h-props {
    display: flex;
    flex-wrap: wrap;
    gap: 4px 10px;
    margin-top: 3px;
  }
  .h-kv {
    font-size: var(--fs-12);
    color: var(--text-1);
  }
  .h-kv .mono {
    color: var(--text-2);
    font-size: var(--fs-11);
  }
  .rel-row {
    display: flex;
    align-items: center;
    gap: 2px;
  }
  .rel-row .rel {
    flex: 1;
    min-width: 0;
  }
  .rel-row .rel-x {
    flex: none;
    opacity: 0.55;
  }
  .rel-row:hover .rel-x,
  .rel-row .rel-x:focus-visible,
  .rel-row .btn--danger {
    opacity: 1;
  }
  .weak {
    display: flex;
    align-items: center;
    gap: 10px;
    margin: 12px 18px 0;
    padding: 8px 10px;
    border-radius: calc(8px * var(--radius-scale));
    border: 1px dashed var(--line-strong);
    font-size: var(--fs-12);
    color: var(--text-1);
  }
  .weak .wl {
    width: 18px;
    flex: none;
    border-top: 1.5px dashed var(--graph-edge-hover);
  }
  .weak .wt {
    display: grid;
    gap: 2px;
    flex: 1;
    min-width: 0;
    line-height: 1.4;
  }
  .weak b {
    font-weight: 600;
    color: var(--text-0);
  }
</style>
