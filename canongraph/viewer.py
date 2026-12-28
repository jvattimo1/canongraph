"""CanonGraph read-side helpers for the graph and the desktop app's views.

``read_view_data`` / ``view_base`` / ``view_page`` and the helpers under them build the graph
snapshot the REST server (``/viewdata``) serves to the app. They open the **log store only**
(SQLite in WAL mode, which allows concurrent reads), so they coexist with a live MCP server
without a lock collision. (The old self-contained HTML viewer and its stdlib HTTP server were
removed; the app is the viewer.)
"""
import os
import re
from .events_view import lean_events

# How many document text is previewed to (chars) and how many recent events to surface.
DOC_PREVIEW_CHARS = 280
RECENT_LIMIT = 30
# Initial graph node cap (top-N by degree). Larger memories load a focused core and invite the
# user to SEARCH for the rest — we never silently drop nodes, we report "showing N of M".
GRAPH_NODE_CAP = 300
SEARCH_LIMIT = 25          # max keyword chunk hits returned by /api/search
SNIPPET_CHARS = 200        # chunk-hit snippet length
CHARS_PER_TOKEN = 4        # ~4 chars/token rule of thumb — same estimate scripts/benchmark_*.py use


def _est_tokens(text) -> int:
    """Honest ~4 chars/token estimate (the SAME rule of thumb the token-savings benchmark scripts
    — scripts/benchmark_recall.py etc. — already use), applied identically to both the full-memory
    baseline (corpus_tokens) and the recalled-passage count (recalled_tokens) so the ratio between
    them is apples-to-apples. This is NOT a real tokenizer count — it is a reproducible, relative
    estimate, and the UI must always label it as such. Empty text -> 0 tokens; any non-empty text
    is at least 1 token."""
    text = text or ""
    return max(1, round(len(text) / CHARS_PER_TOKEN)) if text else 0


def _open_log_store(resolved):
    """Open ONLY the log store (source of truth) for the resolved profile, wired with the
    profile's topology so identity/derivation match the writers. NEVER opens the graph, so it
    can't collide with a running MCP server (SQLite WAL allows concurrent reads). Caller must ``.close()`` it."""
    from .topology import load_topology
    t = load_topology(resolved.topology_path)
    kw = dict(
        resolution=t.resolution_map(),
        entity_types=[e.key for e in t.entities],
        relationships={r.key: (r.from_, r.to) for r in t.relationships},
        personal_names=t.personal_name_map())
    from .backends.sqlite_log_store import SqliteLogStore
    log = SqliteLogStore(os.path.join(resolved.data_dir, "log.sqlite"), **kw)
    log.init_schema()
    return log


def _entity_name(ent):
    """Best-effort display name for an entity row — the ONE shared policy in canongraph.display
    (nice-names P0): the human `name` property, then the PRETTIFIED natural_key, then the id
    (mirrors cli._entity_name)."""
    from .display import display_name
    return display_name(ent)


def _graph_documents(log):
    """What the graph snapshot reads of every document - id, source, links - WITHOUT its text (cg218:
    `current_documents` read every body, 600 MB on a 1,500-document project, on every build). The
    text of a document is read only when its label needs it (a source that is no human name,
    `_doc_label`). The same rows in the same order."""
    import json
    from .display import is_idlike
    try:
        rows = log.query("SELECT doc_id, source, links FROM document ORDER BY doc_id")
        for r in rows:
            r["links"] = json.loads(r["links"])
        for r in rows:
            src = r.get("source")
            if src and not is_idlike(src) and not str(src).startswith("session:"):
                continue
            t = log.query("SELECT text FROM document WHERE doc_id = ?", (r["doc_id"],))
            r["text"] = t[0]["text"] if t else ""
        return rows
    except Exception:  # noqa: BLE001 - a store without the SQL surface
        return log.current_documents()


def _corpus_tokens(log) -> int:
    """`sum(_est_tokens(text))` over the documents, from their lengths (cg218): the lengths are
    read in SQL; a document whose character count SQL cannot give exactly (non-ASCII text, an
    embedded NUL) is read alone and counted in Python, so the sum is the same number."""
    try:
        rows = log.query("SELECT doc_id, LENGTH(text) AS n, LENGTH(CAST(text AS BLOB)) AS b "
                         "FROM document")
        total = 0
        for r in rows:
            n = r["n"] or 0
            if n != (r["b"] or 0):
                t = log.query("SELECT text FROM document WHERE doc_id = ?", (r["doc_id"],))
                n = len((t[0]["text"] if t else "") or "")
            total += max(1, round(n / CHARS_PER_TOKEN)) if n else 0
        return total
    except Exception:  # noqa: BLE001 - a store without the SQL surface
        return sum(_est_tokens(d.get("text")) for d in log.current_documents())


