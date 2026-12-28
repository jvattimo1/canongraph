// Graph: the viewdata snapshot, its filters, the selection, and dossiers. The WebGL renderer
// (components/GraphCanvas.svelte) reads from here; nothing about rendering lives in the store.

import { conflictsShown } from "../features";
import { api } from "../api";
import { clearPoll, pollTimeout } from "../visibleTimer";
import { bus, EVENTS } from "../bus";
import { quiet, windowFor } from "../quiet";
import { ui } from "./ui.svelte";
import { errorMessage, isAborted } from "../errors";
import { screenSignal } from "../scope";
import { failureOf, isUpdating, NOTE_STILL, NOTE_UPDATING, QuietRetry } from "../calm";
import { retryDelayMs, type BuildingInfo } from "../graphPrep";
import { buildAdjacency, degreeMap, type Adjacency } from "../graph/focus";
import { factEdges, isWeakEdge } from "../subject";
import { edgeKey, type EdgeRef } from "../graph/inspect";
import type { EdgeInspect, EntityDossier, ViewData, ViewEdge, ViewNode } from "../types";

type Load = "idle" | "loading" | "preparing" | "loaded" | "error";

export interface GraphFilters {
  hiddenTypes: string[];
  hideIsolated: boolean;
  /** 2.1: hide facts that are only tentative (usable, not yet corroborated) */
  hideTentative?: boolean;
  minDegree: number;
  /** 2.3: show only entities with an open conflict (and what they connect to directly) */
  conflictIds?: string[] | null;
}

/** PURE. The nodes and edges that survive the filters. Degree is measured on the FULL graph so a
 * slider does not reshuffle which nodes count as hubs while it moves. */
export function applyFilters(
  nodes: ViewNode[],
  edges: ViewEdge[],
  degree: Map<string, number>,
  f: GraphFilters,
): { nodes: ViewNode[]; edges: ViewEdge[] } {
  const hidden = new Set(f.hiddenTypes);
  const keep = new Set<string>();
  const out: ViewNode[] = [];
  for (const n of nodes) {
    const d = degree.get(n.id) ?? 0;
    if (hidden.has(n.type)) continue;
    if (f.hideIsolated && d === 0) continue;
    if (d < f.minDegree) continue;
    if (f.hideTentative && n.trust === "tentative") continue;
    keep.add(n.id);
    out.push(n);
  }
  let kept = out;
  if (f.conflictIds) {
    const hot = new Set(f.conflictIds);
    const near = new Set(hot);
    for (const e of edges) {
      if (isWeakEdge(e)) continue; // "appears in the subject's documents" is not a neighbour
      if (hot.has(e.from)) near.add(e.to);
      if (hot.has(e.to)) near.add(e.from);
    }
    kept = out.filter((n) => near.has(n.id));
    keep.clear();
    for (const n of kept) keep.add(n.id);
  }
  return { nodes: kept, edges: edges.filter((e) => keep.has(e.from) && keep.has(e.to) && !(f.hideTentative && e.trust === "tentative")) };
}

/** PURE. 2.7: the HUD's relation count is CURRENT relations; ended ones are counted apart. */
export function relationCounts(c: { relationships: number; ended?: number } | null | undefined): { current: number; ended: number } | null {
  if (!c) return null;
  const ended = Math.max(0, Math.min(c.relationships, c.ended ?? 0));
  return { current: c.relationships - ended, ended };
}

const PAGE = 1500;

