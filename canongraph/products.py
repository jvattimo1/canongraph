"""Products and systems are not organizations (CanonGraph 2.8).

WHY. Measured by hand on a real 42-document folder (docs/cg2/GRAPH_REVIEW_R4.md): 10 of the 21
wrong-typed nodes were products or systems — most of them the memory subject's own — filed as
organizations (or projects), because the universal core has no product type and the extractor
takes the nearest one. A product filed as an organization then takes organization edges
(competitor_of, customer_of) that are claims about a company.

WHAT.

1. SIGNALS (`signal`, pure). A name reads as a product or system when:
     * its last word is a product noun — "Kestrel API", "Harbor Platform", "Fleet Module",
       "Route Suite", "Ops Dashboard" (`TAILS`);
     * the text calls it one: a product noun right after it ("the Beacon module", "Beacon
       platform"), or "our/its/the company's platform|product|module|solution|tool|app, X";
     * a table's Product / Platform / Module column holds it (the table mapper types it from the
       heading once the type exists);
     * it is on the software-technology list (`gazetteer.is_technology`) and the memory has no
       `technology` type.
   A name that carries a legal form or an organization word ("Ltd", "Group", "Bank") never reads
   as a product, whatever follows it.

2. THE TYPE, ADDITIVELY (`plan`, `add_type`). A memory without `product` gets it — the product
   pack's own `product` definition plus the pack relationships whose ends exist (`owns`,
   `buys`) — as ONE `topology_set` event by `system:auto-schema` (Phase 4, evented and undoable),
   when its own documents ground it: product signals on at least `MIN_NAMES` distinct names in at
   least `MIN_DOCS` documents. Same path, actor and activity entry as an evidence-driven pack, so
   a memory created before 2.8 gets the type the same way on its next batch (or Rebuild graph).
   The product pack, if it is activated later, adds only its other types.

3. RETYPE (server `_identity_pass`, `retype_findings`). Once the memory declares `product`, a
   prose finding (GLiNER2 or pattern) typed organization or project whose name has a signal is
   filed as a product, with `signals.retyped` naming why; a relationship that no longer fits its
   declared endpoints is dropped (it was a claim about a company). An organization node of the
   same name that the engine filed earlier is set aside by the admission pass (`WHY_RETYPED`, the
   reversible `demotion` marker, undoable from the activity feed). Undoing the type change retires
   the type (data kept) and the retype stops.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

TYPE = "product"
PACK = "product"
FROM_TYPES = frozenset({"organization", "project"})
MIN_NAMES = 3
MIN_DOCS = 2
REASON_PREFIX = "type:enable:product"

# The last word of a product's or system's name.
TAILS = frozenset({"api", "apis", "sdk", "platform", "module", "modules", "suite", "app", "apps",
                   "portal", "dashboard", "dashboards", "plugin", "connector", "console",
                   "workbench", "toolkit", "engine"})
_NOUN = r"(?:platform|module|product|app|api|sdk|suite|dashboard|portal|plug-?in|connector|tool|" \
        r"software|solution|system|console|application|offering|service)"
_AFTER = re.compile(r"^\s+" + _NOUN + r"\b")
_BEFORE = re.compile(r"\b(?:our|its|their|the\s+company['’]s|[A-Z][\w&\-]*['’]s?)\s+(?:flagship\s+|core\s+|"
                     r"main\s+|new\s+|proprietary\s+|own\s+|in-house\s+)?" + _NOUN + r"s?\s*[,:(]?\s*"
                     r"(?:called\s+|named\s+|known\s+as\s+)?[\"“]?$", re.IGNORECASE)
# "X is Acme's vessel tracking platform", "X (Long Name) is Acme's surveillance platform",
# "X is a global tracking system": the text says what X IS. An owner ("Acme's") makes any product
# noun count; with a bare article only the nouns a company is not described by do.
_IS_OWNED = re.compile(r"^\s*(?:\([^()\n]{1,60}\)\s*)?(?:is|was|are)\s+(?:[A-Z][\w&\-]*(?:\s+[A-Z][\w&\-]*)"
                       r"{0,2}['’]s?|our|its|their)\s+(?:[\w\-/&]+\s+){0,5}?" + _NOUN + r"s?\b")
_IS_A = re.compile(r"^\s*(?:\([^()\n]{1,60}\)\s*)?(?:is|was)\s+(?:a|an)\s+(?:[\w\-/&]+\s+){0,5}?"
                   r"(?:module|app|api|sdk|dashboard|portal|plug-?in|connector|system|application|"
                   r"software\s+(?:product|tool|module))\b")
# "X delivered via API", "X: packaging, price model and price level", "X add-ons"
_PRODUCT_TALK = re.compile(r"^\s*(?:delivered\s+(?:via|through|as)|add-?ons?\b|licen[cs]es?\b|"
                           r"[:–—-]\s*(?:summary\s+of\s+recommendations\s+for\s+)?packaging\b)",
                           re.IGNORECASE)
# a list under a product heading: "products – A, B and C", "proposed offerings: A, B, and C"
_LIST_HEAD = re.compile(r"\b(?:products?|offerings?|solutions?|modules?|platforms?)\s*(?::|–|—|-|"
                        r"such\s+as|include|includes|including)\s*(?:[^\n.;:]{0,120}?)$",
                        re.IGNORECASE)
# "Acme's ... platform": Acme OWNS a product, so Acme is not one
_OWNER = r"['’]s?\s+(?:[\w\-/&]+\s+){0,5}?" + _NOUN + r"s?\b"
_ORGISH = re.compile(r"\b(?:inc|ltd|llc|plc|gmbh|corp|corporation|limited|bank|group|holdings|"
                     r"partners|capital|university|institute|foundation|association|authority|"
                     r"agency|ministry|council|company|consulting|solutions|systems|technologies|"
                     r"labs|software)\b\.?", re.IGNORECASE)


def enabled() -> bool:
    return (os.getenv("CG_PRODUCT_TYPE") or "on").strip().lower() not in ("0", "off", "false", "no")


def name_signal(name: str, has_technology_type: bool = True) -> Optional[str]:
    """Why `name` itself reads as a product or system — or None."""
    n = " ".join(str(name or "").split())
    if not n or _ORGISH.search(n):
        return None
    words = n.split()
    if len(words) > 1 and words[-1].casefold().strip(".,") in TAILS:
        return f"its name ends in “{words[-1]}”"
    if not has_technology_type:
        from .gazetteer import is_technology
        if is_technology(n):
            return "a software technology (the memory has no technology type)"
    return None


_LEGAL_AFTER = (r",?\s+(?:Ltd|Limited|Inc|Incorporated|LLC|LLP|plc|PLC|GmbH|AG|SA|S\.A|SAS|BV|"
                r"B\.V|NV|AS|ASA|AB|Oy|Pte|Pty|Corp|Corporation|Co)\b")


def owner(text: str, name: str) -> bool:
    """Does `text` write `name` as a COMPANY — the owner of a product ("Acme's tracking
    platform"), or with a legal form ("Acme Ltd")?"""
    return bool(re.search(r"(?<!\w)" + re.escape(name) + _OWNER, text, re.IGNORECASE)
                or re.search(r"(?<!\w)" + re.escape(name) + _LEGAL_AFTER, text))


def context_signal(text: str, start: int, end: int) -> Optional[str]:
    """Why the words around the span [start, end) of `text` call it a product — or None."""
    if _ORGISH.search(text[start:end]):
        return None
    eol = text.find("\n", end)
    after = text[end:eol if eol >= 0 else len(text)][:120]
    m = _AFTER.match(after)
    if m:
        return f"the text calls it a {m.group(0).strip().lower()}"
    if _IS_OWNED.match(after) or _IS_A.match(after):
        return "the text says it is a product or system"
    if _PRODUCT_TALK.match(after):
        return "the text talks about it as a product (delivery, packaging, add-ons)"
    line_start = text.rfind("\n", 0, start) + 1
    before = text[max(line_start, start - 140):start]
    if _BEFORE.search(before[-60:]):
        return "the text calls it a product"
    if _LIST_HEAD.search(before):
        return "listed under a product heading"
    return None


def signal(name: str, text: str = "", spans: Iterable[Tuple[int, int]] = (),
           has_technology_type: bool = True) -> Optional[str]:
    why = name_signal(name, has_technology_type)
    if why:
        return why
    if text and owner(text, name):
        return None                     # it owns a product: an organization
    for a, b in spans:
        why = context_signal(text, a, b)
        if why:
            return why
    return None


def occurrences(text: str, name: str) -> List[Tuple[int, int]]:
    if not name:
        return []
    return [(m.start(), m.end()) for m in
            re.finditer(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text, re.IGNORECASE)]


# ── 2. the type, additively ─────────────────────────────────────────────────────────────────

def declared(topo) -> bool:
    return any(e.key == TYPE and not getattr(e, "retired", False)
               for e in getattr(topo, "entities", []) or [])


def ever_added(log) -> bool:
    """Has this memory ever had the type (now retired, or a person removed it)? Then it is never
    re-added automatically — a person's undo stands."""
    try:
        from .schema_log import state_of
        st = state_of(log)
        topo = st.topology()
        if topo is not None and any(e.key == TYPE for e in topo.entities):
            return True
        return any(str(h.get("reason") or "").startswith(REASON_PREFIX) for h in st.history)
    except Exception:  # noqa: BLE001
        return False


def plan(store, topo) -> Dict[str, Any]:
    """Should this memory get the product type now? `{add: bool, names, documents, examples,
    reason}`. Reads the live organization/project nodes the engine wrote and the documents that
    mention them. Mutates nothing."""
    out: Dict[str, Any] = {"add": False, "names": 0, "documents": 0, "examples": []}
    if not enabled():
        return {**out, "reason": "CG_PRODUCT_TYPE=off"}
    if declared(topo):
        return {**out, "reason": "the memory already has a product type"}
    if ever_added(store):
        return {**out, "reason": "the product type was added before and taken out — not again"}
    types = {e.key for e in getattr(topo, "entities", []) or [] if not getattr(e, "retired", False)}
    if "organization" not in types:
        return {**out, "reason": "no organization type"}
    has_tech = "technology" in types
    import json
    ents = {}
    for r in store.query("SELECT entity_id, entity_type, natural_key, properties, demoted "
                         "FROM entity"):
        if r["entity_type"] not in FROM_TYPES or r["demoted"]:
            continue
        p = r["properties"]
        p = json.loads(p) if isinstance(p, str) else (p or {})
        ents[r["entity_id"]] = str(p.get("name") or r["natural_key"])
    by_doc: Dict[str, Set[str]] = {}
    for r in store.query("SELECT entity_id, doc_id FROM mention"):
        if r["entity_id"] in ents:
            by_doc.setdefault(r["doc_id"], set()).add(r["entity_id"])
    hits: Dict[str, Set[str]] = {}
    why_of: Dict[str, str] = {}
    texts = {}
    owners: Set[str] = set()
    for did in by_doc:
        try:
            texts[did] = (store.get_document(did) or {}).get("text") or ""
        except Exception:  # noqa: BLE001
            texts[did] = ""
    for did, eids in by_doc.items():
        for eid in eids:
            if owner(texts[did], ents[eid]):
                owners.add(ents[eid])
    for did, eids in by_doc.items():
        if did not in texts:
            try:
                texts[did] = (store.get_document(did) or {}).get("text") or ""
            except Exception:  # noqa: BLE001
                texts[did] = ""
        text = texts[did]
        for eid in eids:
            name = ents[eid]
            if name in owners:
                continue
            why = signal(name, text, occurrences(text, name)[:20], has_tech)
            if why:
                hits.setdefault(name, set()).add(did)
                why_of.setdefault(name, why)
    docs = set().union(*hits.values()) if hits else set()
    out.update(names=len(hits), documents=len(docs),
               examples=sorted(hits, key=lambda n: (-len(hits[n]), n))[:5])
    if len(hits) >= MIN_NAMES and len(docs) >= MIN_DOCS:
        out.update(add=True, reason=f"{len(hits)} names read as products in {len(docs)} documents",
                   doc_ids=sorted(docs))
    else:
        out["reason"] = (f"{len(hits)} names in {len(docs)} documents read as products "
                         f"(needs {MIN_NAMES} in {MIN_DOCS})")
    return out


def spec_with_type(topo) -> Tuple[Dict[str, Any], List[str]]:
    """The current spec plus the product pack's `product` type (restored if retired) and the pack
    relationships whose two ends then exist. Returns (spec, added relationship keys)."""
    import copy
    from . import packs
    from .schema_log import spec_of
    pack = packs.load(PACK)
    spec = spec_of(topo)
    ents = spec.setdefault("entities", [])
    cur = next((e for e in ents if e["key"] == TYPE), None)
    if cur is None:
        ents.append(copy.deepcopy(next(e for e in pack["entities"] if e["key"] == TYPE)))
    else:
        cur.pop("retired", None)
    have = {e["key"] for e in ents if not e.get("retired")}
    rels = spec.setdefault("relationships", [])
    rkeys = {r["key"] for r in rels}
    added = []
    for r in pack.get("relationships") or []:
        if TYPE not in (r["from"], r["to"]) or r["key"] in rkeys:
            continue
        if r["from"] in have and r["to"] in have:
            rels.append(copy.deepcopy(r))
            added.append(r["key"])
    return spec, added


def add_type(r, topo, grounding: Dict[str, Any], *, apply_fn=None, embedder=None) -> Dict[str, Any]:
    """Apply the type as ONE `topology_set` event (actor system:auto-schema), and emit the
    activity entry with its undo."""
    import time
    from . import schema_ops
    from .auto_schema import ACTOR, _emit
    apply_fn = apply_fn or schema_ops.apply
    spec, rels = spec_with_type(topo)
    reason = (f"{REASON_PREFIX} — {grounding.get('names')} names read as products or systems in "
              f"{grounding.get('documents')} documents")
    out = apply_fn(r, "set_topology", {"spec": spec}, actor=ACTOR, reason=reason,
                   embedder=embedder)
    if out.get("error"):
        return out
    cid = (out.get("change_ids") or [None])[0]
    _emit({"kind": "auto_schema.type_added", "memory": getattr(r, "name", None), "type": TYPE,
           "label": "Product", "relationships": rels, "change_id": cid,
           "undo": {"op": "undo", "change_id": cid},
           "summary": (f"CanonGraph added the type “Product” — {grounding.get('names')} names "
                       f"in {grounding.get('documents')} documents read as products or systems, "
                       f"not companies. Undo any time."),
           "grounding": {k: v for k, v in grounding.items() if k != "examples"},
           "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    return {**out, "relationships": rels}


# ── 3. retype findings ──────────────────────────────────────────────────────────────────────

def retype_findings(per_chunk, entity_batches: List[Dict], relation_batches: List[Dict],
                    declared_rels: Dict[str, Tuple[str, str]], types: Set[str],
                    rep: Dict[str, Any], keep_org=None) -> int:
    """IN PLACE: prose findings (GLiNER2 / pattern) typed organization or project whose name has a
    product signal become `product` findings; a relationship that no longer fits its declared
    endpoints is dropped. Never a name the document writes as a product's OWNER ("Acme's
    platform"), nor one `keep_org(name)` says the graph holds as a company (connected, or read
    from a table's company column). Returns how many entity findings were retyped."""
    if TYPE not in types or not enabled():
        return 0
    has_tech = "technology" in types
    text_of = []
    for chunk, _found in per_chunk or []:
        text_of.append(chunk.get("text") or "")
    # names a table typed as an organization (an entity column) stay organizations
    table_orgs = {(k["change"].get("entity_key") or "").casefold() for k in entity_batches
                  if k.get("_extractor") == "table" and k["change"].get("entity_type") in FROM_TYPES}
    why_by: Dict[str, Optional[str]] = {}

    def why(name: str) -> Optional[str]:
        if name not in why_by:
            if any(owner(t, name) for t in text_of) or (keep_org is not None and keep_org(name)):
                why_by[name] = None     # it owns a product, or the graph knows it as a company
                return None
            w = name_signal(name, has_tech)
            if w is None:
                for t in text_of:
                    w = signal(name, t, occurrences(t, name)[:20], has_tech)
                    if w:
                        break
            why_by[name] = w
        return why_by[name]

    moved: Dict[Tuple[str, str], str] = {}
    n = 0
    for k in entity_batches:
        ch = k["change"]
        if ch.get("kind") != "entity" or ch.get("entity_type") not in FROM_TYPES:
            continue
        if k.get("_extractor") not in (None, "gliner2", "pattern"):
            continue
        name = ch.get("entity_key") or ""
        if name.casefold() in table_orgs:
            continue
        w = why(name)
        if not w:
            continue
        moved[(ch["entity_type"], name)] = w
        ch["entity_type"] = TYPE
        k["_retyped"] = f"product ({w})"
        n += 1
    if not moved:
        return 0
    kept = []
    for k in relation_batches:
        ch = k["change"]
        changed = False
        for tk, kk in (("from_type", "from_key"), ("to_type", "to_key")):
            if (ch.get(tk), ch.get(kk)) in moved and k.get("_extractor") != "table":
                ch[tk] = TYPE
                changed = True
        if changed and declared_rels.get(ch.get("rel_key")) != (ch.get("from_type"),
                                                                ch.get("to_type")):
            rep["dropped_relations"] = rep.get("dropped_relations", 0) + 1
            continue
        kept.append(k)
    relation_batches[:] = kept
    return n