def _doc_label(d):
    """Display label for a document node (nice-names P1): the source when it's a human label
    ("memo.txt"), else the document's TITLE — its first non-empty text line, which for
    auto-captured sessions is the extractive headline derive_title wrote — when the source is
    machine-y (a "session:<id>" source or an id-like string), else the doc_id. Truncated so a
    long first line can't blow up the graph HUD."""
    from .display import is_idlike
    src = d.get("source")
    if src and not is_idlike(src) and not str(src).startswith("session:"):
        return src
    first_line = next(
        (ln.strip() for ln in (d.get("text") or "").splitlines() if ln.strip()), "")
    if first_line and not is_idlike(first_line):
        return first_line[:72] + ("…" if len(first_line) > 72 else "")
    return src or d.get("doc_id")


def _summarize_event(ev):
    """A short, payload-free one-line summary of a log event for the recent-captures feed.
    Never dumps the raw payload — the viewer is an overview, not a data export."""
    kind = ev.get("kind")
    payload = ev.get("payload") or {}
    if kind == "entity":
        props = payload.get("properties") or {}
        name = props.get("name") or ev.get("entity_key") or "?"
        return f"{ev.get('entity_type') or 'entity'}: {name}"
    if kind == "relationship":
        return (f"{payload.get('from_key', '?')} —{payload.get('rel_key', 'rel')}→ "
                f"{payload.get('to_key', '?')}")
    if kind == "document":
        src = payload.get("source")
        return f"document {payload.get('doc_id', '?')}" + (f" ({src})" if src else "")
    if kind == "redaction":
        return f"redacted {payload.get('target', '?')}"
    if kind == "retraction":
        # Fact-level retraction marker — a payload-free one-liner naming WHAT was retracted, never
        # any non-identity property values (the payload only carries identifying keys + actor).
        target = payload.get("target")
        if target == "entity":
            return f"retracted entity {payload.get('entity_type', '?')}:{payload.get('key', '?')}"
        if target == "relationship":
            return (f"retracted relationship {payload.get('from_key', '?')} "
                    f"—{payload.get('rel_key', 'rel')}→ {payload.get('to_key', '?')}")
        return f"retracted {target or '?'}"
    return kind or "event"


# --------------------------------------------------------------------------- graph data layer
# EVERYTHING below is derived from the LOG store ONLY (materialized entities/relationships/
# documents + the immutable event log). The graph projection (Kùzu) is NEVER opened, so the
# viewer coexists with a running MCP server without a file-lock collision, and every live/temporal
# feature (search / provenance / as-of / changes) is a pure read over the log.

# Node id scheme: entity nodes reuse the store's canonical entity_id ("company:ab12…"); document
# nodes use a "doc::" prefix so they can never collide with an entity_id (which has one colon).
_DOC_PREFIX = "doc::"

# A Forerunner-HUD palette. Known types get a stable hue (matches the approved mockup); any other
# type cycles the palette so a custom topology still renders coherently.
_TYPE_COLORS = {
    "company": "#38dcff", "person": "#5fe0b0", "advisor": "#5fe0b0", "deal": "#ffb23c",
    "document": "#8aa0ff", "sector": "#6f8a99", "decision": "#ff7a6b", "metric": "#ffd27a",
}
_PALETTE = ["#38dcff", "#5fe0b0", "#ffb23c", "#ff7a6b", "#8aa0ff", "#c9a6ff", "#5fb0e0", "#e0c65f"]


def _type_styles(nodes) -> dict:
    """A {type: {color, label}} map for every type present, for the legend + node coloring."""
    out = {}
    for i, ty in enumerate(sorted({n["type"] for n in nodes})):
        out[ty] = {"color": _TYPE_COLORS.get(ty) or _PALETTE[i % len(_PALETTE)],
                   "label": str(ty).replace("_", " ").title()}
    return out


def _resolve_link(log, link):
    """Resolve a document→entity link ({entity_type, entity_key}) to a canonical entity_id via the
    log store's identity resolution (find_endpoint_id — same derive_key/normalize/alias/merge follow
    the writers use), or None. Never raises: a malformed/unknown link just yields no mention edge."""
    try:
        return log.find_endpoint_id(link.get("entity_type"), link.get("entity_key"))
    except Exception:
        return None