export class GraphStore {
  data = $state<ViewData | null>(null);
  status = $state<Load>("idle");
  /** cg151: busy and nothing to draw yet — calm waiting state; `note`: quiet line over the last known graph */
  waiting = $state(false);
  note = $state<string | null>(null);
  private calmRetry = new QuietRetry(() => this.load(true));
  /** cg43: while the engine builds the graph for the first time — what it is doing, so far */
  building = $state<BuildingInfo | null>(null);
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  error = $state<string | null>(null);
  stale = $state(false);
  /** bumps whenever `data` is replaced — the canvas rebuilds on it */
  version = $state(0);
  // W1: documents are drawn by default — they are how everything connects. The engine's density
  // cap keeps each entity's strongest document links (the rest are folded into `more_docs`), so a
  // large memory stays readable; "Show documents" turns them off.
  filters = $state<GraphFilters>({ hiddenTypes: [], hideIsolated: false, minDegree: 0 });
  /** W2: the link whose source is open in the inspector, and what the engine said about it */
  inspector = $state<{ ref: EdgeRef; status: Load; data: EdgeInspect | null; error: string | null } | null>(null);
  selected = $state<string | null>(null);
  hovered = $state<string | null>(null);
  /** entity ids pushed in from elsewhere (Ask's mentions) — lit with their 1-hop neighbourhood */
  spotlight = $state<string[] | null>(null);
  dossiers = $state<Record<string, { status: Load; data: EntityDossier | null; error: string | null }>>({});
  /** `id+section` → a "load more" request is in flight */
  moreBusy = $state<Record<string, boolean>>({});
  layoutState = $state<"idle" | "running" | "settled">("idle");

  private adj: Adjacency = new Map();
  private deg: Map<string, number> = new Map();

  get nodes(): ViewNode[] {
    return this.data?.graph?.nodes ?? [];
  }

  get edges(): ViewEdge[] {
    const all = this.data?.graph?.edges ?? [];
    // a link Claude found reading two documents where they "disagree on a figure" is Conflicts: not drawn while it is off
    return conflictsShown() ? all : all.filter((e) => !(e.kind === "read" && e.rel === "conflict"));
  }

  /** cg26: the confirmed subject, when the engine drew weak links to it */
  get subject(): { entity_id: string; name: string } | null {
    return this.data?.graph?.subject ?? null;
  }

  /** cg26: the weak links in this snapshot (never counted as relationships) */
  get weakCount(): number {
    let n = 0;
    for (const e of this.edges) if (isWeakEdge(e)) n++;
    return n;
  }

  /** 2.7: ended relationships (history) in this snapshot — never counted as current relations */
  get endedCount(): number {
    let n = 0;
    for (const e of this.edges) if (e.kind === "rel" && e.ended) n++;
    return n;
  }

  /** 2.7: whole-memory relations split into current and ended (history). An older engine sends no
   * `ended` count: everything is current, as before. */
  get relationCounts(): { current: number; ended: number } | null {
    return relationCounts(this.counts);
  }

  get adjacency(): Adjacency {
    return this.adj;
  }

  get degree(): Map<string, number> {
    return this.deg;
  }

  /** whole-memory counts from the engine (Phase 3a), independent of paging and filters */
  get counts() {
    return this.data?.graph?.counts ?? null;
  }

  get typeCounts(): { type: string; count: number }[] {
    const c = new Map<string, number>();
    if (this.counts?.by_type) for (const [t, n] of Object.entries(this.counts.by_type)) c.set(t, n);
    else for (const n of this.nodes) c.set(n.type, (c.get(n.type) ?? 0) + 1);
    return [...c].map(([type, count]) => ({ type, count })).sort((a, b) => (a.type === "document" ? 1 : b.type === "document" ? -1 : b.count - a.count));
  }

  get entityCount(): number {
    return this.nodes.filter((n) => n.type !== "document").length;
  }

  node(id: string | null): ViewNode | null {
    if (!id) return null;
    return this.nodes.find((n) => n.id === id) ?? null;
  }

  loadingMore = $state(false);
  private filterTimer: ReturnType<typeof setTimeout> | null = null;

  /** The server-side query for the current filters: included types, min degree, a page limit. */
  private query(offset = 0) {
    const all = Object.keys(this.counts?.by_type ?? {});
    const hidden = new Set(this.filters.hiddenTypes);
    const types = all.length && hidden.size ? all.filter((t) => !hidden.has(t)) : undefined;
    const minDegree = Math.max(this.filters.minDegree, this.filters.hideIsolated ? 1 : 0);
    return { types, minDegree, limit: PAGE, offset };
  }

  /** Filters changed: hide instantly on the client, then ask the engine for the matching page. */
  refilter() {
    if (this.filterTimer) clearTimeout(this.filterTimer);
    this.filterTimer = setTimeout(() => void this.load(true), 250);
  }

