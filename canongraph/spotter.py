"""The bundled extraction model — the thing that makes a dropped document build a graph by itself.

WHY THIS EXISTS (D14). The engine deliberately contains no LLM, so `ingest_file` stored a document,
indexed it for search, and proposed nothing. On a machine with no agent wired that produced
searchable text and an EMPTY GRAPH — which is correct behaviour and looks exactly like a broken app.
Every hard problem in the sessions before this one came from the app trying to LAUNCH other
programs: terminal windows, trusted-directory refusals, agents needing to be installed and
authenticated before anything worked. A bundled model removes all of it: no external process, no
auth, offline, and it works on a machine that has never heard of Claude Code.

WHAT IT IS AND IS NOT. GLiNER2 finds what it is ASKED to find. It cannot judge salience and cannot
design a schema (D12/D14/D19) — so it proposes, a human disposes, and the topology is still a
human's decision. What it is very good at is spans: every entity and every relation endpoint comes
back with character offsets that slice the source exactly, which is precisely what CanonGraph's
citations need and what a generative model cannot reliably give.

═══ TWO USES, ONE MODEL ═══

1. EXTRACT against a memory's own topology (`spotter_schema.build_schema`) — the Phase 1 path.
2. PROBE with a broad candidate set to recommend a topology from evidence (D19) — the same model,
   a different schema, and the reason this module takes a schema rather than owning one.

═══ ⚠️ USE THE SCHEMA API. MEASURED. ═══

Declaring types as a bare label list rather than through `create_schema()` made confidence swing
0.219 when unrelated text was appended — enough to flip an auto-accept decision. Through the schema
it is 0.011, and 0.0026 with real descriptions. See D15 (as amended) and D17. Everything here goes
through a schema for that reason.

═══ WHAT THE SPOTTER'S CONFIDENCE IS, AND IS NOT ═══

An agent's confidence is a JUDGEMENT anchored by the handoff prompt ("0.95 = the document states it
outright"). The spotter's is a softmax. They are different quantities that share a name, and D15
says they must not share a threshold. `basis` (D16) exists because a categorical fact — is there a
span that states this? — does not wobble the way a float does.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, Dict, List, Optional

MODEL_NAME = os.getenv("CG_SPOTTER_MODEL", "fastino/gliner2-base-v1")

# Basis, adopted from Graphify (D16). Three states, not two — AMBIGUOUS is the honest answer when
# the model reports the same span under more than one type, which it does and which is information
# rather than noise.
BASIS_EXTRACTED = "extracted"   # a span exists and slices the claim out of the source
BASIS_INFERRED = "inferred"     # derived; no single span states it
BASIS_AMBIGUOUS = "ambiguous"   # the same span was returned under competing types

_MODEL = None
_LOCK = threading.Lock()
_MISSING = object()
_FAILED_AT = 0.0
_LAST_ERROR: Optional[str] = None
_LAST_EXTRACT_ERROR: Optional[str] = None
_log = logging.getLogger(__name__)


# ═══ WHICH RUNTIME RUNS THE MODEL ═══
#
# The SAME checkpoint can run two ways: through the `gliner2` package on torch (~540 MB of torch +
# transformers in the bundle, used for nothing else), or through `gliner_onnx` on onnxruntime +
# tokenizers, which the sidecar already ships for the reranker. MEASURED on 33 corpus chunks x 4
# topologies (scripts/gliner2_onnx_parity.py): identical spans, labels, relations, properties and
# ordering at every threshold tried, max confidence difference 9.3e-06.
#
#   onnx   always ONNX; missing files are a load failure that `status()` names
#   torch  always torch — exactly the behaviour before this switch existed
#   auto   (default) ONNX when its exported files are present and were exported from MODEL_NAME,
#          torch otherwise. A dev machine that never ran the export script is unaffected.
_BACKEND_ENV = "CG_SPOTTER_BACKEND"
_BACKENDS = ("onnx", "torch", "auto")
_LOADED_BACKEND: Optional[str] = None


def requested_backend() -> str:
    """What CG_SPOTTER_BACKEND asks for. An unrecognised value is treated as `auto` rather than
    failing: a typo in an env var should not be the thing that stops extraction."""
    raw = (os.getenv(_BACKEND_ENV) or "auto").strip().lower()
    return raw if raw in _BACKENDS else "auto"


def backend() -> str:
    """The runtime that WILL be used — `onnx` or `torch`. Cheap: stats files, loads nothing."""
    want = requested_backend()
    if want != "auto":
        return want
    try:
        from canongraph import gliner_onnx
        return "onnx" if gliner_onnx.available() and gliner_onnx.files_present() else "torch"
    except Exception:  # noqa: BLE001 - auto must never be the reason torch stops working
        return "torch"


def available() -> bool:
    """True when the extraction model can be imported. Does NOT load it — loading pulls ~830 MB of
    weights and is deferred until something actually extracts."""
    if backend() == "onnx":
        from canongraph import gliner_onnx
        return gliner_onnx.available()
    try:
        import gliner2  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        if os.getenv("CG_DEBUG"):
            print(f"[canongraph] spotter unavailable: {type(exc).__name__}: {exc}")
        return False
    return True


def _load():
    """Import and load the model. Raises on failure; `model()` owns the policy around that."""
    global _LOADED_BACKEND
    if backend() == "onnx":
        from canongraph import gliner_onnx
        m = gliner_onnx.load()
        _LOADED_BACKEND = "onnx"
        return m
    from gliner2 import GLiNER2
    m = GLiNER2.from_pretrained(MODEL_NAME)
    _LOADED_BACKEND = "torch"
    return m


def _retry_after() -> float:
    try:
        return float(os.getenv("CG_SPOTTER_RETRY_S", "300"))
    except ValueError:
        return 300.0


def _record_failure(what: str, exc: BaseException) -> None:
    global _MODEL, _FAILED_AT, _LAST_ERROR
    _MODEL = _MISSING
    _FAILED_AT = time.monotonic()
    _LAST_ERROR = f"{type(exc).__name__}: {exc}"
    # Logged unconditionally. This is the failure a frozen build hits when a native dependency or
    # the weights did not survive packaging — exactly when nobody thought to set CG_DEBUG.
    _log.warning("spotter %s: %s", what, _LAST_ERROR)


def model():
    """The loaded model, or None when it cannot run here.

    None rather than raising, for the same reason the reranker degrades quietly: extraction is an
    enhancement over an ingest that already succeeded. A machine without the model still gets a
    stored, searchable, citable document — it just gets no proposals.

    ⚠️ A FAILURE IS RETRIED, NOT CACHED FOREVER. It used to be: one failed load set `_MISSING` for
    the life of the process, so every later ingest silently returned in 0 s. Now a failure holds
    for `CG_SPOTTER_RETRY_S` (default 300 s) — long enough not to pay a 35 s load attempt on every
    ingest, short enough that a transient failure heals without a restart — and `status()` names
    the cause."""
    global _MODEL, _LAST_ERROR
    if _MODEL is not None and _MODEL is not _MISSING:
        return _MODEL
    with _LOCK:
        if _MODEL is not None and _MODEL is not _MISSING:
            return _MODEL
        if _MODEL is _MISSING and time.monotonic() - _FAILED_AT < _retry_after():
            return None
        if not available():
            what = ("onnxruntime/tokenizers could not be imported" if backend() == "onnx"
                    else "gliner2 could not be imported")
            _record_failure("unavailable", ImportError(what))
            return None
        try:
            _MODEL = _load()
        except Exception as exc:  # noqa: BLE001
            _record_failure("failed to load", exc)
            return None
        _LAST_ERROR = None
        return _MODEL


def status() -> Dict[str, Any]:
    """What the app and `/ready` can show: is extraction live, and if not, why."""
    loaded = _MODEL is not None and _MODEL is not _MISSING
    return {"model": MODEL_NAME, "loaded": loaded, "last_error": _LAST_ERROR,
            "last_extract_error": _LAST_EXTRACT_ERROR,
            # The runtime actually loaded, or the one a load would use now.
            "backend": _LOADED_BACKEND if loaded and _LOADED_BACKEND else backend(),
            "requested_backend": requested_backend()}


def _verified_span(text: str, item: Dict) -> Optional[Dict]:
    """A span, ONLY if it actually slices the claim out of the source.

    ⚠️ THIS IS THE LOAD-BEARING CHECK IN THE MODULE. The whole reason to prefer an extraction model
    over a generative one is that its offsets are real. An offset that does not select the text it
    claims to is worse than no offset, because it becomes a citation that looks like proof and
    quotes the wrong sentence. Verified here, once, so nothing downstream has to trust it."""
    start, end = item.get("start"), item.get("end")
    surface = item.get("text")
    if start is None or end is None or not surface:
        return None
    try:
        start, end = int(start), int(end)
    except (TypeError, ValueError):
        return None
    if not (0 <= start < end <= len(text)) or text[start:end] != surface:
        return None
    return {"text": surface, "start": start, "end": end,
            "confidence": float(item.get("confidence") or 0.0)}


def _raw(text: str, schema, threshold: float):
    """One forward pass. Returns the model's raw dict, or None when it cannot run.

    Private and shared so `extract()` genuinely means ONE pass (D18) — an earlier version of this
    module had `extract()` call `entities()` and `relations()`, each of which ran the model, which
    is two passes and lets the two disagree about which spans exist. The docstring claimed one."""
    global _LAST_EXTRACT_ERROR
    m = model()
    if m is None or not text:
        return None
    try:
        return m.extract(text, schema, threshold=threshold,
                         include_spans=True, include_confidence=True)
    except Exception as exc:  # noqa: BLE001
        _LAST_EXTRACT_ERROR = f"{type(exc).__name__}: {exc}"
        _log.warning("spotter extraction failed on one chunk: %s", _LAST_EXTRACT_ERROR)
        return None


def _entities_from(text: str, raw: Dict) -> List[Dict]:
    """Typed spans, each verified against the source.

    Every returned item carries `basis`: EXTRACTED because a verified span exists, or AMBIGUOUS
    when the identical span came back under more than one type. An entity the model reports at two
    types is not two facts — it is one uncertainty, and flattening it to two proposals would put a
    contradiction in the review queue dressed as two discoveries."""
    found: List[Dict] = []
    for entity_type, items in (raw.get("entities") or {}).items():
        for item in items or []:
            if not isinstance(item, dict):
                continue                      # format_results=False shape; no span, unusable
            span = _verified_span(text, item)
            if span:
                found.append({**span, "entity_type": entity_type,
                              "basis": BASIS_EXTRACTED})

    by_span: Dict[tuple, List[Dict]] = {}
    for f in found:
        by_span.setdefault((f["start"], f["end"]), []).append(f)
    for group in by_span.values():
        if len(group) > 1:
            competing = sorted({g["entity_type"] for g in group})
            for g in group:
                g["basis"] = BASIS_AMBIGUOUS
                g["competing_types"] = competing
    return _drop_nested(found)


def _drop_nested(found: List[Dict]) -> List[Dict]:
    """Drop a finding whose span sits INSIDE another finding of the SAME type.

    ⚠️ THE FIRST THING A REAL DOCUMENT DID. One sentence produced both "Project Bluefin" and
    "Bluefin", each typed `project`, each with a perfectly valid span — so both became proposals and
    the review queue held two rows for one thing. Phase 0.5's resolution folds a variant onto an
    entity the graph ALREADY holds, but on a fresh memory there is nothing to fold onto. This is the
    duplicate arriving from ONE caller rather than two, which resolution was never going to catch.

    THE LONGER SPAN WINS, because it is the more specific reading: "Project Bluefin" names the thing
    and "Bluefin" is a fragment of that name. On an exact-length tie the higher confidence wins, and
    the whole comparison is deterministic so a document yields the same set every run.

    ⚠️ SAME TYPE ONLY. Two DIFFERENT types over overlapping spans is genuine ambiguity — the model
    saying it is unsure — and that is handled above by marking both AMBIGUOUS. Suppressing across
    types here would silently pick a winner in a disagreement the reviewer should see.

    Nesting, not mere overlap: partial overlaps ("Acme Corp" and "Corp Holdings") are usually two
    real mentions, and discarding one would lose a fact. Containment is the case where one reading
    is unambiguously a fragment of the other."""
    keep: List[Dict] = []
    for f in found:
        swallowed = any(
            g is not f
            and g["entity_type"] == f["entity_type"]
            and g["start"] <= f["start"] and f["end"] <= g["end"]
            and (g["end"] - g["start"], g["confidence"]) > (f["end"] - f["start"], f["confidence"])
            for g in found)
        if not swallowed:
            keep.append(f)
    return keep


def _typed(spans: List[Dict], start: int, end: int) -> Optional[str]:
    """The entity_type extracted at exactly this span, if any. Used to check an edge's endpoints
    against the topology's declared from/to types."""
    for s in spans:
        if s["start"] == start and s["end"] == end:
            return s.get("entity_type")
    return None