def _annotate_edges(log, nodes, edges) -> None:
    """CG 2.7: per relationship edge, what the app's edge hover and the HISTORY style read —
    `trust` (the best acceptance any source carries: confirmed > agent > auto > tentative),
    `as_of` (the display date of the newest source document), `source_count` (distinct source
    documents; the number of recorded assertions when none is a document) and `ended` (the
    `docdates.relations.edge_status` block when the newest source states the relation as over).
    Weak edges get `as_of` of their newest document. Texts and dates are built once. Never
    raises: an edge the indexes cannot read simply carries no annotation."""
    rels = [e for e in edges if e["kind"] == "rel"]
    weak = [e for e in edges if e["kind"] == "weak"]
    try:
        from .docdates import fold as F
        dates = F.dates(log)
    except Exception:  # noqa: BLE001 - the graph renders without dates
        dates = {}

    def newest(doc_ids):
        best = None
        for did in doc_ids:
            d = dates.get(did)
            k = F.sort_key(d) if d else None
            if k is not None and (best is None or k > best[0]):
                best = (k, d)
        return best[1].get("display") if best else None

    for e in weak:
        docs = e.pop("_docs", None) or []
        try:
            got = newest(docs)
        except Exception:  # noqa: BLE001
            got = None
        if got:
            e["as_of"] = got
    if not rels:
        return
    try:
        from .autonomy import trust as _t
        from .docdates import relations as _rel
        ti = _t.index(log)
        # cg218: each document's text read when an edge cites it (as the dossier does), not all of
        # them at once (600 MB on a 1,500-document project, for every snapshot build)
        texts = _rel._texts(log)
    except Exception:  # noqa: BLE001
        return
    names = {nid: n.get("label") or "" for nid, n in nodes.items()}
    for e in rels:
        key = (e["rel"], e["from"], e["to"])
        srcs = ti.rels.get(key) or []
        if not srcs:
            continue
        try:
            t = _t.best(s.get("trust") for s in srcs)
            if t:
                e["trust"] = t
            docs = {d for s in srcs for d in (s.get("doc_ids") or [])}
            e["source_count"] = len(docs) or len(srcs)
            got = newest(docs)
            if got:
                e["as_of"] = got
            st = _rel.edge_status(log, e["rel"], e["from"], e["to"], names, texts, dates)
            if st:
                e["ended"] = st
        except Exception:  # noqa: BLE001 - one unreadable edge never breaks the snapshot
            continue


def build_graph(log, cap=GRAPH_NODE_CAP, types=None, min_degree=0, offset=0,
                chunk_mentions=False, annotate_store=None) -> dict:
    """Build the HUD graph from an OPEN log store: entity nodes (type/props), relationship edges,
    and document nodes with MENTION edges (doc→entity, resolved from the doc's links). If the graph
    exceeds `cap`, keep the top-`cap` nodes by degree and report the total (never silently truncate).
    Returns {nodes, edges, total_nodes, shown_nodes, truncated}."""
    return graph_page(graph_base(log, chunk_mentions=chunk_mentions,
                                 annotate_store=annotate_store),
                      cap=cap, types=types, min_degree=min_degree, offset=offset)


_LAYER_PROPS = ("doc_type", "as_of", "period", "version", "latest", "series")


def strip_doc_layer(nodes: dict, edges: list) -> list:
    """`nodes` (mutated: a document node is replaced by a copy) without the document layer's props,
    and the edges without its `supersedes` and `read` edges, its added `covers` mention edges and the `covers`
    mark on a real mention edge (the dicts it touches are copied: a snapshot is shared). Returns
    the new edge list."""
    try:
        from . import readmap as _readmap
        _readmap.strip_overlay(nodes)
    except Exception:  # noqa: BLE001
        pass
    for nid, n in list(nodes.items()):
        if n.get("type") == "document":
            nodes[nid] = {**n, "props": {k: v for k, v in n["props"].items()
                                          if k not in _LAYER_PROPS}}
    out = []
    for e in edges:
        if e.get("kind") in ("supersedes", "read"):
            continue
        if "covers" in e:
            if e.get("rel") == "covers" and e.get("kind") == "mention":
                continue
            e = {k: v for k, v in e.items() if k != "covers"}
        out.append(e)
    return out


def apply_doc_layer(store, nodes: dict, edges: list) -> None:
    """A6 the document layer: each document node carries its type / as-of / period / version, a
    `supersedes` edge joins a version to the one it replaces, and a document's `covers` (what it
    is about) marks the mention edge it already has or, lacking one, adds a mention edge - so the
    app draws it as it draws any document -> entity link and a covering document is not a lone node.
    `store` is the long-lived store whose layer is cached."""
    try:
        from .doclayer import service as _dl
        props, layer_edges = _dl.overlay(store)
        for did, extra in props.items():
            n = nodes.get(_DOC_PREFIX + str(did))
            if n is not None and extra:
                n["props"] = {**n["props"], **extra}
        have = {(e["from"], e["to"]): e for e in edges if e["kind"] == "mention"}
        for e in layer_edges:
            a = _DOC_PREFIX + str(e["from"])
            if e["kind"] == "supersedes":
                b = _DOC_PREFIX + str(e["to"])
                if a in nodes and b in nodes:
                    edges.append({"from": a, "to": b, "rel": "supersedes", "kind": "supersedes"})
                continue
            b = e["to"]
            if a not in nodes or b not in nodes:
                continue
            if (a, b) in have:
                have[(a, b)]["covers"] = e["basis"]
            else:
                edges.append({"from": a, "to": b, "rel": "covers", "kind": "mention",
                              "covers": e["basis"]})
    except Exception:  # noqa: BLE001 - the graph renders without the layer
        pass
    # what reading found: how documents relate and where they disagree, as Claude read and quoted
    # them (canongraph/reading.py) — a `read` link from one document node to another — and what
    # the documents are about (canongraph/readmap.py): the things, their links, the noise
    try:
        from . import reading as _reading
        for x in _reading.graph_links(store):
            a, b = _DOC_PREFIX + str(x["a"]), _DOC_PREFIX + str(x["b"])
            if a in nodes and b in nodes:
                edges.append({"from": a, "to": b, "rel": x["rel"], "kind": "read",
                              "statement": x["statement"]})
        from . import readmap as _readmap
        _readmap.overlay(_reading._StoreOnly(store), nodes, edges, _DOC_PREFIX)
    except Exception:  # noqa: BLE001 - the graph renders without them
        pass


