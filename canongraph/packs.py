"""Domain packs: breadth EARNED per memory (CanonGraph 2.1, Track B1).

A new memory starts from the small universal CORE (topologies/universal.yaml). The kinds of thing
only some memories have — repositories and pull requests, papers and claims, deals and funds,
contracts and clauses, features and releases, goals and habits — live in PACKS
(topologies/packs/*.yaml) and are added when the memory's own documents show them. Why not one
giant ontology: GLiNER2's precision drops as near-synonym types pile up (project vs product vs
topic), so a type that is not needed is not free — it steals spans from the ones that are.

═══ ACTIVATION IS EVIDENCE-DRIVEN, ADDITIVE AND UNDOABLE ═══

  1. DETECT (cheap, deterministic, recall-oriented): a document signals a pack by its FILE (a
     `.py`, a `package.json`, a `.bib`) or by >= 3 DISTINCT textual cues from the pack's list
     ("EBITDA", "term sheet", "valuation" …). A pack is a candidate when >= 2 INDEPENDENT documents
     (content hash) signal it.
  2. GROUND (precision): GLiNER2 re-reads a bounded sample of the signalling documents with the
     core AND the pack's types competing for the same spans. The pack is activated only when at
     least TWO of its types each win >= 5 spans across >= 2 independent documents. A pack whose
     cues are present but whose kinds of thing are not (a business memo that says "features")
     stays off.
  3. APPLY as ONE schema event (`topology_set`, actor `system:auto-schema`, reason
     `pack:enable:<name>`), so a pack is one activity entry and one undo. Undo = `disable` —
     another single event that RETIRES the pack's types (data kept, hidden from extraction), which
     is precise even when later schema changes happened (reverting to the pre-pack spec would
     silently take those with it). Budgeted: at most 3 packs are auto-activated per memory; a
     person can enable or disable any pack explicitly.
"""
from __future__ import annotations

import copy
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

import yaml

logger = logging.getLogger("canongraph.packs")

ACTOR = "system:auto-schema"
MIN_CUES = 3
MIN_SIGNAL_DOCS = 2
MIN_GROUNDED_TYPES = 2
SAMPLE_CHUNKS = 40
DEFAULT_PACK_BUDGET = 3


def _env_int(name: str, default: int) -> int:
    try:
        return max(0, int(os.getenv(name, str(default))))
    except ValueError:
        return default


def pack_budget() -> int:
    return _env_int("CG_AUTO_PACK_BUDGET", DEFAULT_PACK_BUDGET)


# ── loading ─────────────────────────────────────────────────────────────────────────────────

def _pack_dirs() -> List[str]:
    here = os.path.dirname(os.path.abspath(__file__))
    return [os.path.join(here, "topologies", "packs"),                       # package data
            os.path.join(os.path.dirname(here), "topologies", "packs")]      # dev checkout


_CACHE: Dict[str, Dict[str, Any]] = {}


def available() -> List[str]:
    names = set()
    for d in _pack_dirs():
        if os.path.isdir(d):
            names |= {f[:-5] for f in os.listdir(d) if f.endswith(".yaml")}
    return sorted(names)


def load(name: str) -> Dict[str, Any]:
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,40}", name or ""):
        raise ValueError(f"invalid pack name {name!r}")
    if name in _CACHE:
        return copy.deepcopy(_CACHE[name])
    for d in _pack_dirs():
        p = os.path.join(d, f"{name}.yaml")
        if os.path.exists(p):
            with open(p) as fh:
                data = yaml.safe_load(fh)
            data.setdefault("detect", {})
            _CACHE[name] = data
            return copy.deepcopy(data)
    raise ValueError(f"unknown pack {name!r}; available: {', '.join(available())}")


def pack_of_type(type_key: str) -> Optional[str]:
    for n in available():
        if any(e["key"] == type_key for e in load(n).get("entities") or []):
            return n
    return None


def status(topo) -> Dict[str, str]:
    """{pack: active | disabled | partial | inactive} for this memory's effective topology."""
    out = {}
    from .core import CORE_TYPES, CORE_VERTICAL
    core = set(CORE_TYPES) if getattr(topo, "vertical", None) == CORE_VERTICAL else set()
    for n in available():
        # cg80: a pack's type that the universal core already holds (contract, risk) does not
        # make the pack look present
        keys = [e["key"] for e in load(n).get("entities") or [] if e["key"] not in core]
        have = {e.key: e for e in topo.entities if e.key in keys}
        if not have:
            out[n] = "inactive"
        elif len(have) == len(keys) and not any(e.retired for e in have.values()):
            out[n] = "active"
        elif all(e.retired for e in have.values()):
            out[n] = "disabled"
        else:
            out[n] = "partial"
    return out