def _all_typed_spans(text: str, raw: Dict) -> List[Dict]:
    """EVERY verified entity span the pass returned, at any confidence the pass reported and
    before same-type nesting is dropped — the evidence an endpoint's TYPE is read from.

    ⚠️ WHY THE ACCEPTED ENTITY LIST IS THE WRONG THING TO TYPE ENDPOINTS AGAINST (Phase 3a,
    measured on a real five-document memory: "Harbor Route (metric) measures 70% of recurring
    revenue (organization)"). The pass runs at the RELATION bar (0.6) and entities are then cut at
    the ENTITY bar (0.85). An endpoint the model typed `organization` at 0.8 therefore vanished from
    the list the type check consulted, read as UNKNOWN, and was waved through under the relation's
    DECLARED type — the check was blind to exactly the typings it most needed. The model's
    lower-confidence reading of a span is still its reading of that span's type."""
    out: List[Dict] = []
    for entity_type, items in (raw.get("entities") or {}).items():
        for item in items or []:
            if isinstance(item, dict):
                span = _verified_span(text, item)
                if span:
                    out.append({**span, "entity_type": entity_type})
    return out


def _endpoint_types(spans: List[Dict], start: int, end: int) -> set:
    """Types the entity pass gave this endpoint: spans EQUAL to it, or containing it, or contained
    in it. Containment matters: head "Harbor Route" inside an `organization` span "Harbor Route
    Capital" is typed by that span — an exact-offset match (`_typed`) never saw it."""
    return {s["entity_type"] for s in spans
            if (s["start"] <= start and end <= s["end"]) or (start <= s["start"] and s["end"] <= end)}


def _sentence_span(text: str, start: int, end: int, cap: int = 600) -> tuple:
    """The sentence(s) holding [start, end): widened left to just after the previous sentence end
    (". ", "! ", "? ", a blank line or a newline) and right through the next one. When that
    would exceed `cap` characters, the minimal span covering both endpoints is returned instead —
    a citation should quote the claim, not the page."""
    import re as _re
    a = start
    while a > 0:
        if text[a - 1] == "\n" or (a >= 2 and text[a - 2] in ".!?" and text[a - 1].isspace()):
            break
        a -= 1
    m = _re.compile(r"[.!?](?=\s|$)|\n").search(text, end)
    b = (m.start() if m.group(0) == "\n" else m.end()) if m else len(text)
    if b - a > cap:
        return start, end
    while a < start and text[a].isspace():
        a += 1
    return a, b