def graph_base(log, chunk_mentions=False, annotate_store=None) -> dict:
    """cg31: the WHOLE graph before any filter or page — every node with its degree, every edge,
    the whole-memory counts. Built once per memory state and shared by every filtered / paged
    request (`graph_page`): the app's "Organizations and people" view and its unfiltered view
    each rebuilt the whole graph before."""
    nodes = {}
    for e in log.current_entities():
        eid = e.get("entity_id")
        props = e.get("properties") or {}
        nodes[eid] = {
            "id": eid, "type": e.get("entity_type") or "entity",
            "key": e.get("natural_key"),
            "label": _entity_name(e),
            "props": props, "degree": 0}

    # CG 2.4 node admission: a one-off mention the admission gate demoted is a KEYWORD, not a
    # node — it stays in search, the Library and its document's mentions, and leaves the graph
    # view (canongraph/admission.py). A node a PERSON demoted (distrust) stays, marked.
    hidden = 0
    try:
        from .admission import hidden_keys
        gone = hidden_keys(log)
    except Exception:  # noqa: BLE001 - the graph renders without the gate
        gone = set()
    if gone:
        for eid, n in list(nodes.items()):
            if (n["type"], str(n["key"])) in gone:
                del nodes[eid]
                hidden += 1

    # Graph 2.0 D2 spine admission (canongraph/spine.py): only the SPINE is drawn — an entity no
    # door admits is a mention (searchable, on its document's page, resolvable), not a node.
    kept_mentions = 0
    try:
        from . import spine as _spine
        adm = _spine.admission(annotate_store if annotate_store is not None else log)
    except Exception:  # noqa: BLE001 - the graph renders every node without it
        adm = None
    if adm is not None and adm.active:
        for eid in list(nodes):
            if eid not in adm.admitted:
                del nodes[eid]
                kept_mentions += 1

    edges = []
    for r in log.current_relationships():
        a, b = r.get("from_entity_id"), r.get("to_entity_id")
        if a in nodes and b in nodes:
            if gone and ("rel", r.get("rel_key"), nodes[a]["type"], str(nodes[a]["key"]),
                         nodes[b]["type"], str(nodes[b]["key"])) in gone:
                continue
            if adm is not None and adm.active and not adm.edge_ok(r.get("rel_key"), a, b):
                continue            # D2: a weak (tentative prose) edge is not a graph edge
            edges.append({"from": a, "to": b, "rel": r.get("rel_key"), "kind": "rel"})

    # CG 2.6: weak "appears in <subject>'s documents" links (canongraph/subject_links.py) — NOT
    # relationships: drawn dashed, counted apart, never stated as facts. A real relation to the
    # node hides its weak link (subject_links.weak_links filters at read time).
    subject = None
    try:
        from .subject_links import confirmation, weak_links, WEAK_REL
        conf = confirmation(log)
        for w in weak_links(log):
            subject = {"entity_id": w["subject_id"], "name": w["subject"], "confirmed": True}
            if w["entity_id"] in nodes and w["subject_id"] in nodes:
                edges.append({"from": w["entity_id"], "to": w["subject_id"], "rel": WEAK_REL,
                              "kind": "weak", "documents": w.get("documents"),
                              "passages": w.get("passages"),
                              "_docs": [e.get("doc_id") for e in w.get("evidence") or []
                                        if isinstance(e, dict) and e.get("doc_id")]})
        if subject is None and conf is not None:
            sid = log.find_endpoint_id(conf.get("entity_type") or "organization", conf["subject"])
            if sid:
                subject = {"entity_id": sid, "name": conf["subject"], "confirmed": True}
    except Exception:  # noqa: BLE001 - the graph renders without them
        subject = None

    for d in _graph_documents(log):
        did = d.get("doc_id")
        node_id = _DOC_PREFIX + str(did)
        nodes[node_id] = {
            "id": node_id, "type": "document", "key": did,
            "label": _doc_label(d),
            "props": {"source": d.get("source")} if d.get("source") else {}, "degree": 0}
        for link in d.get("links") or []:
            eid = _resolve_link(log, link)
            if eid in nodes:
                edges.append({"from": node_id, "to": eid, "rel": "mentions", "kind": "mention"})

    if chunk_mentions:
        # Phase 3a: the chunk-level mention table (accepted evidence + linked names) as
        # document->entity edges, once per (document, entity). A memory built from uploaded files
        # has no caller-supplied links, so without these its graph was isolated nodes.
        seen = {(e["from"], e["to"]) for e in edges if e["kind"] == "mention"}
        rank = {"evidence": 0, "linked": 1, "coref": 2, "link": 3}
        best = {}
        weight: dict = {}           # W1: how many passages of the document name the entity
        try:
            rows = log.query("SELECT doc_id, entity_id, source, COUNT(*) AS n FROM mention "
                             "GROUP BY doc_id, entity_id, source")
        except Exception:
            rows = []
        for r in rows:
            k = (_DOC_PREFIX + str(r["doc_id"]), r["entity_id"])
            weight[k] = weight.get(k, 0) + int(r.get("n") or 1)
            if k in seen or k[0] not in nodes or k[1] not in nodes:
                continue
            if k not in best or rank.get(r["source"], 9) < rank.get(best[k], 9):
                best[k] = r["source"]
        for (a, b), src in sorted(best.items()):
            edges.append({"from": a, "to": b, "rel": "mentions", "kind": "mention",
                          "source": src})
        for e in edges:
            if e["kind"] == "mention":
                e["weight"] = max(1, weight.get((e["from"], e["to"]), 1))

    # A6 the document layer (see `apply_doc_layer`)
    apply_doc_layer(annotate_store if annotate_store is not None else log, nodes, edges)

    # `annotate_store`: the server's long-lived store, whose trust index / document dates are
    # cached across requests (the viewer's own freshly opened log store would rebuild them).
    _annotate_edges(annotate_store if annotate_store is not None else log, nodes, edges)

    for e in edges:
        if e["from"] in nodes:
            nodes[e["from"]]["degree"] += 1
        if e["to"] in nodes:
            nodes[e["to"]]["degree"] += 1

    counts = graph_counts(nodes, edges, hidden)
    counts["spine_mentions"] = kept_mentions
    return {"nodes": nodes, "edges": edges, "counts": counts, "subject": subject}