# ── the spec a change applies ───────────────────────────────────────────────────────────────

def enabled_spec(topo, name: str) -> Tuple[Dict[str, Any], List[str], List[str]]:
    """`(spec, added_types, added_relationships)` — the current spec with the pack's types present
    and active (a previously disabled type is RESTORED, keeping its lineage) and every pack
    relationship whose two ends exist."""
    from .schema_log import spec_of
    pack = load(name)
    spec = spec_of(topo)
    ents = spec.setdefault("entities", [])
    by_key = {e["key"]: e for e in ents}
    added_t: List[str] = []
    for e in pack.get("entities") or []:
        cur = by_key.get(e["key"])
        if cur is None:
            ents.append(copy.deepcopy(e))
            added_t.append(e["key"])
        elif cur.get("retired"):
            cur.pop("retired", None)
            added_t.append(e["key"])
    have = {e["key"] for e in ents}
    rels = spec.setdefault("relationships", [])
    rkeys = {r["key"] for r in rels}
    added_r: List[str] = []
    for r in pack.get("relationships") or []:
        if r["key"] in rkeys or r["from"] not in have or r["to"] not in have:
            continue
        rels.append(copy.deepcopy(r))
        added_r.append(r["key"])
    return spec, added_t, added_r


def disabled_spec(topo, name: str) -> Tuple[Dict[str, Any], List[str]]:
    """`(spec, retired_types)` — the pack's types RETIRED (hidden from extraction; data kept)."""
    from .schema_log import spec_of
    from .core import CORE_TYPES, CORE_VERTICAL
    keys = {e["key"] for e in load(name).get("entities") or []}
    if getattr(topo, "vertical", None) == CORE_VERTICAL:
        keys -= set(CORE_TYPES)      # cg80: a pack never takes a CORE type away (contract, risk)
    spec = spec_of(topo)
    done = []
    for e in spec.get("entities") or []:
        if e["key"] in keys and not e.get("retired"):
            e["retired"] = True
            done.append(e["key"])
    return spec, done


# ── 1. detect ───────────────────────────────────────────────────────────────────────────────

def _compiled(pack: Dict[str, Any]) -> List[re.Pattern]:
    """A cue written in lowercase matches any case ("Gross margin" at the start of a sentence); a
    cue with capitals is an acronym or a proper form ("ARR", "CI", "Dr.") and matches exactly."""
    out = []
    for c in (pack.get("detect") or {}).get("cues") or []:
        bare = re.sub(r"\\.", "", c)
        flags = 0 if any(ch.isupper() for ch in bare) else re.IGNORECASE
        try:
            out.append(re.compile(c, flags))
        except re.error:
            out.append(re.compile(re.escape(c), flags))
    return out