def _attach_properties(text: str, raw: Dict, ents: List[Dict]) -> None:
    """Attach `.structure()` field values to the entity each one describes. Mutates `ents`.

    ⚠️ THE MODEL RETURNS PROPERTIES AS A FLAT LIST PER TYPE, NOT PER ENTITY.
    `person: [{role: "tech lead"}, {role: "data engineer"}]` — with no statement of WHICH person.
    Attaching them positionally would be a guess that silently mislabels people the moment the
    model returns them in a different order than it found the names, which is a wrong fact that
    looks exactly like a right one.

    THE SPANS RESOLVE IT. Every field value carries character offsets, and so does every entity.
    A property describes the nearest PRECEDING entity of its own type: "Dana Reyes is the tech
    lead" puts `role` at 18-27 and `Dana Reyes` at 0-10. That is not a guess about order, it is a
    fact about the sentence.

    NEAREST PRECEDING, not nearest: "Marcus Villalobos is the data engineer" would otherwise let a
    role attach forward to whoever is named next. Prose puts the attribute after the subject.

    A property with no preceding entity of its type is DROPPED rather than attached to whatever is
    closest — an orphan value is not evidence about anyone in particular."""
    for entity_type, records in (raw or {}).items():
        if entity_type in ("entities", "relation_extraction") or not isinstance(records, list):
            continue
        candidates = sorted((e for e in ents if e["entity_type"] == entity_type),
                            key=lambda e: e["start"])
        if not candidates:
            continue
        for record in records:
            if not isinstance(record, dict):
                continue
            for field, value in record.items():
                if not isinstance(value, dict) or value.get("start") is None:
                    continue
                span = _verified_span(text, value)
                if not span:
                    continue
                owner = None
                for e in candidates:
                    if e["start"] < span["start"]:
                        owner = e
                    else:
                        break
                if owner is not None:
                    owner.setdefault("properties", {})[field] = span["text"]
                    owner.setdefault("property_spans", {})[field] = (span["start"], span["end"])


def _paragraphs(text: str) -> List[tuple]:
    """`[(start, end)]` of the blank-line-separated paragraphs of `text` (the whole text when it
    has none)."""
    import re as _re
    out, pos = [], 0
    for m in _re.finditer(r"\n\s*\n", text):
        if m.start() > pos:
            out.append((pos, m.start()))
        pos = m.end()
    if pos < len(text):
        out.append((pos, len(text)))
    return out or [(0, len(text))]


def _properties_by_paragraph(text: str, property_schema, threshold: float,
                             ents: List[Dict]) -> None:
    """The property pass, run PER PARAGRAPH that names an entity, not once over the chunk.

    ⚠️ MEASURED ON THE REAL MODEL (Phase 3a), on the e2e corpus's customer-call transcript: over the
    whole 1,100-character chunk, "Daniel Ferreira, whom he described as Harbor's Chief Operating
    Officer" came back as `role` at 0.634 — below the 0.85 bar, so the role was silently dropped and
    a CFO-vs-COO disagreement across two documents could never surface. Over just its paragraph the
    same span scores 0.998. Structure fields are read in context, and a long chunk dilutes it.

    A value is attached only to an entity IN THE SAME PARAGRAPH (nearest preceding, as before), so
    a role cannot drift onto the last person named two paragraphs up. The pass is cheap (measured
    ~0.06 s per call), and paragraphs naming no entity are skipped entirely. A chunk that is one
    paragraph runs exactly the single pass it always did."""
    for a, b in _paragraphs(text):
        inside = [e for e in ents if a <= e["start"] and e["end"] <= b]
        if not inside:
            continue
        seg = text[a:b]
        raw = _raw(seg, property_schema, threshold)
        if not raw:
            continue
        if a:
            raw = _shift_properties(raw, a)
        _attach_properties(text, raw, inside)


def _shift_properties(raw: Dict, by: int) -> Dict:
    out: Dict = {}
    for etype, records in (raw or {}).items():
        if not isinstance(records, list):
            out[etype] = records
            continue
        shifted = []
        for rec in records:
            if not isinstance(rec, dict):
                shifted.append(rec)
                continue
            nr = {}
            for field, v in rec.items():
                if isinstance(v, dict) and v.get("start") is not None and v.get("end") is not None:
                    v = {**v, "start": int(v["start"]) + by, "end": int(v["end"]) + by}
                nr[field] = v
            shifted.append(nr)
        out[etype] = shifted
    return out


def _relations_from(text: str, raw: Dict, ents: List[Dict] = None,
                    endpoints: Dict = None) -> List[Dict]:
    """Typed relations, with BOTH endpoints verified against the source.

    A relation whose endpoints do not both verify is dropped entirely rather than returned
    half-cited — an edge with one real span and one invented one is the least honest thing this
    module could produce.

    ⚠️ SELF-RELATIONS ARE REFUSED. D14 measured "CEO of" (as opposed to "is CEO of") producing a
    nonsense VELCO->VELCO self-relation at 0.83 confidence — high enough to auto-accept. An edge
    from a thing to itself is never a fact, and it is cheap to detect."""
    out: List[Dict] = []
    for rel_key, items in (raw.get("relation_extraction") or {}).items():
        for item in items or []:
            if not isinstance(item, dict):
                continue
            head = _verified_span(text, item.get("head") or {})
            tail = _verified_span(text, item.get("tail") or {})
            if not head or not tail:
                continue
            if (head["start"], head["end"]) == (tail["start"], tail["end"]):
                continue                       # self-relation: never a fact
            # ⚠️ TYPE CONSTRAINTS, WHICH THE MODEL DOES NOT ENFORCE. GLiNER2 matches relation
            # NAMES against spans and has no idea `knows` is declared person -> person. Measured on
            # one sentence: three of six extracted relations were edges the topology forbids, and
            # one arrived at 0.987 — high enough to auto-accept. The topology already knew they
            # were impossible; nothing was asking it.
            #
            # Skipped ENTIRELY when the caller passes no endpoint map, so a probe schema (D19),
            # whose relation names do not correspond to any declared topology, still works.
            got_from = _typed(ents or [], head["start"], head["end"])
            got_to = _typed(ents or [], tail["start"], tail["end"])
            if endpoints and rel_key in endpoints:
                want_from, want_to = endpoints[rel_key]
                # Only REJECT on a positive mismatch. An endpoint whose type we could not determine
                # is unknown, not wrong — dropping those would silently discard real edges whenever
                # the entity pass and the relation pass disagreed about a span.
                #
                # "Determine" now means EVERYTHING the pass said about that span (`_all_typed_spans`
                # — every confidence, equal OR overlapping spans), not only the entities that
                # cleared the entity bar at exactly the same offsets. An endpoint typed ONLY as
                # something else is typed-but-wrong and is dropped; one also typed as the declared
                # type is kept (the model offered that reading); one never typed stays unknown.
                typed = _all_typed_spans(text, raw)
                t_from = _endpoint_types(typed, head["start"], head["end"])
                t_to = _endpoint_types(typed, tail["start"], tail["end"])
                if (want_from and t_from and want_from not in t_from) or \
                   (want_to and t_to and want_to not in t_to):
                    continue
                got_from = got_from or (want_from if want_from in t_from else None)
                got_to = got_to or (want_to if want_to in t_to else None)
            out.append({
                "rel_key": rel_key, "head": head, "tail": tail,
                # `validate_change` requires from_type/to_type on a relationship. Prefer the
                # DECLARED endpoint types over the observed ones: the constraint check above has
                # already established they agree where both are known, and the declaration is the
                # authority — an observed type is what the model happened to say.
                "from_type": (endpoints.get(rel_key) or (None, None))[0] if endpoints else got_from,
                "to_type": (endpoints.get(rel_key) or (None, None))[1] if endpoints else got_to,
                # The pair's confidence is the WEAKER end. An edge is only as believable as its
                # least believable endpoint, and averaging would let a certain head carry an
                # uncertain tail over an acceptance threshold.
                "confidence": min(head["confidence"], tail["confidence"]),
                "basis": BASIS_EXTRACTED,
            })
    return out