def graph_counts(nodes: dict, edges: list, hidden: int = 0) -> dict:
    """The whole-memory `counts` block of a graph base (also recomputed by the server when it
    patches a snapshot in place — cg38)."""
    by_type = {}
    for n in nodes.values():
        by_type[n["type"]] = by_type.get(n["type"], 0) + 1
    return {"by_type": dict(sorted(by_type.items())), "nodes": len(nodes), "edges": len(edges),
            "relationships": sum(1 for e in edges if e["kind"] == "rel"),
            "mentions": sum(1 for e in edges if e["kind"] == "mention"),
            "weak": sum(1 for e in edges if e["kind"] == "weak"),
            "supersedes": sum(1 for e in edges if e["kind"] == "supersedes"),
            "read": sum(1 for e in edges if e["kind"] == "read"),
            "covers": sum(1 for e in edges if e.get("covers")),
            "ended": sum(1 for e in edges if e["kind"] == "rel" and e.get("ended")),
            "isolated": sum(1 for n in nodes.values() if n["degree"] == 0),
            "hidden_mentions": hidden}


DOCS_PER_ENTITY = 6      # W1: the default density cap of the app's graph view


def cap_doc_links(nodes: dict, edges: list, per_entity: int):
    """W1 density cap. Keep each entity's `per_entity` strongest document links (a link a document
    COVERS first, then the passage count, then the document's own reach) and cluster the rest: the
    entity says how many it left out (`more_docs`), a document left with none of its links is not
    drawn (it is counted). Returns (edges, degree by node id, hidden_docs by entity id, dropped
    document ids). Pure: nothing in `nodes` / `edges` is changed."""
    by_ent: dict = {}
    reach: dict = {}
    for e in edges:
        if e.get("kind") == "mention" and str(e["from"]).startswith(_DOC_PREFIX):
            by_ent.setdefault(e["to"], []).append(e)
            reach[e["from"]] = reach.get(e["from"], 0) + 1
    drop = set()
    hidden: dict = {}
    for ent, es in by_ent.items():
        if len(es) <= per_entity:
            continue
        es.sort(key=lambda e: (-int(bool(e.get("covers"))), -(e.get("weight") or 1),
                               -reach.get(e["from"], 0), str(e["from"])))
        for e in es[per_entity:]:
            drop.add(id(e))
        hidden[ent] = len(es) - per_entity
    kept = [e for e in edges if id(e) not in drop]
    deg: dict = {}
    for e in kept:
        deg[e["from"]] = deg.get(e["from"], 0) + 1
        deg[e["to"]] = deg.get(e["to"], 0) + 1
    gone = {d for d in reach if d not in deg}
    if gone:
        kept = [e for e in kept if e["from"] not in gone and e["to"] not in gone]
    return kept, deg, hidden, gone