  /** s2: bumped on a project switch; a read that began before it is dropped */
  private sw = 0;

  async loadMore() {
    if (this.loadingMore || !this.data?.graph?.truncated) return;
    this.loadingMore = true;
    const sw = this.sw;
    try {
      const d = await api.viewdata(this.query(this.nodes.length));
      // a switch may have landed meanwhile (the data is gone or is the new project's): nothing to add to
      if (sw !== this.sw || !this.data) return;
      const g = this.data.graph;
      const have = new Set(g.nodes.map((n) => n.id));
      const nodes = [...g.nodes, ...(d.graph?.nodes ?? []).filter((n) => !have.has(n.id))];
      const ekey = (e: ViewEdge) => `${e.from}|${e.to}|${e.rel}`;
      const eh = new Set(g.edges.map(ekey));
      const ids = new Set(nodes.map((n) => n.id));
      // edges between the new page and the old one are only returned when both ends are in the
      // same page, so ask for the full neighbourhood again on the merged set next refresh
      const edges = [...g.edges, ...(d.graph?.edges ?? []).filter((e) => !eh.has(ekey(e)) && ids.has(e.from) && ids.has(e.to))];
      this.setData({ ...this.data, graph: { ...g, ...d.graph, nodes, edges, shown_nodes: nodes.length, offset: 0 } });
    } catch (e) {
      if (sw === this.sw) throw e;
    } finally {
      if (sw === this.sw) this.loadingMore = false; // a read from before a switch must not clear the new project's flag
    }
  }

  retryNow() {
    this.calmRetry.cancel();
    return this.load(true);
  }

  private inflight = false;
  private again = false;

  async load(force = false) {
    // a reload asked for while one is in flight (an undo landing mid-refresh) runs right after it —
    // dropping it left the graph showing the state from before the write
    if (this.inflight) {
      if (force) this.again = true;
      return;
    }
    if (this.status === "loaded" && !this.stale && !force) return;
    this.status = this.data ? "loaded" : this.status === "preparing" ? "preparing" : "loading";
    this.inflight = true;
    const sw = this.sw;
    try {
      let q = this.query();
      let d = await api.viewdata(q);
      if (sw !== this.sw) return;
      if (d?.status === "failed") throw new Error(d.error || "the engine could not build the graph");
      if (d?.status === "building") {
        // first build on a large memory: not an error, not an empty graph — say so and ask again
        this.building = d.building ?? {};
        this.status = this.data ? "loaded" : "preparing";
        this.error = null;
        clearPoll(this.retryTimer);
        this.retryTimer = pollTimeout(() => {
          this.retryTimer = null;
          void this.load(true);
        }, retryDelayMs(this.building));
        return;
      }
      this.building = null;
      // `types` is built from the LAST answer's counts; a type that appeared since (the memory grew)
      // would be silently excluded — ask again with the fresh list
      const fresh = Object.keys(d?.graph?.counts?.by_type ?? {});
      const hidden = new Set(this.filters.hiddenTypes);
      if (q.types && fresh.some((t) => !hidden.has(t) && !q.types!.includes(t))) {
        q = { ...q, types: fresh.filter((t) => !hidden.has(t)) };
        d = await api.viewdata(q);
        if (sw !== this.sw) return;
      }
      this.setData(d);
      this.status = "loaded";
      this.stale = false;
      this.error = null;
      this.waiting = false;
      this.note = isUpdating(d) ? NOTE_UPDATING : null;
      this.calmRetry.reset();
    } catch (e) {
      if (sw !== this.sw) return;
      const how = failureOf(e, !!this.data);
      if (how === "keep") {
        this.status = "loaded";
        this.note = NOTE_STILL;
        this.calmRetry.schedule();
      } else if (how === "wait") {
        this.status = "loading";
        this.waiting = true;
        this.error = null;
        this.calmRetry.schedule();
      } else {
        this.status = "error";
        this.error = errorMessage(e);
        this.waiting = false;
      }
    } finally {
      this.inflight = false;
      if (this.again) {
        this.again = false;
        void this.load(true);
      }
    }
  }