def extract(text: str, schema, threshold: float = 0.5,
            endpoints: Optional[Dict] = None,
            property_schema=None) -> Dict[str, Any]:
    """Entities, relations and (optionally) properties.

    ⚠️ TWO PASSES, NOT ONE — D18 SUPERSEDED BY MEASUREMENT. Entities and relations resolve from a
    single shared pass, so they cannot disagree about which spans exist. PROPERTIES need their own,
    because structure blocks on an entity schema SUPPRESS ENTITY EXTRACTION ENTIRELY past four of
    them (see `spotter_schema.build_property_schema` for the numbers). Asking for properties in one
    schema would have returned zero entities.

    `property_schema` is optional: omit it and this behaves exactly as before, one pass."""
    # ONE forward pass at the LOWER of the two bars, then each half filtered at its own. Running
    # the model twice at different thresholds would double the cost to reproduce a filter that is
    # free to apply afterwards.
    rel_bar = relation_find_threshold()
    raw = _raw(text, schema, min(threshold, rel_bar))
    if raw is None:
        return {"entities": [], "relations": [], "available": False}
    ents = [e for e in _entities_from(text, raw) if e["confidence"] >= threshold]
    if property_schema is not None and ents:
        _properties_by_paragraph(text, property_schema, threshold, ents)
    rels = [r for r in _relations_from(text, raw, ents, endpoints)
            if r["confidence"] >= rel_bar]
    return {"entities": ents, "relations": rels, "available": True}


def _raw_many(texts: List[str], schema, threshold: float, cache=None,
              stats: Optional[Dict] = None, tag: str = "",
              cache_only: bool = False) -> List[Optional[Dict]]:
    """`[_raw(t, schema, threshold) for t in texts]`, with the encoder batched across texts when
    the loaded model can (`GLiNER2Onnx.extract_many`). A batch that fails is retried one text at
    a time, so one bad chunk degrades exactly as it did before (that chunk's None, logged).

    `cache` (canongraph/extract_cache.Cache): a text this model already read under this exact
    schema and threshold is answered from it instead of the model (`stats` counts both)."""
    m = model()
    if m is None:
        return [None] * len(texts)
    idx = [i for i, t in enumerate(texts) if t]
    out: List[Optional[Dict]] = [None] * len(texts)
    if not idx:
        return out
    keys: Dict[int, str] = {}
    if cache is not None:
        from . import extract_cache as _xc
        mid, sig = _xc.model_identity(), _xc.schema_signature(schema)
        keys = {i: _xc.key(mid, sig, threshold, texts[i]) for i in idx}
        got = cache.get_many(sorted(set(keys.values())))
        todo = []
        for i in idx:
            if keys[i] in got:
                out[i] = got[keys[i]]
            else:
                todo.append(i)
        if stats is not None:
            stats[tag + "reused"] = stats.get(tag + "reused", 0) + len(idx) - len(todo)
            k = tag + ("unread" if cache_only else "read")
            stats[k] = stats.get(k, 0) + len(todo)
        idx = todo
        if not idx or cache_only:       # cg165: cache_only — what was never answered stays None
            return out
    elif cache_only:
        return out
    elif stats is not None:
        stats[tag + "read"] = stats.get(tag + "read", 0) + len(idx)
    sink = None
    if cache is not None:
        # cg165: answers are REMEMBERED AS THEY ARE PRODUCED, not once the whole slice is read. A
        # worker replaced half-way through a long document (memory, the OS) used to lose every
        # answer of the document; now the next worker reads only what was never answered.
        pending: Dict[str, Any] = {}
        last = [time.monotonic()]

        def sink(i: int, r, final: bool = False) -> None:
            if r is not None:
                pending[keys[i]] = r
            if pending and (final or len(pending) >= CACHE_FLUSH_EVERY
                            or time.monotonic() - last[0] >= CACHE_FLUSH_S):
                cache.put_many(dict(pending))
                pending.clear()
                last[0] = time.monotonic()
    try:
        _model_read(m, texts, schema, threshold, idx, out, sink)
    finally:
        if sink is not None:
            sink(-1, None, final=True)
    return out


# cg165: how often answers reach the cache while a slice is read (answers, seconds)
CACHE_FLUSH_EVERY = 8
CACHE_FLUSH_S = 5.0


def _accepts(fn, name: str) -> bool:
    try:
        import inspect
        return name in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


def _model_read(m, texts, schema, threshold, idx, out, sink=None) -> None:
    global _LAST_EXTRACT_ERROR
    # a class attribute, not `getattr(m, ...)`: a stand-in model answering any attribute (tests'
    # fakes) is read one text at a time, as before
    many = getattr(m, "extract_many", None) if callable(
        getattr(type(m), "extract_many", None)) else None
    if many is not None and len(idx) > 1:
        try:
            kw = {}
            if sink is not None and _accepts(many, "on_result"):
                kw["on_result"] = lambda k, r: sink(idx[k], r)
            got = many([(texts[i], schema) for i in idx], threshold=threshold,
                       include_spans=True, include_confidence=True, **kw)
            for i, r in zip(idx, got):
                out[i] = r
                if sink is not None and not kw:
                    sink(i, r)
            return
        except Exception as exc:  # noqa: BLE001 — fall back to one at a time, below
            _LAST_EXTRACT_ERROR = f"{type(exc).__name__}: {exc}"
            _log.warning("spotter batch failed, reading its chunks one at a time: %s",
                         _LAST_EXTRACT_ERROR)
    for i in idx:
        if out[i] is not None:          # answered by the batch before it failed
            continue
        out[i] = _raw(texts[i], schema, threshold)
        if sink is not None:
            sink(i, out[i])


def _cores() -> int:
    return os.cpu_count() or 1


def _core_width() -> int:
    """The width the cores allow: 6 on a machine with 16+ cores, 3 below that (cg31, measured)."""
    return 6 if _cores() >= 16 else 3


def _env_mb(name: str, default: float) -> float:
    try:
        v = float(os.getenv(name) or default)
        return v if v > 0 else default
    except ValueError:
        return default


# cg157: what one concurrent GLiNER2 read costs, and the rest of the worker. FROM cg31's
# measurement (docs/cg2/EXTRACT_PERF.md section 4: 1 / 3 / 6 probes at once -> 2.2 / 3.7 / 6.1 GB,
# i.e. ~0.85 GB a read over a ~1.4 GB base) on ~1,000-token prompts. A longer prompt costs more
# (attention grows with the square of its length), which is why the worker's own resident size
# is checked too (`_rss_cap`).
CALL_MB_DEFAULT = 850.0
BASE_MB_DEFAULT = 1400.0
BUDGET_SHARE_DEFAULT = 0.25


def memory_budget_mb() -> Optional[float]:
    """The extract worker's memory budget: `CG_EXTRACT_MEM_BUDGET_MB`, else
    `CG_EXTRACT_MEM_SHARE` (default 0.25) of physical memory; None when neither is known."""
    raw = (os.getenv("CG_EXTRACT_MEM_BUDGET_MB") or "").strip()
    if raw:
        try:
            if float(raw) > 0:
                return float(raw)
        except ValueError:
            pass
    from . import sysmem
    phys = sysmem.system().get("physical")
    if not phys:
        return None
    try:
        share = float(os.getenv("CG_EXTRACT_MEM_SHARE") or BUDGET_SHARE_DEFAULT)
    except ValueError:
        share = BUDGET_SHARE_DEFAULT
    share = min(1.0, max(0.05, share))
    return phys / sysmem.MB * share