def graph_page(base: dict, cap=GRAPH_NODE_CAP, types=None, min_degree=0, offset=0,
               docs_per_entity=None) -> dict:
    """One filtered, degree-ordered page of a `graph_base` — exactly what `build_graph` returned.
    The base is never changed: every node and edge on the page is a copy. `docs_per_entity` (W1):
    when set, each entity keeps only its strongest N document links (see `cap_doc_links`)."""
    nodes, edges, counts, subject = base["nodes"], base["edges"], base["counts"], base["subject"]
    total = len(nodes)
    clustered = None
    if docs_per_entity:
        edges, deg, hid, gone = cap_doc_links(nodes, edges, int(docs_per_entity))
        nodes = {nid: ({**n, "degree": deg.get(nid, 0), **({"more_docs": hid[nid]} if nid in hid else {})}
                       if (nid in hid or n["type"] == "document" or nid in deg) else n)
                 for nid, n in nodes.items() if nid not in gone}
        clustered = {"documents": len(gone), "links": sum(hid.values())}
    node_list = list(nodes.values())
    if types:
        want = set(types)
        node_list = [n for n in node_list if n["type"] in want]
    if min_degree:
        node_list = [n for n in node_list if n["degree"] >= min_degree]
    matched = len(node_list)
    offset = max(0, int(offset or 0))
    truncated = matched > offset + cap or offset > 0
    if truncated or types or min_degree:
        # Degree order (then id) is deterministic, so offset/limit pages are stable.
        node_list = sorted(node_list, key=lambda n: (-n["degree"], str(n["id"])))
        node_list = node_list[offset:offset + cap]
        kept = {n["id"] for n in node_list}
        edges = [e for e in edges if e["from"] in kept and e["to"] in kept]
    node_list = [dict(n) for n in node_list]
    edges = [dict(e) for e in edges]

    return {"nodes": node_list, "edges": edges, "total_nodes": total,
            "shown_nodes": len(node_list), "truncated": truncated,
            "matched_nodes": matched, "offset": offset, "limit": cap, "counts": counts,
            **({"clustered": clustered} if clustered else {}),
            **({"subject": subject} if subject else {})}


def search_memory(log, q, k=SEARCH_LIMIT) -> dict:
    """Keyword search over your memory (token-gated caller). Runs the log store's full-text
    `keyword_search` (FTS5 / tsvector — #12) over document chunks AND substring-matches entity
    names/props, then returns the entities those matching documents MENTION. This is honest v1:
    lexical keyword recall only — full vector-hybrid retrieval needs the graph (Kùzu), which the
    viewer intentionally does NOT open (collision-free coexistence with a live server). Returns
    {query, entity_ids, chunk_hits:[{doc_id, source, snippet, node_id}], mention_ids,
    recalled_tokens}. ``recalled_tokens`` (additive — S2 token-savings stat) is the ~4-chars/token
    estimate (``_est_tokens``) summed over the FULL matched-chunk text — NOT the truncated
    ``snippet`` — because the honest "what recall would feed the model" figure is the whole
    retrieved passage, not its display-only preview. An empty / tokenless / hostile query yields
    empty result sets, never an exception or an injection."""
    tokens = re.findall(r"\w+", (q or "").lower())
    if not tokens:
        return {"query": q or "", "entity_ids": [], "chunk_hits": [], "mention_ids": [],
                "recalled_tokens": 0}

    entity_ids = []
    for e in log.current_entities():
        props = e.get("properties") or {}
        hay = " ".join([str(e.get("natural_key") or ""), str(e.get("entity_type") or "")]
                       + [str(v) for v in props.values()]).lower()
        if any(tok in hay for tok in tokens):
            entity_ids.append(e.get("entity_id"))

    try:
        raw_hits = log.keyword_search(q, k)
    except Exception:
        raw_hits = []
    docs_by_id = {d.get("doc_id"): d for d in log.current_documents()}
    chunk_hits, mention_ids = [], set()
    recalled_tokens = 0
    for h in raw_hits:
        did = h.get("doc_id")
        text = h.get("text") or ""
        recalled_tokens += _est_tokens(text)   # FULL chunk text, not the truncated snippet below
        snippet = text[:SNIPPET_CHARS] + ("…" if len(text) > SNIPPET_CHARS else "")
        chunk_hits.append({"doc_id": did, "source": h.get("source"),
                           "snippet": snippet, "node_id": _DOC_PREFIX + str(did)})
        for link in (docs_by_id.get(did) or {}).get("links") or []:
            eid = _resolve_link(log, link)
            if eid:
                mention_ids.add(eid)

    return {"query": q, "entity_ids": entity_ids, "chunk_hits": chunk_hits,
            "mention_ids": sorted(mention_ids), "recalled_tokens": recalled_tokens}