def detect(docs: Sequence[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """`docs` = `[{doc_id, source, source_key, text}]`. Returns per pack
    `{signal_docs: [doc_id], sources: n_independent, why: {doc_id: [signals]}, candidate: bool}`."""
    out: Dict[str, Dict[str, Any]] = {}
    for n in available():
        pack = load(n)
        det = pack.get("detect") or {}
        exts = {x.lower() for x in det.get("extensions") or []}
        names = {x.lower() for x in det.get("filenames") or []}
        cues = _compiled(pack)
        why: Dict[str, List[str]] = {}
        keys = set()
        for d in docs:
            fname = os.path.basename(str(d.get("source") or d.get("doc_id") or "")).lower()
            sig = []
            if os.path.splitext(fname)[1] in exts:
                sig.append(f"file type {os.path.splitext(fname)[1]}")
            if fname in names or os.path.splitext(fname)[0] in names:
                sig.append(f"file {fname}")
            hits = [c.pattern for c in cues if c.search(d.get("text") or "")]
            if len(hits) >= MIN_CUES:
                sig.append(f"{len(hits)} cues")
            if sig:
                why[d["doc_id"]] = sig
                keys.add(d.get("source_key") or d["doc_id"])
        out[n] = {"signal_docs": sorted(why), "sources": len(keys), "why": why,
                  "candidate": len(keys) >= MIN_SIGNAL_DOCS}
    return out


# ── 2. ground ───────────────────────────────────────────────────────────────────────────────

def ground(topo, name: str, chunks: Sequence[Tuple[Dict[str, Any], str]], spotter) -> Dict[str, Any]:
    """Run GLiNER2 with core + pack types over `chunks` ([(chunk, source_key)]); count, per pack
    type, the spans it wins at the find threshold and the independent sources they come from."""
    from . import spotter_schema as ss
    from .topology import Topology
    model = spotter.model()
    if model is None:
        return {"ok": False, "reason": "no extraction model available to ground it", "types": {}}
    spec, added, _r = enabled_spec(topo, name)
    t = Topology.model_validate(spec)
    schema = ss.build_schema(model, t)
    find = spotter.find_threshold()
    keys = [e["key"] for e in load(name).get("entities") or []]
    per: Dict[str, Dict[str, Any]] = {k: {"spans": 0, "sources": set(), "examples": []} for k in keys}
    texts = [c.get("text") or "" for c, _key in chunks]
    many = getattr(spotter, "read_many", None)
    if many is not None:
        # cg31: cached + parallel (canongraph/extract_cache.py, spotter.read_many) — same answers
        from . import extract_cache as _xc
        cache = None
        try:
            from . import server as _srv
            cache = _xc.for_data_dir(getattr(_srv._resolved(), "data_dir", None))
            cache = cache.pinned() if cache is not None else None   # never written across a wipe
        except Exception:  # noqa: BLE001
            cache = None
        raws = many(texts, schema, find, cache)
    else:
        raws = [spotter._raw(t, schema, find) for t in texts]
    for (c, key), raw in zip(chunks, raws):
        if raw is None:
            continue
        for sp in spotter._all_typed_spans(c.get("text") or "", raw):
            k = sp.get("entity_type")
            if k in per and sp.get("confidence", 0) >= find:
                per[k]["spans"] += 1
                per[k]["sources"].add(key)
                if len(per[k]["examples"]) < 5 and sp.get("text") not in per[k]["examples"]:
                    per[k]["examples"].append(sp.get("text"))
    from .auto_schema import min_docs, min_spans
    types = {k: {"spans": v["spans"], "documents": len(v["sources"]), "examples": v["examples"]}
             for k, v in per.items()}
    grounded = [k for k, v in types.items() if v["spans"] >= min_spans() and v["documents"] >= min_docs()]
    return {"ok": len(grounded) >= MIN_GROUNDED_TYPES, "grounded_types": grounded, "types": types,
            "chunks": len(chunks), "threshold": find}


# ── the plan ────────────────────────────────────────────────────────────────────────────────

def auto_packs(log) -> List[str]:
    """Packs auto-activated in this memory (enable events by system:auto-schema, still active)."""
    from .schema_log import state_of
    st = state_of(log)
    topo = st.topology()
    live = status(topo) if topo is not None else {}
    out = []
    for h in st.history:
        r = h.get("reason") or ""
        if h.get("actor") == ACTOR and h.get("applied") and r.startswith("pack:enable:"):
            n = r.split(":")[2].split(" ")[0]
            if live.get(n) in ("active", "partial") and n not in out:
                out.append(n)
    return out


def plan(store, topo, *, spotter=None, chunks=None) -> Dict[str, Any]:
    """Which packs this memory's documents call for. Mutates nothing."""
    if spotter is None:
        from . import spotter as spotter
    from .auto_schema import current_chunks
    t0 = time.monotonic()
    chunks = list(chunks) if chunks is not None else current_chunks(store)
    by_doc: Dict[str, Dict[str, Any]] = {}
    for c, key in chunks:
        d = by_doc.setdefault(c["doc_id"], {"doc_id": c["doc_id"], "source_key": key,
                                            "source": None, "text": []})
        d["text"].append(c.get("text") or "")
    try:
        for v in store.document_versions_all():
            if v["doc_id"] in by_doc and v.get("source"):
                by_doc[v["doc_id"]]["source"] = v["source"]
    except Exception:  # noqa: BLE001
        pass
    docs = [{**d, "text": "\n".join(d["text"])} for d in by_doc.values()]
    det = detect(docs)
    st = status(topo)
    used = auto_packs(store)
    room = max(0, pack_budget() - len(used))
    report: Dict[str, Any] = {"packs": {}, "activate": [], "budget": {
        "limit": pack_budget(), "used": len(used), "left": room}}
    for n in available():
        entry: Dict[str, Any] = {"status": st.get(n), "detected": det[n]["candidate"],
                                 "signal_docs": det[n]["signal_docs"],
                                 "signal_sources": det[n]["sources"]}
        report["packs"][n] = entry
        if st.get(n) != "inactive":
            entry["decision"] = f"already {st.get(n)}"
            continue
        if not det[n]["candidate"]:
            entry["decision"] = "no signal"
            continue
        sample = [(c, k) for c, k in chunks if c["doc_id"] in set(det[n]["signal_docs"])]
        # Round-robin across the signalling documents, bounded.
        rr, seen = [], {}
        for c, k in sample:
            seen.setdefault(c["doc_id"], []).append((c, k))
        i = 0
        while len(rr) < SAMPLE_CHUNKS and any(len(v) > i for v in seen.values()):
            for d in sorted(seen):
                if i < len(seen[d]) and len(rr) < SAMPLE_CHUNKS:
                    rr.append(seen[d][i])
            i += 1
        g = ground(topo, n, rr, spotter)
        entry["grounding"] = g
        if not g["ok"]:
            entry["decision"] = (g.get("reason") or
                                 f"grounded {len(g.get('grounded_types') or [])} of the pack's types "
                                 f"(needs {MIN_GROUNDED_TYPES})")
            continue
        if len(report["activate"]) >= room:
            entry["decision"] = f"over budget ({len(used)} of {pack_budget()} auto packs used)"
            continue
        entry["decision"] = "activate"
        report["activate"].append(n)
    report["seconds"] = round(time.monotonic() - t0, 2)
    return report


# ── 3. apply ────────────────────────────────────────────────────────────────────────────────

def set_pack(r, name: str, enabled: bool, *, apply_fn=None, embedder=None, actor: Optional[str] = None,
             grounding: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Enable (add / restore the pack's types and relationships) or disable (retire its types) as
    ONE `topology_set` event through `schema_ops.apply`. Returns the apply result plus the
    activity `entry` (emitted to auto_schema's listeners)."""
    from . import schema_ops
    from .auto_schema import _emit
    from .schema_log import state_of
    apply_fn = apply_fn or schema_ops.apply
    pack = load(name)
    log, graph = schema_ops._open_backend(r)
    try:
        topo = state_of(log).topology()
    finally:
        graph.close()
        log.close()
    if enabled:
        spec, types, rels = enabled_spec(topo, name)
        if not types and not rels:
            return {"error": f"the {pack.get('label', name)} pack is already active", "code": "no_change"}
        g = grounding or {}
        why = (f"{', '.join(f'{k} ×{v['spans']}' for k, v in (g.get('types') or {}).items() if v['spans'])}"
               if g else "enabled explicitly")
        reason = f"pack:enable:{name} — {len(types)} types, {len(rels)} relations ({why})"
    else:
        spec, types = disabled_spec(topo, name)
        rels = []
        if not types:
            return {"error": f"the {pack.get('label', name)} pack is not active", "code": "no_change"}
        reason = f"pack:disable:{name} — {len(types)} types retired (data kept)"
    out = apply_fn(r, "set_topology", {"spec": spec}, actor=actor or ACTOR, reason=reason,
                   embedder=embedder)
    if out.get("error"):
        return out
    cid = (out.get("change_ids") or [None])[0]
    label = pack.get("label") or name
    entry = {"kind": "auto_schema.pack_added" if enabled else "auto_schema.pack_disabled",
             "memory": getattr(r, "name", None), "pack": name, "label": label,
             "types": types, "relationships": rels, "change_id": cid,
             "undo": {"op": "set_pack", "pack": name, "enabled": not enabled},
             "summary": (f"Added the {label} pack: {len(types)} types, {len(rels)} relations — Undo"
                         if enabled else f"Turned off the {label} pack: {len(types)} types retired "
                                         f"(data kept) — Undo"),
             "grounding": grounding or {},
             "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    _emit(entry)
    return {**out, "entry": entry}