def _memory_width(budget_mb: Optional[float]) -> int:
    """Concurrent reads that fit the budget: (budget - base) / per-read cost, at least 1."""
    if budget_mb is None:
        return 8
    call = _env_mb("CG_SPOTTER_CALL_MB", CALL_MB_DEFAULT)
    base = _env_mb("CG_SPOTTER_BASE_MB", BASE_MB_DEFAULT)
    return max(1, int((budget_mb - base) // call))


# Stepped down while this process runs (never up): the onnxruntime arena keeps what a wide read
# took, so once the worker is over its budget a narrower width only stops it growing; giving the
# memory back is the lane's recycling (bgworker). A fresh worker starts from the computed width.
_RSS_CAP: Optional[int] = None
_LAST_WIDTH: Dict[str, Any] = {}
_WIDTH_LOCK = threading.Lock()


def _rss_cap(budget_mb: Optional[float], width: int) -> Optional[int]:
    global _RSS_CAP
    if budget_mb is None:
        return _RSS_CAP
    from . import sysmem
    rss = sysmem.rss_mb()
    with _WIDTH_LOCK:
        if rss is not None and rss > budget_mb:
            cur = width if _RSS_CAP is None else min(_RSS_CAP, width)
            _RSS_CAP = max(1, cur - 1)
        return _RSS_CAP


def width_decision() -> Dict[str, Any]:
    """The last `parallel_width` decision in this process (for logs and the job report)."""
    with _WIDTH_LOCK:
        return dict(_LAST_WIDTH)


def parallel_width() -> int:
    """Texts read at once: `CG_SPOTTER_PARALLEL`, else, in the extract worker process, the
    narrowest of
      * the cores: 6 on a machine with 16+ cores and 3 below that (cg31);
      * the memory budget (cg157): `memory_budget_mb()` (25% of physical memory) less the worker's
        base, divided by one read's cost (`CG_SPOTTER_CALL_MB`, 850);
      * the system's memory pressure (`sysmem.pressure`): halved under "warn", 1 under "critical";
      * a cap stepped down by one each time this worker is found above its budget at a document
        boundary (it is called once per document);
    and 1 everywhere else. Never below 1. The output is the same at any width (the chunks are
    read independently and taken back in order; tests/test_extraction_jobs.py pins it).

    MEASURED (cg31, docs/cg2/EXTRACT_PERF.md, 18-core M-series, 96 recorded real calls, three
    rounds): six concurrent calls with 3 intra-op threads each read 15-25% faster than cg29's
    three calls on ORT's default pool (one per core each, oversubscribed), with bit-identical
    output. Batching several chunks into one encoder call was no faster on these ~900-token
    prompts. Below 16 cores nothing was measured, so cg29's 3 stands. cg157: six at once held
    9.4 GB on a 36 GB Mac whose swap was nearly full; the memory terms are what stop that."""
    width = _parallel_width()
    try:                      # cg165: the width bounds the PROCESS's encoder reads, not one pool
        from . import readgate
        readgate.resize(width)
    except Exception:  # noqa: BLE001
        pass
    return width


def _parallel_width() -> int:
    raw = (os.getenv("CG_SPOTTER_PARALLEL") or "").strip()
    if raw:
        try:
            return max(1, min(8, int(raw)))
        except ValueError:
            pass
    if (os.getenv("CG_WORKER_LANE") or "").strip() != "extract":
        return 1
    cores = _core_width()
    try:
        from . import sysmem
        budget = memory_budget_mb()
        mem = _memory_width(budget)
        press = sysmem.pressure()
    except Exception:  # noqa: BLE001 — a reading that fails leaves the cores' width
        _log.debug("memory reading for the spotter width failed", exc_info=True)
        return cores
    width = min(cores, mem)
    if press == "warn":
        width = max(1, width // 2)
    elif press == "critical":
        width = 1
    try:
        cap = _rss_cap(budget, width)
    except Exception:  # noqa: BLE001
        cap = None
    if cap is not None:
        width = min(width, cap)
    width = max(1, width)
    decision = {"width": width, "cores": cores, "memory": mem, "pressure": press,
                "rss_cap": cap, "budget_mb": None if budget is None else round(budget)}
    with _WIDTH_LOCK:
        changed = _LAST_WIDTH.get("width") != width
        _LAST_WIDTH.clear()
        _LAST_WIDTH.update(decision)
    if changed:
        _log.info("spotter width %s (cores %s, memory %s, pressure %s, cap %s)",
                  width, cores, mem, press, cap)
        try:                  # cg159: the worker's engine log (engine-worker-extract.log)
            from . import enginelog
            enginelog.event("read_width", width=width, cores=cores, memory=mem, pressure=press,
                            cap=-1 if cap is None else cap,
                            budget_mb=-1 if budget is None else round(budget))
        except Exception:  # noqa: BLE001
            pass
    return width


def probe_width() -> int:
    """Texts the whole-memory passes (auto_schema, packs) read at once: `CG_SPOTTER_PROBE_PARALLEL`,
    else `parallel_width()` capped at 3. MEASURED (docs/cg2/EXTRACT_PERF.md): their probe schemas
    make the longest prompts, and peak RSS grows ~0.85 GB per concurrent read — 2.2 / 3.7 / 6.1 GB
    at 1 / 3 / 6. Three keeps the worker's peak at main's (~3.5 GB) and still reads 2-3x faster
    than main's one at a time."""
    raw = (os.getenv("CG_SPOTTER_PROBE_PARALLEL") or "").strip()
    if raw:
        try:
            return max(1, min(8, int(raw)))
        except ValueError:
            pass
    return min(parallel_width(), 3)


def intra_op_threads() -> int:
    """onnxruntime intra-op threads for the GLiNER2 sessions: `CG_SPOTTER_THREADS`, else
    `CG_ONNX_THREADS`, else — in the extract worker on 16+ cores — cores / the cores' width (so
    the concurrent calls share the machine instead of each claiming every core); else 0,
    onnxruntime's default (one per core). cg157: the cores' width, not `parallel_width()`: the
    sessions are made once, and a width narrowed for memory at load time must not leave them
    with more threads than the machine has once the width is back."""
    for env in ("CG_SPOTTER_THREADS", "CG_ONNX_THREADS"):
        try:
            v = int(os.getenv(env, "0") or 0)
        except ValueError:
            v = 0
        if v > 0:
            return v
    if (os.getenv("CG_WORKER_LANE") or "").strip() == "extract" and _cores() >= 16:
        raw = (os.getenv("CG_SPOTTER_PARALLEL") or "").strip()
        try:
            width = max(1, min(8, int(raw))) if raw else _core_width()
        except ValueError:
            width = _core_width()
        return max(2, _cores() // width)
    return 0


def read_many(texts: List[str], schema, threshold: float, cache=None,
              width: Optional[int] = None) -> List[Optional[Dict]]:
    """`[_raw(t, schema, threshold) for t in texts]` — answered from `cache` where it can, the
    rest read `width` at a time (`probe_width`). Order kept. For the whole-memory passes that
    probe many chunks with one schema (auto_schema, packs)."""
    width = probe_width() if width is None else max(1, width)
    if width <= 1 or len(texts) <= 1:
        return _raw_many(texts, schema, threshold, cache)
    if hasattr(schema, "build"):
        schema.build()                          # finish the builder once, before sharing it
    from concurrent.futures import ThreadPoolExecutor
    parts = [list(range(i, len(texts), width)) for i in range(width)]
    out: List[Optional[Dict]] = [None] * len(texts)
    with ThreadPoolExecutor(max_workers=width, thread_name_prefix="cg-read") as ex:
        got = list(ex.map(lambda ix: _raw_many([texts[i] for i in ix], schema, threshold, cache),
                          parts))
    for ix, part in zip(parts, got):
        for i, r in zip(ix, part):
            out[i] = r
    return out


def extract_many(texts: List[str], schema, threshold: float = 0.5,
                 endpoints: Optional[Dict] = None,
                 property_schema=None, cache=None,
                 stats: Optional[Dict] = None,
                 cache_only: bool = False) -> List[Dict[str, Any]]:
    """`[extract(t, schema, threshold, endpoints, property_schema) for t in texts]` (cg31) — the
    same two passes, each run over EVERY text at once so the model can batch its encoder: first
    the entity/relation pass over all texts, then the property pass over every paragraph (of any
    text) that names an entity. Each text's result is built by the same functions `extract` uses,
    in the same order, so the only difference from the one-text path is the encoder's float
    rounding under padding (see `gliner_onnx.GLiNER2Onnx.extract_many`). `cache_only` (cg165):
    no model read at all — a text the cache cannot answer comes back `available: False`."""
    rel_bar = relation_find_threshold()
    raws = _raw_many(texts, schema, min(threshold, rel_bar), cache, stats, "chunks_", cache_only)
    ents_by: List[Optional[List[Dict]]] = []
    for text, raw in zip(texts, raws):
        ents_by.append(None if raw is None else
                       [e for e in _entities_from(text, raw) if e["confidence"] >= threshold])
    if property_schema is not None:
        segs, where = [], []
        for k, (text, ents) in enumerate(zip(texts, ents_by)):
            if not ents:
                continue
            for a, b in _paragraphs(text):
                inside = [e for e in ents if a <= e["start"] and e["end"] <= b]
                if inside:
                    segs.append(text[a:b])
                    where.append((k, a, inside))
        praws = (_raw_many(segs, property_schema, threshold, cache, stats, "paragraphs_",
                           cache_only)
                 if segs else [])
        for (k, a, inside), raw in zip(where, praws):
            if not raw:
                continue
            if a:
                raw = _shift_properties(raw, a)
            _attach_properties(texts[k], raw, inside)
    out = []
    for text, raw, ents in zip(texts, raws, ents_by):
        if raw is None:
            out.append({"entities": [], "relations": [], "available": False})
            continue
        rels = [r for r in _relations_from(text, raw, ents, endpoints)
                if r["confidence"] >= rel_bar]
        out.append({"entities": ents, "relations": rels, "available": True})
    return out


def entities(text: str, schema, threshold: float = 0.5) -> List[Dict]:
    """Entities only. Thin wrapper over `extract` — prefer `extract` when you want both."""
    return extract(text, schema, threshold)["entities"]


def relations(text: str, schema, threshold: float = 0.5,
              endpoints: Optional[Dict] = None) -> List[Dict]:
    """Relations only. Thin wrapper over `extract` — prefer `extract` when you want both."""
    return extract(text, schema, threshold, endpoints)["relations"]


def _reset_for_tests() -> None:
    global _MODEL, _FAILED_AT, _LAST_ERROR, _LAST_EXTRACT_ERROR, _LOADED_BACKEND, _RSS_CAP
    with _WIDTH_LOCK:
        _RSS_CAP = None
        _LAST_WIDTH.clear()
    try:
        from . import readgate
        readgate._reset_for_tests()
    except Exception:  # noqa: BLE001
        pass
    with _LOCK:
        _MODEL = None
        _LOADED_BACKEND = None
        _FAILED_AT = 0.0
        _LAST_ERROR = _LAST_EXTRACT_ERROR = None


# ── turning findings into proposals ───────────────────────────────────────────────────────────

# The spotter's gate is SEPARATE from the agent's (D15). An agent's confidence is a judgement the
# handoff prompt anchors ("0.95 = the document states it outright"); the spotter's is a softmax over
# surrounding tokens. They are different quantities that happen to share a name, and giving them one
# threshold would be a category error dressed as consistency.
#
# The default is 1.01 — DELIBERATELY UNREACHABLE, so nothing the spotter finds auto-accepts until
# someone sets it on purpose against a corpus they have looked at. Everything queues. That is the
# conservative end of D15's "start conservative", and it is the right default for a gate whose
# calibration nobody has evidence for yet.
_SPOTTER_ACCEPT_ENV = "CG_SPOTTER_ACCEPT_MIN"
# ⚠️ WAS 1.01 (unreachable). CHANGED after a user ran a real SOW: one document produced 220 review
# rows and NOTHING auto-accepted, so a human was asked to adjudicate every single finding —
# including four unambiguous organizations at confidence 1.0. "Everything queues" is the safe
# default only until you see what it costs; at that volume it is not review, it is data entry, and
# it is exactly the rubber-stamping D9 exists to prevent.
#
# 0.95 AND `basis == extracted` AND not ambiguous. All three, because they are different claims:
# the score says the model is sure, `extracted` says a verified span states it, and not-ambiguous
# says the model did not also read that same span as something else.
_SPOTTER_ACCEPT_DEFAULT = 0.95

# Findings below this are not proposed AT ALL. MEASURED on SOW-like prose against personal.yaml:
#     0.50 -> 7 entities, including junk typed off single words
#     0.70 -> 5, still junk
#     0.85 -> 4, exactly the real ones          <- the knee
#     0.95 -> 4, the same four
# GLiNER2's own default is 0.5, which is tuned for recall on benchmark NER. This is a review queue
# a person has to read, so the cost of a false positive is a human's attention and the cost of a
# false negative is a fact an agent can still add later. Those are not symmetric.
_SPOTTER_FIND_ENV = "CG_SPOTTER_MIN"
_SPOTTER_FIND_DEFAULT = 0.85

# ⚠️ RELATIONS LIVE IN A DIFFERENT CONFIDENCE RANGE ENTIRELY, and using one threshold for both
# silently deleted every edge. A user's graph showed 47 nodes and ZERO edges; at 0.85 the model
# returned an EMPTY list for every relation type. MEASURED on the same sentence:
#
#     threshold   entities   relations found
#       0.85          4          1
#       0.70          5          1
#       0.60          5          2      both correct
#       0.50          5          3      one wrong (built_in Quintex -> East Harlow, 0.576)
#       0.30          6          6      nonsense (works_on Marcus -> engagement partner, 0.345)
#
# An entity score of 0.85 is ordinary; a relation at 0.85 is exceptional. The bar that keeps junk
# nouns out of the queue removes almost every edge.
#
# 0.6 is where both real relations survive and the clearly-wrong ones start. It is a FIND bar, not
# an accept bar: `owned_by Quintex -> VELCO` at 0.983 auto-accepts, while
# `member_of Dana -> East Harlow` at 0.634 — which is WRONG in that sentence — queues for a human.
# That separation is exactly what the two bars are for.
_SPOTTER_REL_FIND_ENV = "CG_SPOTTER_REL_MIN"
_SPOTTER_REL_FIND_DEFAULT = 0.6


def find_threshold() -> float:
    """Below this, a finding is not proposed at all. See `_SPOTTER_FIND_DEFAULT` for the
    measurement behind 0.85."""
    raw = os.getenv(_SPOTTER_FIND_ENV)
    if raw is None or not str(raw).strip():
        return _SPOTTER_FIND_DEFAULT
    try:
        return float(raw)
    except (TypeError, ValueError):
        return _SPOTTER_FIND_DEFAULT


def looks_like_a_name(text: str) -> bool:
    """Does this span read as a NAME rather than a common noun?

    ⚠️ ADDED AFTER WATCHING WHAT AUTO-ACCEPTED FROM A REAL SOW. Confidence, a verified span and no
    ambiguity were all satisfied by `person: personnel` and `project: capital raise` — the model was
    genuinely sure, the span genuinely said that, and no competing type was offered. They are still
    not facts. "personnel" is not a person; "capital raise" is not a project.

    The distinction those three conditions could not make is between a NAME and a COMMON NOUN, and
    capitalisation carries it in English business prose: Ashford, East Harlow, VELCO are capitalised
    where personnel and capital raise are not.

    ⚠️ THIS GATES AUTO-ACCEPT ONLY. A lowercase span still becomes a PROPOSAL — it queues for a
    human instead of landing unseen. A `topic` legitimately named "insurance coverage" is not lost,
    it is asked about, which is the correct treatment for something this test cannot judge.

    Deliberately crude, and it should stay crude: any token with an interior or leading capital
    counts, so "iPhone", "eBay" and "VELCO" all pass. A model-based properness check would be a
    second thing to calibrate, in the place where being wrong is least visible."""
    for token in (text or "").split():
        stripped = token.strip("\"'()[]{}.,;:!?")
        if stripped and stripped[0].isupper():
            return True
        if any(c.isupper() for c in stripped[1:]):
            return True          # iPhone, eBay
    return False


def relation_find_threshold() -> float:
    """Below this, a RELATION is not proposed. Separate from the entity bar — see
    `_SPOTTER_REL_FIND_DEFAULT` for the measurement showing why one threshold cannot serve both."""
    raw = os.getenv(_SPOTTER_REL_FIND_ENV)
    if raw is None or not str(raw).strip():
        return _SPOTTER_REL_FIND_DEFAULT
    try:
        return float(raw)
    except (TypeError, ValueError):
        return _SPOTTER_REL_FIND_DEFAULT


def may_auto_accept(item: Dict, threshold: Optional[float] = None) -> bool:
    """Whether ONE finding may land without a human — the PRE-2.1 rule.

    ⚠️ NO LONGER THE SERVER'S GATE (CanonGraph 2.1). Measured on the labelled e2e corpus it
    auto-accepted 39 of 72 findings at 82% precision (scripts/autonomy_eval.py). The server now
    files every finding with its signals and the per-type policy in canongraph/autonomy decides
    (corroboration first, calibrated score only after spot-checks earn it). Kept because its
    conditions — extracted basis, no ambiguity, name-like — live on as the policy's gates.

    THREE conditions, and each rules out a different failure:
      * confidence at or above the bar — the model is sure;
      * `basis == extracted` — a verified span states it, which is categorical and does not wobble
        with surrounding context the way the score can (D15/D16);
      * NOT ambiguous — the model did not also read that same span as a different type. A
        confident reading that competes with another confident reading is precisely the case a
        person should see.

    A relationship is never auto-accepted on this path even when it qualifies numerically: D14
    measured relation quality tracking the WORDING of the relation name, and a wrong edge is harder
    to notice after the fact than a wrong node. They stay in the queue until there is calibration
    evidence, which nobody has yet."""
    if item.get("basis") != BASIS_EXTRACTED or item.get("competing_types"):
        return False
    # A common noun the model is confident about is still a common noun — see `looks_like_a_name`.
    if "text" in item and not looks_like_a_name(item.get("text") or ""):
        return False
    # For a relationship, BOTH ends must read as names. An edge is a claim about two things, and
    # `Deliverables -> SOW` is two common nouns wearing a verb.
    if item.get("both_named") is False:
        return False
    bar = accept_threshold() if threshold is None else threshold
    return float(item.get("confidence") or 0.0) >= bar


def accept_threshold() -> float:
    """The spotter's own auto-accept bar, still SEPARATE from D9's agent threshold (D15)."""
    raw = os.getenv(_SPOTTER_ACCEPT_ENV)
    if raw is None or not str(raw).strip():
        return _SPOTTER_ACCEPT_DEFAULT
    try:
        return float(raw)
    except (TypeError, ValueError):
        return _SPOTTER_ACCEPT_DEFAULT


def to_proposals(doc_id: str, chunk: Dict, found: Dict[str, Any],
                 kin: Optional[Dict[str, List[str]]] = None,
                 counts: Optional[Dict[str, int]] = None) -> List[Dict]:
    """Extraction findings -> proposal kwargs. PURE: no model, no store, no I/O.

    ⚠️ OFFSETS ARE SHIFTED FROM CHUNK-RELATIVE TO DOCUMENT-RELATIVE. The spotter sees one chunk and
    reports offsets into THAT string; evidence rows cite offsets into the whole document body. Ship
    them unshifted and every citation on a document with more than one chunk quotes the wrong text —
    silently, and in a way that looks like a working citation. This is the single most likely place
    for this feature to be subtly wrong, which is why it is a pure function with its own test.

    `basis` rides in the rationale rather than in the change, because the change is
    content-addressed: putting a model-derived judgement inside it would mean the same fact proposed
    by an agent and by the spotter no longer collides into one proposal — undoing the dedup that
    Phase 0.5's resolution work exists to provide."""
    base = int(chunk.get("char_start") or 0)
    chunk_id = chunk.get("chunk_id")
    out: List[Dict] = []

    def _evidence(span):
        return [{"chunk_id": chunk_id, "doc_id": doc_id,
                 "char_start": base + span["start"], "char_end": base + span["end"]}]

    ctext = chunk.get("text") or ""

    def _entity_evidence(e):
        """The name's span — and, when the property pass attached values, the sentence stating
        them too. A `role` carried with only the NAME as its citation is an assertion nobody can
        check; the second span is what lets a reviewer (and a contradiction row) quote it."""
        spans = _evidence(e)
        ps = [v for v in (e.get("property_spans") or {}).values() if v]
        if ps and ctext:
            lo = min([e["start"]] + [a for a, _b in ps])
            hi = max([e["end"]] + [b for _a, b in ps])
            if hi <= len(ctext):
                lo, hi = _sentence_span(ctext, lo, hi)
                if (lo, hi) != (e["start"], e["end"]):
                    spans += _evidence({"start": lo, "end": hi})
        return spans

    coref_memo: Dict[str, Any] = {}

    def _coref_result():
        """The chunk's reference resolution (canongraph/coref.py), computed on first need from
        every entity and relation endpoint the pass found here. Pure, like this function."""
        if "r" not in coref_memo:
            from . import coref as _c
            ents = [(e["text"], e["entity_type"]) for e in found.get("entities") or []]
            for rr in found.get("relations") or []:
                ents += [(rr["head"]["text"], rr.get("from_type")),
                         (rr["tail"]["text"], rr.get("to_type"))]
            roles = {}
            for e in found.get("entities") or []:
                role = ((e.get("properties") or {}).get("role") or "").strip()
                if role:
                    roles.setdefault(role, []).append(e["text"])
            coref_memo["r"] = _c.resolve(ctext, _c.find_mentions(ctext, ents), roles=roles)
        return coref_memo["r"]

    def _coref_sentence(r):
        """(start, end, [references]) of ONE sentence that names or refers to both endpoints —
        tried only when no single sentence NAMES both. Sentences holding an endpoint's name are
        tried first, nearest the other endpoint first; the first that works is the citation."""
        from . import coref as _c
        if not _c.enabled():
            return None
        res = _coref_result()
        sents = _c.sentences(ctext, 0, len(ctext))
        h, t = r["head"], r["tail"]
        holding = [i for i, (a, b) in enumerate(sents)
                   if a <= h["start"] < b or a <= t["start"] < b]
        mid = (h["start"] + t["start"]) / 2
        for i in sorted(holding, key=lambda i: abs(sents[i][0] - mid)):
            a, b = sents[i]
            refs, ok = [], True
            for end in (h, t):
                named, ref = _c.endpoint_support(ctext, a, b, end["text"], res)
                if named:
                    continue
                if ref is None:
                    ok = False
                    break
                refs.append(ref)
            if ok and refs:
                return a, b, refs
        return None

    def _one_sentence(r) -> bool:
        from . import coref as _c
        for a, b in _c.sentences(ctext, 0, len(ctext)):
            if a <= r["head"]["start"] < b and a <= r["tail"]["start"] < b:
                return True
        return False

    def _relation_evidence(r):
        """The sentence stating both endpoints. When no sentence (≤ 600 chars) holds both — the
        model paired a name in the title with one six paragraphs down, measured on a real call
        transcript — each endpoint's own sentence is cited instead, and `_far` marks the finding
        so it can never auto-accept: no single span states this claim.

        2.1 (canongraph/coref.py): when no ONE sentence names both endpoints but one sentence
        names one and REFERS to the other ("It was founded in 2017 by Maya Okonkwo"), that
        sentence is the citation, with the antecedent's span beside it — third element."""
        lo = min(r["head"]["start"], r["tail"]["start"])
        hi = max(r["head"]["end"], r["tail"]["end"])
        if not ctext or hi > len(ctext):
            return _evidence({"start": lo, "end": hi}), False
        if not _one_sentence(r):
            via = _coref_sentence(r)
            if via:
                a, b, refs = via
                spans = _evidence({"start": a, "end": b})
                for ref in refs:
                    spans += _evidence({"start": ref.ante_start, "end": ref.ante_end})
                return spans, False, refs
        a, b = _sentence_span(ctext, lo, hi)
        if (a, b) != (lo, hi) or hi - lo <= 600:
            return _evidence({"start": a, "end": b}), False
        spans = []
        for end in sorted((r["head"], r["tail"]), key=lambda x: x["start"]):
            sa, sb = _sentence_span(ctext, end["start"], end["end"])
            spans += _evidence({"start": sa, "end": sb})
        return spans, True

    for e in found.get("entities") or []:
        note = f"Found by the bundled extraction model; basis {e['basis']}"
        also = (kin or {}).get(e["text"])
        if also:
            note += (f". ⚠️ this document also names {', '.join(repr(a) for a in also)} as a "
                     f"{e['entity_type']} — probably the same thing under a different form, so "
                     f"accepting both would create duplicates")
        if e.get("competing_types"):
            note += (f". ⚠️ the same span was also read as "
                     f"{', '.join(t for t in e['competing_types'] if t != e['entity_type'])} — "
                     f"the model is not sure which type this is")
        out.append({
            # Extracted properties ride in the change, so an accepted entity arrives with its
            # `role` or `status` rather than a bare name. `name` is set last so a property named
            # "name" can never overwrite the identity the span established.
            "change": {"kind": "entity", "entity_type": e["entity_type"],
                       "entity_key": e["text"],
                       "properties": {**(e.get("properties") or {}), "name": e["text"]}},
            "evidence": _entity_evidence(e),
            "confidence": e["confidence"],
            # Carried out-of-band (underscore-prefixed, popped before `propose` sees them) so the
            # auto-accept gate can read basis and ambiguity without either leaking into the
            # content-addressed change.
            "_basis": e["basis"],
            "_competing": e.get("competing_types"),
            "_text": e["text"],
            "rationale": note,
        })

    from . import relcues as _rc
    walls = _rc.clauses(ctext) if ctext and _rc.enabled() else None
    for r in found.get("relations") or []:
        # CG 2.8 (canongraph/relcues.py): both endpoints in ONE clause — never across a line, a
        # bullet, a table cell — and words between them that state this relation.
        unsupported = None
        if walls is not None and r["head"]["end"] <= len(ctext) and r["tail"]["end"] <= len(ctext):
            h = (r["head"]["start"], r["head"]["end"])
            t = (r["tail"]["start"], r["tail"]["end"])
            h2, t2 = _rc.reanchor(ctext, h, t, walls)
            if (h2, t2) != (h, t):
                # the same two names, stated together in one clause elsewhere in the chunk
                r = {**r, "head": {**r["head"], "start": h2[0], "end": h2[1]},
                     "tail": {**r["tail"], "start": t2[0], "end": t2[1]}}
                h, t = h2, t2
            verdict, why = _rc.check(r["rel_key"], ctext, h, t, walls)
            if verdict == "wall" and (_one_sentence(r) or _coref_sentence(r) is None):
                if counts is not None:
                    counts["relation: across a line, cell or sentence"] = counts.get(
                        "relation: across a line, cell or sentence", 0) + 1
                continue
            if verdict == "held" and _coref_sentence(r) is None:
                unsupported = why
                if counts is not None:
                    counts["relation: held, stated on a line without its subject"] = counts.get(
                        "relation: held, stated on a line without its subject", 0) + 1
            if verdict == "unsupported":
                unsupported = why
                if counts is not None:
                    counts["relation: held, the words do not state it"] = counts.get(
                        "relation: held, the words do not state it", 0) + 1
        rel_ev, far, *via = _relation_evidence(r)
        refs = via[0] if via else None
        if unsupported is None and not prose_relations_auto():
            unsupported = PROSE_RELATION_HELD
        out.append({
            "_unsupported": unsupported,
            "change": {"kind": "relationship", "rel_key": r["rel_key"],
                       "from_type": r.get("from_type"), "from_key": r["head"]["text"],
                       "to_type": r.get("to_type"), "to_key": r["tail"]["text"]},
            # ⚠️ THE SENTENCE, NOT THE HEAD. This used to cite the head's span alone, so an edge's
            # "evidence" quoted only the subject's NAME — "Daniel Ferreira" as the citation for
            # "Daniel Ferreira works at Harbor Analytics" proves nothing about the relation. Now it
            # quotes the sentence holding both endpoints (the minimal span covering both when that
            # sentence is too long): the narrowest text that actually states the claim.
            "evidence": rel_ev,
            "confidence": r["confidence"],
            # ⚠️ RELATIONSHIPS MAY NOW AUTO-ACCEPT, AND THIS IS A REVERSAL. They were blocked
            # outright because D14 measured relation quality tracking the WORDING of the relation
            # name. A user's graph showed the cost: 21 nodes and ZERO EDGES. A knowledge graph whose
            # edges all require manual approval is a list of nouns, and the connections are the
            # entire point.
            #
            # What makes it safe now is what was not in place then: the topology's own from/to
            # types are ENFORCED, so a relation the schema forbids never becomes a proposal at all
            # (three of six were being dropped on one sentence). An edge that survives that check
            # is between two entities of the declared types, in the declared direction.
            #
            # Both ENDPOINTS must also read as names — the same common-noun filter entities get,
            # applied to each end. `_text` carries the pair so `may_auto_accept` can check both.
            # `coref` when the cited sentence only REFERS to an endpoint ("she", "the company"):
            # stated, but through a resolved reference — the policy never auto-accepts it.
            "_basis": "coref" if refs else r["basis"],
            "_coref": [x.as_dict() for x in refs] if refs else None,
            "_competing": ["no single sentence states both endpoints"] if far else None,
            "_text": f"{r['head']['text']} {r['tail']['text']}",
            "_both_named": (looks_like_a_name(r["head"]["text"])
                            and looks_like_a_name(r["tail"]["text"])),
            "rationale": (f"Found by the bundled extraction model; basis {r['basis']}" if not refs
                          else _coref_note(r, ctext, rel_ev, refs, base)),
        })
    return out


# cg104 (review step 2.9): of 100 LIVE edges this model made from prose on two real projects, 29
# stated the relation between those two things (95% interval 0.21 to 0.39); a third had an
# endpoint that is no named thing (a role, a defined term, a heading), a third the wrong relation
# or direction. Under the 0.9 bar, so a relation it reads in prose is HELD: it becomes an edge
# when something else states it too (a table row, a document's own reading, a person), exactly as
# a relation whose joining words do not state it already was. `CG_TAGGER_RELATIONS=auto` restores
# the old behaviour. Entities, properties, table and pattern relations are untouched.
PROSE_RELATION_HELD = "read in prose by the local model alone (measured: 29 of 100 such edges were right)"


def prose_relations_auto() -> bool:
    return (os.getenv("CG_TAGGER_RELATIONS") or "held").strip().lower() == "auto"


def _coref_note(r: Dict, ctext: str, evidence: List[Dict], refs, base: int) -> str:
    from . import coref as _c
    a, b = evidence[0]["char_start"] - base, evidence[0]["char_end"] - base
    return (f"Found by the bundled extraction model; basis coref — the cited sentence refers to "
            f"an endpoint rather than naming it, resolved by the engine's rules: "
            f"\"{_c.annotate(ctext, a, b, refs)}\"")


def probable_duplicates(entities: List[Dict]) -> Dict[str, List[str]]:
    """{name: [other names in this document that probably mean the same thing]}.

    ⚠️ THE CASE NESTING DOES NOT CATCH, and the one a real document produced immediately. One note
    said "Project Bluefin" in its first sentence and "Bluefin" in its third — two separate mentions,
    different spans, both validly typed `project`. Nothing about their POSITIONS relates them, so
    span suppression cannot help, and Phase 0.5's resolution folds against entities the graph
    ALREADY holds — on a fresh memory there is nothing to fold onto.

    ⚠️ IT ANNOTATES, IT DOES NOT FOLD, and that is deliberate rather than lazy. This project already
    measured its confident name-fold at 0.833 precision and ships it OFF behind CG_AUTO_RESOLVE.
    Folding here at a lower bar than the engine will use on its own write path would be the same
    decision made worse, in a place nobody is looking. So the reviewer is TOLD, and decides.

    The test is token containment within one type: {"bluefin"} is a subset of {"project","bluefin"}.
    Word-level, so "Acme" does not match "Acmefield", and case-folded because a document that
    shouts a name in a heading is not naming a different thing."""
    by_type: Dict[str, List[tuple]] = {}
    for e in entities:
        toks = frozenset(w for w in e["text"].lower().split() if w)
        if toks:
            by_type.setdefault(e["entity_type"], []).append((e["text"], toks))

    out: Dict[str, List[str]] = {}
    for group in by_type.values():
        for name, toks in group:
            kin = sorted({other for other, otoks in group
                          if other != name and (toks < otoks or otoks < toks)})
            if kin:
                out[name] = kin
    return out