def _document_detail(log, doc_id) -> dict:
    """Dossier payload for a DOCUMENT node: source, a truncated preview, and the entities it
    mentions (resolved from its links). Read-only over the log store."""
    d = next((x for x in log.current_documents() if x.get("doc_id") == doc_id), None)
    if d is None:
        return {"id": _DOC_PREFIX + str(doc_id), "found": False}
    text = d.get("text") or ""
    preview = text[:DOC_PREVIEW_CHARS] + ("…" if len(text) > DOC_PREVIEW_CHARS else "")
    mentions = []
    for link in d.get("links") or []:
        eid = _resolve_link(log, link)
        if eid:
            mentions.append(eid)
    return {"id": _DOC_PREFIX + str(doc_id), "found": True, "type": "document",
            "key": doc_id, "label": _doc_label(d),
            "props": {"source": d.get("source")} if d.get("source") else {},
            "provenance": [], "sources": [{"doc_id": doc_id, "source": d.get("source"),
                                           "text_preview": preview}],
            "mentions": sorted(set(mentions))}


def entity_detail(log, node_id) -> dict:
    """Provenance drill-down for a graph node — the 'why do you believe this' payoff. For an entity
    node: its props PLUS full provenance (event_id, ts, observed_at, source, confidence, actor,
    source_doc_id — #16) and the supporting document chunk(s) that back it (from the provenance's
    source_doc_id, else any document that MENTIONS the entity). For a document node, delegates to
    the document dossier. All read-only over the log store."""
    if isinstance(node_id, str) and node_id.startswith(_DOC_PREFIX):
        return _document_detail(log, node_id[len(_DOC_PREFIX):])

    row = next((e for e in log.current_entities() if e.get("entity_id") == node_id), None)
    if row is None:
        return {"id": node_id, "found": False}
    etype, nkey = row.get("entity_type"), row.get("natural_key")
    props = row.get("properties") or {}
    try:
        prov = log.entity_provenance(etype, nkey)
    except Exception:
        prov = []
    # The per-value supersession timeline (oldest-first, each with a DERIVED superseded_at). Joined
    # to `provenance` by event_id in the dossier so a value change can be shown as WHAT replaced
    # WHAT, attributed to WHO — the "git blame for one belief" view. Read-only over the log; the
    # same derivation describe_entity's `history` uses.
    try:
        history = log.entity_history(etype, nkey)
    except Exception:
        history = []

    docs_by_id = {d.get("doc_id"): d for d in log.current_documents()}

    def _preview(d):
        text = d.get("text") or ""
        return {"doc_id": d.get("doc_id"), "source": d.get("source"),
                "text_preview": text[:DOC_PREVIEW_CHARS] + ("…" if len(text) > DOC_PREVIEW_CHARS else "")}

    sources, seen = [], set()
    for did in [p.get("source_doc_id") for p in prov if p.get("source_doc_id")]:
        if did in seen:
            continue
        seen.add(did)
        if did in docs_by_id:
            sources.append(_preview(docs_by_id[did]))
    if not sources:   # fallback: any document whose link resolves to this entity mentions it
        for d in log.current_documents():
            if any(_resolve_link(log, l) == node_id for l in d.get("links") or []):
                sources.append(_preview(d))

    return {"id": node_id, "found": True, "type": etype, "key": nkey,
            "label": props.get("name") or nkey or node_id, "props": props,
            "provenance": prov, "history": history, "sources": sources}


def graph_as_of(log, t) -> dict:
    """Which graph nodes existed as of transaction-time T (#16). Uses the log store's
    `entities_as_of` (an EPHEMERAL in-memory fold of the event log — it MUST NOT mutate any
    materialized table, projection, or watermark) and resolves each surviving entity to its
    current canonical id; a document node is alive if its document event's ts <= T. Returns
    {t, alive_ids} — the client fades any node/edge NOT in this set (a create after T fades out).
    Read-only and reversible: dragging the scrubber never changes stored state."""
    alive = set()
    for e in log.entities_as_of(t):
        # entities_as_of already yields the DERIVED natural_key (e.g. "name=acme"), so resolve it
        # with find_entity_id (a direct identifier lookup that follows alias/merge) — NOT
        # find_endpoint_id, which would re-derive the key and miss.
        try:
            eid = log.find_entity_id(e.get("entity_type"), e.get("natural_key"))
        except Exception:
            eid = None
        if eid:
            alive.add(eid)
    cutoff = log._parse_ts(t)
    for ev in lean_events(log):    # cg230: ts and doc_id only; no text
        if ev.get("kind") != "document":
            continue
        try:
            if log._parse_ts(ev["ts"]) <= cutoff:
                did = (ev.get("payload") or {}).get("doc_id")
                if did is not None:
                    alive.add(_DOC_PREFIX + str(did))
        except Exception:
            continue
    return {"t": str(t), "alive_ids": sorted(alive)}