  setData(d: ViewData) {
    this.data = d;
    // cg26: weak links (node → subject, "appears in its documents") are drawn but are NOT facts —
    // degree, "isolated", the min-degree slider and focus lighting are measured without them, so a
    // weakly linked node stays isolated and selecting the subject does not light every such node.
    const facts = factEdges(d?.graph?.edges ?? []);
    this.adj = buildAdjacency(facts);
    this.deg = degreeMap(facts);
    this.version++;
    if (this.selected && !this.node(this.selected)) this.selected = null;
  }

  invalidate() {
    this.sw++;
    this.loadingMore = false;
    clearPoll(this.retryTimer);
    this.retryTimer = null;
    this.building = null;
    this.data = null;
    this.status = "idle";
    this.selected = null;
    this.inspector = null;
    this.spotlight = null;
    this.dossiers = {};
    this.adj = new Map();
    this.deg = new Map();
    this.version++;
  }

  /** W1: are documents drawn? */
  get showDocuments(): boolean {
    return !this.filters.hiddenTypes.includes("document");
  }

  setShowDocuments(on: boolean) {
    const h = new Set(this.filters.hiddenTypes);
    if (on) h.delete("document");
    else h.add("document");
    this.filters = { ...this.filters, hiddenTypes: [...h] };
    this.refilter();
  }

  /** W2: open the inspector on one link. An answer for a link the person has since left is ignored. */
  async openEdge(ref: EdgeRef) {
    const key = edgeKey(ref);
    this.inspector = { ref, status: "loading", data: null, error: null };
    try {
      const data = await api.graphEdge(ref);
      if (this.inspector && edgeKey(this.inspector.ref) === key) this.inspector = { ref, status: "loaded", data, error: null };
    } catch (e) {
      if (this.inspector && edgeKey(this.inspector.ref) === key) this.inspector = { ref, status: "error", data: null, error: errorMessage(e) };
    }
  }

  closeEdge() {
    this.inspector = null;
  }

  toggleType(t: string) {
    const h = new Set(this.filters.hiddenTypes);
    if (h.has(t)) h.delete(t);
    else h.add(t);
    this.filters = { ...this.filters, hiddenTypes: [...h] };
  }

  soloType(t: string) {
    const all = this.typeCounts.map((x) => x.type);
    const onlyThis = this.filters.hiddenTypes.length === all.length - 1 && !this.filters.hiddenTypes.includes(t);
    this.filters = { ...this.filters, hiddenTypes: onlyThis ? [] : all.filter((x) => x !== t) };
  }

  select(id: string | null) {
    this.selected = id;
    if (id && !id.startsWith("doc::")) void this.loadDossier(id);
  }

  async loadDossier(id: string, force = false) {
    const cur = this.dossiers[id];
    if (cur && !force && cur.status !== "error") return;
    this.dossiers = { ...this.dossiers, [id]: { status: "loading", data: cur?.data ?? null, error: null } };
    try {
      const data = await api.entity(id, screenSignal());
      this.dossiers = { ...this.dossiers, [id]: { status: "loaded", data, error: null } };
    } catch (e) {
      if (isAborted(e)) {
        // the person left the screen: forget the half-made entry so the next visit asks again
        const { [id]: _gone, ...rest } = this.dossiers;
        this.dossiers = cur ? { ...rest, [id]: cur } : rest;
        return;
      }
      // null data + error: "could not reach the source", never faked as "no evidence"
      this.dossiers = { ...this.dossiers, [id]: { status: "error", data: null, error: errorMessage(e) } };
    }
  }