def changes_since(log, since) -> dict:
    """Live-refresh delta: has the LOG advanced past event_id `since`? The head event_id is the
    liveness watermark (the whole graph is derived from the log, so a log advance is the change
    signal). If not advanced → {head, changed: False, events: []}. If advanced → the fresh full
    graph plus the newly-appended events summarized (newest-first) for the ticker, so the client
    diffs by node/edge id and glows in what's genuinely new. Read-only."""
    try:
        head = int(since)
    except (TypeError, ValueError):
        head = 0
    current_head = log.head_event_id()
    if current_head <= head:
        return {"head": current_head, "changed": False, "events": []}
    g = build_graph(log)
    # cg241: the newest events by SQL (the lean copy leaves the figures out: nothing here may need
    # the whole log decoded to show the last few lines)
    try:
        newest = log.recent_events(RECENT_LIMIT)
    except Exception:  # noqa: BLE001 - a store without it: the lean read
        newest = sorted(lean_events(log), key=lambda e: e.get("event_id") or 0, reverse=True)
    events = [
        {"event_id": ev.get("event_id"), "ts": ev.get("ts"), "kind": ev.get("kind"),
         "summary": _summarize_event(ev)}
        for ev in newest if (ev.get("event_id") or 0) > head][:RECENT_LIMIT]
    return {"head": current_head, "changed": True, "events": events,
            "nodes": g["nodes"], "edges": g["edges"],
            "total_nodes": g["total_nodes"], "truncated": g["truncated"]}


def read_view_data(resolved, types=None, min_degree=0, limit=GRAPH_NODE_CAP, offset=0,
                   chunk_mentions=False, annotate_store=None) -> dict:
    """Open the LOG store only for ``resolved`` and return the BOUNDED, read-only snapshot the
    embedded viewer actually reads: the interactive graph, per-type styles, the log head (liveness
    watermark), the transaction-time range for the scrubber, and a recent-captures feed (last N
    events, newest-first, summarized — no raw payloads). Closes the store before returning.

    Trimmed (SF-1): the client reads only ``graph``/``types``/``head``/``time_range``/``recent``/
    ``profile`` (+ server-side ``backend`` for the header), so the whole-``entities``/
    ``relationships``/``documents`` arrays — duplicated by the graph and never read — are no longer
    embedded, and ``time_range``/``recent`` are computed via bounded MIN/MAX + LIMIT queries
    instead of loading the entire event log.

    Additive (S2 token-savings stat): also carries ``corpus_tokens`` — the ~4-chars/token estimate
    (``_est_tokens``) summed over EVERY document's full text, i.e. the honest "load your whole
    memory" baseline the persistent MEMORY readout stat and the RECALLED-vs-MEMORY ratio are
    computed from."""
    return view_page(view_base(resolved, chunk_mentions=chunk_mentions,
                               annotate_store=annotate_store),
                     types=types, min_degree=min_degree, limit=limit, offset=offset)


def view_base(resolved, chunk_mentions=False, annotate_store=None) -> dict:
    """cg31: everything `read_view_data` reads from the memory, before the filter and the page —
    built once per memory state and shared by every request (`view_page`)."""
    log = _open_log_store(resolved)
    try:
        # Build the interactive graph WHILE the log is open (mention resolution needs the store).
        base = graph_base(log, chunk_mentions=chunk_mentions, annotate_store=annotate_store)
        head = log.head_event_id()
        time_range = log.event_time_range()
        raw_recent = log.recent_events(RECENT_LIMIT)
        corpus_tokens = _corpus_tokens(log)
    finally:
        log.close()

    recent = [
        {"event_id": ev.get("event_id"), "ts": ev.get("ts"),
         "kind": ev.get("kind"), "summary": _summarize_event(ev)}
        for ev in raw_recent]
    return {"profile": resolved.name, "backend": resolved.backend, "recent": recent,
            "graph_base": base, "head": head, "time_range": time_range,
            "corpus_tokens": corpus_tokens}


def view_page(vb: dict, types=None, min_degree=0, limit=GRAPH_NODE_CAP, offset=0,
              docs_per_entity=None) -> dict:
    """One filtered page of a `view_base` — the body `read_view_data` returns."""
    graph = graph_page(vb["graph_base"], cap=limit, types=types, min_degree=min_degree,
                       offset=offset, docs_per_entity=docs_per_entity)
    return {
        "profile": vb["profile"],
        "backend": vb["backend"],
        "recent": vb["recent"],
        # `graph.counts` carries the whole-memory per-type counts and totals, whatever the
        # filter/page kept (REST gap 1) — inside `graph`, not top level (SF-1 trimmed a top-level
        # `counts` array that nothing read; this is a different, small object).
        "graph": graph,
        "types": _type_styles(graph["nodes"]),
        "head": vb["head"],
        "time_range": vb["time_range"],
        "corpus_tokens": vb["corpus_tokens"],
    }