  /** cg38: load the next page of one dossier list (Evidence / Relations / History) and append it.
   * The dossier's first response carries only the first page of each; the engine answers a page in
   * milliseconds, so there is no reason to ship a hub entity's thousand citations up front. */
  async loadDossierMore(id: string, section: "evidence" | "neighbors" | "history") {
    const cur = this.dossiers[id];
    const d = cur?.data;
    if (!d || this.moreBusy[id + section]) return;
    const have = section === "history" ? (d.history?.length ?? 0) : (d[section]?.length ?? 0);
    this.moreBusy = { ...this.moreBusy, [id + section]: true };
    try {
      const page = await api.entityMore<any>(id, section, have);
      const fresh = this.dossiers[id]?.data;
      if (!fresh || !page.items) return;
      let next: EntityDossier;
      if (section === "history") {
        // pages come newest first; the dossier keeps history oldest first
        next = { ...fresh, history: [...[...page.items].reverse(), ...(fresh.history ?? [])], history_total: page.total, history_truncated: page.next_offset !== null };
      } else if (section === "evidence") {
        next = { ...fresh, evidence: [...fresh.evidence, ...page.items], evidence_total: page.total, evidence_truncated: page.next_offset !== null };
      } else {
        next = { ...fresh, neighbors: [...fresh.neighbors, ...page.items], neighbors_total: page.total, neighbors_truncated: page.next_offset !== null };
      }
      this.dossiers = { ...this.dossiers, [id]: { status: "loaded", data: next, error: null } };
    } catch (e) {
      ui.toast("danger", "Could not load more", errorMessage(e));
    } finally {
      this.moreBusy = { ...this.moreBusy, [id + section]: false };
    }
  }

  /** Merge nodes the snapshot lacks (viewdata is capped at the most-connected nodes) so a cited
   * entity outside it can still be shown lit, with its 1-hop neighbourhood from /neighbors. */
  async ensureEntities(ids: string[]) {
    const missing = ids.filter((id) => !this.node(id));
    if (!missing.length || !this.data) return;
    // When the snapshot is the WHOLE entity graph (not capped, no filter beyond hiding documents), a
    // cited id missing from it no longer exists — an Undo removed it — and asking /neighbors would
    // only 404. Nothing to fetch.
    const f = this.filters;
    const complete = !this.data.graph?.truncated && !f.minDegree && !f.hideIsolated && f.hiddenTypes.every((t) => t === "document");
    if (complete) return;
    const addNodes: ViewNode[] = [];
    const addEdges: ViewEdge[] = [];
    const have = new Set(this.nodes.map((n) => n.id));
    for (const id of missing.slice(0, 12)) {
      try {
        const nb = await api.neighbors(id, 1, 25);
        if (!nb?.found || !nb.origin) continue;
        if (!have.has(nb.origin.entity_id)) {
          addNodes.push({ id: nb.origin.entity_id, type: nb.origin.entity_type, label: nb.origin.name });
          have.add(nb.origin.entity_id);
        }
        for (const n of nb.nodes) {
          if (!have.has(n.entity_id)) {
            addNodes.push({ id: n.entity_id, type: n.entity_type ?? "entity", label: n.name });
            have.add(n.entity_id);
          }
          const [from, to] = n.via.direction === "out" ? [n.via.from_entity_id, n.entity_id] : [n.entity_id, n.via.from_entity_id];
          addEdges.push({ from, to, rel: n.via.rel_key, kind: "rel" });
        }
      } catch {
        /* a neighbour we cannot fetch is simply not drawn; the card still names it */
      }
    }
    if (!addNodes.length && !addEdges.length) return;
    const g = this.data.graph;
    this.setData({ ...this.data, graph: { ...g, nodes: [...g.nodes, ...addNodes], edges: [...g.edges, ...addEdges] } });
  }
}

export const graph = new GraphStore();
bus.on(EVENTS.MEMORY_SWITCHED, () => {
  graph.invalidate();
  return graph.load(true);
});
bus.on(EVENTS.GRAPH_CHANGED, () => {
  graph.stale = true;
  graph.dossiers = {};
  // cg34: the graph is a whole-memory read the engine rebuilds after every write — one refresh
  // after a burst of decisions (a long wait when the Graph is not the open screen: it reloads
  // on the next visit, `stale` is set)
  quiet("graph", () => graph.load(true), windowFor(ui.route.screen === "graph"));
});
bus.on(EVENTS.DOCUMENTS_CHANGED, () => {
  graph.stale = true;
});
