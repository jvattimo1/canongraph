"""Every accepted fact records HOW it was accepted — and a reader can always tell.

  confirmed   a person decided: a review accept, a correct spot-check answer on an automatic
              acceptance, a `verification` marker (`confirm`), or a fact appended `verified`.
  agent       an agent wrote it explicitly: a direct `ingest`, or a proposal the agent scored
              itself at or above the memory's D9 `auto_accept_min`.
  auto        the engine's policy accepted an extractor finding nobody looked at.

Ranked confirmed > agent > auto: a value two sources assert carries the STRONGEST acceptance any
of them had. Derived — never stored — from the log fold (`logfold`), per entity, per property
VALUE and per relationship, so it is replay-deterministic by construction: rebuild the memory and
every state comes back the same.

Beyond the state itself, each property value carries what earned-autonomy needs to reason about
entrenchment: how many INDEPENDENT sources assert it (`independence`), its time scope
(`timescope`), and whether an `auto` value is CONTESTED — a pending finding disagrees with it,
which re-opens it for a person instead of letting the auto value silently win.
"""
from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import logfold

CONFIRMED = "confirmed"
AGENT = "agent"
AUTO = "auto"
# Round 2: a finding that passes every gate but has not EARNED automatic acceptance is written at
# once as `tentative` — in the graph, visible, usable (down-weighted), never presented as settled.
# It becomes `auto` when the policy would accept it (a `trust_upgraded` event) and `confirmed` on
# a spot-check `right`; a spot-check `wrong` removes it.
TENTATIVE = "tentative"
RANK = {CONFIRMED: 4, AGENT: 3, AUTO: 2, TENTATIVE: 1}
STATES = (CONFIRMED, AGENT, AUTO, TENTATIVE)
UNREVIEWED = (AUTO, TENTATIVE)          # the engine's word only


def best(states: Iterable[Optional[str]]) -> Optional[str]:
    got = [s for s in states if s in RANK]
    return max(got, key=lambda s: RANK[s]) if got else None


def resolution_trust(fold: logfold.Fold, pid: str) -> Optional[str]:
    """The trust state one ACCEPTED proposal's fact carries, or None when it is not accepted."""
    res = fold.resolutions.get(pid)
    if not res or res.get("status") != "accepted":
        return None
    sc = fold.spotchecks.get(pid)
    if sc and sc.get("verdict") == "right":
        return CONFIRMED                   # a person looked at exactly this and said right
    au = getattr(fold, "audits", {}).get(pid)
    if au and au.get("verdict") == "right" and (res.get("review") or {}).get("by") == "agent":
        return CONFIRMED                   # cg32: a person audited the agent's acceptance
    t = res.get("trust")
    if t == TENTATIVE:
        up = fold.upgrades.get(pid)
        if up and (up.get("event_id") or 0) > (res.get("event_id") or 0) and up.get("to") in RANK:
            return up["to"]
        return TENTATIVE
    if t in RANK:
        return t
    if not res.get("auto_accepted"):
        return CONFIRMED
    # Legacy automatic acceptances (before trust was recorded): an extractor finding carries the
    # extractor's raw `score` (or is a model proposal) — that was the spotter's policy; anything
    # else was an agent's own D9 confidence.
    prop = fold.proposals.get(pid) or {}
    if prop.get("score") is not None or prop.get("origin") == "model" or prop.get("basis"):
        return AUTO
    return AGENT


def _entity_id(store, etype: str, key, props: Optional[Dict]) -> Optional[str]:
    try:
        if store.resolution.get(etype):
            ident = dict(props or {})
            if key is not None and len(store.resolution[etype]) == 1:
                ident.setdefault(store.resolution[etype][0], key)
            return store.find_endpoint_id(etype, ident)
        return store.find_entity_id(etype, key)
    except Exception:  # noqa: BLE001 - an unresolvable key simply has no trust row
        return None


def _endpoint_id(store, etype: str, key) -> Optional[str]:
    try:
        return store.find_endpoint_id(etype, key)
    except Exception:  # noqa: BLE001
        return None


def _doc_ids(evidence) -> List[str]:
    return sorted({e.get("doc_id") for e in (evidence or []) if isinstance(e, dict)
                   and e.get("doc_id")})


class _LookupMemo:
    """cg38: the store, with its two identity lookups remembered for the life of ONE index build.

    Building the index resolves every accepted fact's entity and both relationship endpoints —
    ~55,000 `find_*_id` calls (three indexed SELECTs each) for 8,000 findings, 12-30 s on a loaded
    machine, although the facts name only a few thousand DISTINCT entities. Repeats are answered
    from a dict. Valid because an index describes one fold of the log, and a lookup that changes
    mid-build (a merge landing) belongs to the next build anyway."""

    def __init__(self, store):
        self._store = store
        self._by_key: Dict[Tuple, Any] = {}
        self._by_endpoint: Dict[Tuple, Any] = {}

    def __getattr__(self, name):
        return getattr(self._store, name)

    def find_entity_id(self, entity_type, natural_key):
        k = (entity_type, natural_key)
        try:
            return self._by_key[k]
        except KeyError:
            v = self._by_key[k] = self._store.find_entity_id(entity_type, natural_key)
            return v
        except TypeError:           # an unhashable key: not remembered
            return self._store.find_entity_id(entity_type, natural_key)

    def find_endpoint_id(self, entity_type, key):
        try:
            k = (entity_type, json.dumps(key, sort_keys=True, default=str))
        except (TypeError, ValueError):
            return self._store.find_endpoint_id(entity_type, key)
        if k in self._by_endpoint:
            return self._by_endpoint[k]
        v = self._by_endpoint[k] = self._store.find_endpoint_id(entity_type, key)
        return v


class TrustIndex:
    """Trust per entity id, per (entity id, property) value, and per relationship triple."""

    def __init__(self, store, fold: logfold.Fold):
        self.fold = fold
        # entity_id -> [source]; (entity_id, prop) -> [source with value]; (rel, from, to) -> [...]
        self.entities: Dict[str, List[Dict]] = {}
        self.props: Dict[Tuple[str, str], List[Dict]] = {}
        self.rels: Dict[Tuple[str, str, str], List[Dict]] = {}
        self.verified_entities: set = set()
        # A fact names the type it was written under. After a type rename the entity lives under
        # the NEW name, so every fact is read through the same translation replay applies
        # (schema_log.ReplayPlan) — without it, every renamed type's facts lost their trust state
        # (found by the release gate's rename check, through the admission gate that reads it).
        try:
            from ..schema_log import plan_for
            _rp = plan_for(store)
            self._tr = (lambda ev: ev) if _rp.trivial else _rp.translate
        except Exception:  # noqa: BLE001 - no schema events: names are current
            self._tr = lambda ev: ev
        store = _LookupMemo(store)
        for pid, fact in fold.fact_for.items():
            t = resolution_trust(fold, pid)
            if t is None:
                continue
            prop = fold.proposals.get(pid) or {}
            res = fold.resolutions.get(pid) or {}
            self._add(store, fact, t, pid, list(prop.get("evidence") or res.get("evidence") or [])
                      + list(prop.get("sightings") or []),
                      (prop.get("signals") or {}).get("time_scope") or {})
        # CG 2.6: a later document stating an accepted value as OVER ("the former CFO") — a
        # source for the value's HISTORY (ended), never for it being current
        for pid, fact in fold.fact_for.items():
            prop = fold.proposals.get(pid) or {}
            if not prop.get("ended_sightings") or fact.get("kind") != "entity":
                continue
            t = resolution_trust(fold, pid)
            if t is None:
                continue
            fact = self._tr(fact)
            p = fact.get("payload") or {}
            eid = _entity_id(store, fact.get("entity_type"), fact.get("entity_key"),
                             p.get("properties") or {})
            if eid is None:
                continue
            for es in prop["ended_sightings"]:
                for k, sc in (es.get("ended") or {}).items():
                    if k not in (p.get("properties") or {}):
                        continue
                    self.props.setdefault((eid, k), []).append(
                        {"trust": t, "proposal_id": pid, "event_id": es.get("event_id"),
                         "doc_ids": _doc_ids(es.get("evidence")), "evidence":
                         list(es.get("evidence") or []), "value": p["properties"][k],
                         "time_scope": sc, "ended": True})
        # `record_history` acceptances: values recorded as DATED HISTORY, not written as current
        for pid, res in fold.resolutions.items():
            rec = res.get("history_record") if res.get("status") == "accepted" else None
            fact = fold.fact_for.get(pid)
            if not rec or fact is None or fact.get("kind") != "entity":
                continue
            fact = self._tr(fact)
            p = fact.get("payload") or {}
            eid = _entity_id(store, fact.get("entity_type"), fact.get("entity_key"),
                             p.get("properties") or {})
            if eid is None:
                continue
            prop = fold.proposals.get(pid) or {}
            ev = list(prop.get("evidence") or res.get("evidence") or [])
            for k, h in rec.items():
                self.props.setdefault((eid, k), []).append(
                    {"trust": CONFIRMED, "proposal_id": pid, "event_id": fact.get("event_id"),
                     "doc_ids": _doc_ids(ev), "evidence": ev, "value": h.get("value"),
                     "time_scope": _with_months(h.get("time_scope")), "history_only": True})
        for fact in fold.direct_facts:
            self._add(store, fact, CONFIRMED if fact.get("verified") else AGENT, None, [], {})
        for v in fold.verifications:
            tgt = ((self._tr({"kind": "verification", "event_id": v.get("event_id"),
                              "payload": {"target": v.get("target")}}).get("payload") or {})
                   .get("target") or {})
            if tgt.get("type") != "entity":
                continue
            if tgt.get("natural_key") is not None:
                # `confirm` (and the app's Confirm) write the STORED natural key ("name=acme"),
                # which `_entity_id` would re-derive into "name=name=acme" and never find — so a
                # person's confirmation never showed as `confirmed` (found by CG 2.3's facts tests).
                try:
                    eid = store.find_entity_id(tgt.get("entity_type"), tgt["natural_key"])
                except Exception:  # noqa: BLE001
                    eid = None
            else:
                eid = _entity_id(store, tgt.get("entity_type"), tgt.get("key"), None)
            if eid is None:
                continue
            if v.get("verified") is False:
                self.verified_entities.discard(eid)
            else:
                self.verified_entities.add(eid)

    def _add(self, store, fact: Dict, trust: str, pid: Optional[str], evidence, scopes) -> None:
        fact = self._tr(fact)
        p = fact.get("payload") or {}
        src = {"trust": trust, "proposal_id": pid, "event_id": fact.get("event_id"),
               "doc_ids": _doc_ids(evidence), "evidence": list(evidence or [])}
        if fact.get("kind") == "entity":
            props = p.get("properties") or {}
            eid = _entity_id(store, fact.get("entity_type"), fact.get("entity_key"), props)
            if eid is None:
                return
            self.entities.setdefault(eid, []).append(src)
            for k, v in props.items():
                self.props.setdefault((eid, k), []).append(
                    {**src, "value": v, "time_scope": (scopes or {}).get(k)})
        elif fact.get("kind") == "relationship":
            frm = _endpoint_id(store, p.get("from_type"), p.get("from_key"))
            to = _endpoint_id(store, p.get("to_type"), p.get("to_key"))
            if frm and to:
                self.rels.setdefault((p.get("rel_key"), frm, to), []).append(src)

    # ── reads ───────────────────────────────────────────────────────────────────────────────

    def entity(self, eid: str) -> Optional[str]:
        if eid in self.verified_entities:
            return CONFIRMED
        return best(s["trust"] for s in self.entities.get(eid, []))

    def value_sources(self, eid: str, prop: str, value) -> List[Dict]:
        from ..contradictions import values_agree
        return [s for s in self.props.get((eid, prop), []) if values_agree(s["value"], value)]

    def property(self, eid: str, prop: str, value) -> Optional[str]:
        if eid in self.verified_entities:
            return CONFIRMED
        return best(s["trust"] for s in self.value_sources(eid, prop, value))

    def relationship(self, rel_key: str, frm: str, to: str) -> Optional[str]:
        return best(s["trust"] for s in self.rels.get((rel_key, frm, to), []))


STALE_SECONDS = 30.0


def index(store) -> TrustIndex:
    """The trust index for `store`, cached with the log fold (same invalidation).

    cg31: in the desktop engine's API process (`derived.stale_reads_ok`) the index only DECORATES
    reads (a dossier's and the graph's trust badges), and building it resolves every fact's entity
    (60,000 lookups, 2+ s at 13,000 findings) — after every write of the extract worker. So the
    last index is served while it is at most STALE_SECONDS old, and a fresh one is built off the
    request (one at a time). Everywhere else — the worker's policy sweep included — it is exact."""
    import time as _time
    from .. import derived as _derived
    f = logfold.cached(store)
    hit = getattr(store, "_autonomy_trust", None)
    if hit is not None and hit[0] is f:
        return hit[1]
    # cg38: in the desktop engine ANY earlier index serves (it only decorates), whatever its age —
    # it was `STALE_SECONDS`, after which the next read built a fresh one on the spot (12-30 s on a
    # 8,800-entity memory) and a curator writing every few seconds kept every read past that line. A refresh
    # is always running behind it (`_refresh`, one at a time).
    if hit is not None and _derived.stale_reads_ok():
        _refresh(store)
        return hit[1]
    ti = TrustIndex(store, f)
    try:
        store._autonomy_trust = (f, ti, _time.monotonic())
    except Exception:  # noqa: BLE001
        pass
    return ti


_REFRESHING: set = set()
_REFRESH_AFTER: Dict[int, float] = {}       # id(store) -> monotonic time before which none starts


def _refresh(store) -> None:
    """Rebuild the index in the background, one at a time, and not again until twice as long as
    the last build took has passed (min 3 s): a read per second would otherwise keep a rebuild
    running forever, competing with the requests it exists to speed up (cg38)."""
    import threading
    import time as _time
    if id(store) in _REFRESHING or _time.monotonic() < _REFRESH_AFTER.get(id(store), 0.0):
        return
    _REFRESHING.add(id(store))

    def run():
        from .. import bgpriority
        bgpriority.mark()
        bgpriority.never_create()       # cg277
        t0 = _time.monotonic()
        try:
            f = logfold.cached(store)
            ti = TrustIndex(store, f)
            store._autonomy_trust = (f, ti, _time.monotonic())
        except Exception:  # noqa: BLE001
            pass
        finally:
            _REFRESH_AFTER[id(store)] = _time.monotonic() + max(3.0, 2.0 * (_time.monotonic() - t0))
            _REFRESHING.discard(id(store))
    threading.Thread(target=run, name="cg-trust-refresh", daemon=True).start()


def independent_sources(store, sources: List[Dict]) -> int:
    from .independence import cached_sources
    spans = [e for s in sources for e in (s.get("evidence") or [])]
    if not spans:
        return 0
    return cached_sources(store).independent_count(spans)["independent"]


def entity_view(store, entity_row: Dict, contested: Optional[Dict] = None) -> Dict[str, Any]:
    """`{"trust", "properties": {prop: {"trust", "independent_sources", "time_scope",
    "contested", "reopened_by"}}}` for one materialized entity row — what describe_entity shows.

    `contested` is `{prop: [pending proposal ids disagreeing with the current value]}` from the
    reconcile fold; an `auto` value that is contested is RE-OPENED: shown as contested, never as
    settled, until a person decides."""
    ti = index(store)
    eid = entity_row.get("entity_id")
    out: Dict[str, Any] = {"trust": ti.entity(eid), "properties": {}}
    for k, v in (entity_row.get("properties") or {}).items():
        if k == "name":
            continue
        allsrcs = ti.value_sources(eid, k, v)
        srcs = [s for s in allsrcs if not s.get("ended")]
        t = CONFIRMED if eid in ti.verified_entities else best(s["trust"] for s in srcs)
        scope = next((s.get("time_scope") for s in reversed(srcs) if s.get("time_scope")), None)
        row = {"trust": t, "independent_sources": independent_sources(store, srcs)}
        if scope:
            row["time_scope"] = {x: scope[x] for x in ("valid_from", "as_of", "text")
                                 if x in scope}
        ended = _ended_now(store, allsrcs)
        if ended:
            # CG 2.6: the NEWEST document about this value states it as over ("the former
            # CFO"): shown as ended, and an engine-only value is re-opened for a person
            row["ended"] = {x: ended[x] for x in ("valid_until", "text") if x in ended}
            if t in UNREVIEWED:
                row["contested"] = True
                row["reopened"] = True
        by = (contested or {}).get(k) or []
        if by:
            row["contested"] = True
            row["reopened_by"] = by
            if t in UNREVIEWED:
                row["reopened"] = True
        out["properties"][k] = row
    return out


def _scope_for(store, src: Dict, value) -> Optional[Dict]:
    if src.get("time_scope"):
        return src["time_scope"]
    from . import timescope
    from .independence import cached_sources
    docs = cached_sources(store).docs
    for sp in src.get("evidence") or []:
        text = (docs.get(sp.get("doc_id")) or {}).get("text") or ""
        a, b = sp.get("char_start"), sp.get("char_end")
        if not isinstance(a, int) or not isinstance(b, int) or not 0 <= a <= b <= len(text):
            continue
        q = text[a:b]
        if str(value).casefold() in q.casefold():
            sc = timescope.scope_in(q, str(value),
                                    timescope.doc_interval(store, sp.get("doc_id"), text),
                                    _fy(store))
            if sc:
                return sc
    return None


def _with_months(scope: Optional[Dict]) -> Optional[Dict]:
    """A public scope ({valid_from|as_of, text}) back to one with month ordinals."""
    if not scope:
        return None
    from . import timescope
    import re
    out = dict(scope)
    lab = scope.get("valid_from") or scope.get("as_of") or ""
    m = re.match(r"(\d{4})(?:-(Q[1-4]|\d{2}))?", lab)
    if not m:
        return out
    y = int(m.group(1))
    if m.group(2) is None:
        a, b = timescope._ordinal(y, 1), timescope._ordinal(y, 12)
    elif m.group(2).startswith("Q"):
        q = int(m.group(2)[1]); a = timescope._ordinal(y, 3 * q - 2); b = a + 2
    else:
        a = b = timescope._ordinal(y, int(m.group(2)))
    out["from_month"] = a
    if "as_of" in scope:
        out["to_month"] = b
    return out


def _bound(scope: Optional[Dict]) -> bool:
    """A scope the QUOTE gave the value (not the document-date fallback)."""
    return bool(scope) and scope.get("text") != "document date"


def property_history(store, entity_row: Dict) -> Dict[str, List[Dict]]:
    """{prop: [{value, current, trust, time_scope, doc_ids, current_by}]} for properties that
    have held MORE THAN ONE value. "role: COO since 2026-07 (current), previously CFO".

    WHICH VALUE IS CURRENT (gap fix, 2.1): a date the QUOTE binds to a value outranks any
    document-date fallback. When at least one value is quote-dated, the current value is the
    quote-dated one with the latest start, and an undated value — however late its document —
    never supersedes it: it is ordered before that value ("previously"). Seen on Daniel
    Ferreira: an undated "CFO" in a September overview outranked "COO since July" because the
    fallback dated it September. With no quote-dated value, the order is by document date (or
    write order) and the current value is the one the graph holds, as before."""
    from ..contradictions import values_agree
    ti = index(store)
    eid = entity_row.get("entity_id")
    current = entity_row.get("properties") or {}
    out: Dict[str, List[Dict]] = {}
    for (e, prop), srcs in ti.props.items():
        if e != eid or prop == "name":
            continue
        values: List[Dict] = []
        for src in sorted(srcs, key=lambda x: x.get("event_id") or 0):
            hit = next((v for v in values if values_agree(v["value"], src["value"])), None)
            if hit is None:
                hit = {"value": src["value"], "trust": src["trust"], "time_scope": None,
                       "doc_ids": [], "_order": src.get("event_id") or 0}
                values.append(hit)
            hit["trust"] = best([hit["trust"], src["trust"]])
            hit["doc_ids"] = sorted(set(hit["doc_ids"]) | set(src.get("doc_ids") or []))
            ds = _doc_date_scope(store, src)
            if ds and (hit.get("_latest") is None or ds["to_month"] > hit["_latest"][1]):
                hit["_latest"] = (ds["from_month"], ds["to_month"])   # its NEWEST document
            sc = _scope_for(store, src, src["value"]) or ds
            if not sc:
                continue
            sc = {k: sc[k] for k in ("valid_from", "as_of", "valid_until", "ended", "text",
                                     "from_month", "to_month") if k in sc}
            have = hit["time_scope"]
            # a quote-bound scope replaces a fallback; between fallbacks the EARLIEST sighting
            if have is None or (_bound(sc) and not _bound(have)) or (
                    _bound(sc) == _bound(have) and not _bound(sc)
                    and sc.get("from_month", 0) < have.get("from_month", 0)):
                hit["time_scope"] = sc
        for v in values:
            vs = [s for s in srcs if values_agree(v["value"], s["value"])]
            en = _ended_now(store, vs)
            if en:
                v["time_scope"] = {k2: en[k2] for k2 in ("valid_until", "ended", "text",
                                                         "from_month", "to_month") if k2 in en}
        if len(values) < 2:
            continue
        # CG 2.6: a value stated as OVER ("former", "until 2023") is history — never current.
        live = [v for v in values if not (v["time_scope"] or {}).get("ended")]
        bound = [v for v in live if _bound(v["time_scope"])]
        if bound:
            cur = max(bound, key=lambda v: (v["time_scope"].get("from_month", 0), v["_order"]))
            start = cur["time_scope"].get("from_month", 0)

            def key(v, cur=cur, start=start):
                m = (v["time_scope"] or {}).get("from_month")
                if v is cur:
                    return (start, 1, v["_order"])
                if m is None:
                    return (start, 0, v["_order"])            # undated: just before current
                if not _bound(v["time_scope"]) and m >= start:
                    return (start, 0, v["_order"])            # a fallback never supersedes
                return (m, 0, v["_order"])
            values.sort(key=key)
            for v in values:
                v["current"] = v is cur
                v["current_by"] = "quote_date"
        else:
            if all(v["time_scope"] for v in values):
                values.sort(key=lambda v: (v["time_scope"].get("from_month", 0), v["_order"]))
            else:
                values.sort(key=lambda v: v["_order"])
            newest = _newer_source_current(values, prop)
            for v in values:
                if newest is not None:
                    # the owner's rule: the newest DOCUMENT's value is current when it is dated
                    # well after every other value's documents (docdates.staleness gap)
                    v["current"] = v is newest
                    v["current_by"] = "newer_source"
                else:
                    v["current"] = values_agree(v["value"], current.get(prop)) and not \
                        (v["time_scope"] or {}).get("ended")
                    v["current_by"] = "graph"
        for v in values:
            v.pop("_order", None)
            v.pop("_latest", None)
            if v["time_scope"]:
                v["time_scope"].pop("from_month", None)
                v["time_scope"].pop("to_month", None)
        out[prop] = values
    return out


def _latest_doc(store, src: Dict) -> int:
    ds = _doc_date_scope(store, src)
    return ds["to_month"] if ds else -1


def _ended_now(store, srcs: List[Dict]) -> Optional[Dict]:
    """The ENDED scope of a value when its newest statement (by document date) says it is over
    — an ended statement at least as new as every current one."""
    ended = [s for s in srcs if s.get("ended") or (s.get("time_scope") or {}).get("ended")]
    if not ended:
        return None
    live = [s for s in srcs if s not in ended]
    top = max(ended, key=lambda s: _latest_doc(store, s))
    if live and max(_latest_doc(store, s) for s in live) > _latest_doc(store, top):
        return None
    return top.get("time_scope") or {"ended": True, "text": "former"}


def _newer_source_current(values: List[Dict], prop: Optional[str] = None) -> Optional[Dict]:
    """The value from the newest (document-dated) source when THE RECENCY RULE
    (docdates/recency.py) lets it win over every other value not stated as over: the intervals
    do not overlap and the property can change (and nothing holds it for a person — a person's or
    an agent's older value, a status moving back). None when there is no such clear winner."""
    from ..docdates import recency
    live = [v for v in values if not (v.get("time_scope") or {}).get("ended")]
    if len(live) < 2 or any(v.get("_latest") is None for v in live):
        return None
    top = max(live, key=lambda v: (v["_latest"][1], v["_latest"][0], v["_order"]))
    for v in live:
        if v is top:
            continue
        d = recency.decide(v["_latest"], top["_latest"], prop=prop,
                           values=(v.get("value"), top.get("value")),
                           trusts=(v.get("trust"), top.get("trust")))
        if not (d["update"] and d["order"] == "a_then_b"):
            return None
    return top


def _fy(store) -> int:
    """The memory's fiscal-year start month (docdates/fiscal.py) for FY labels in quotes."""
    from ..docdates import fiscal
    return fiscal.start_month(store)


def _doc_date_scope(store, src: Dict) -> Optional[Dict]:
    """The fallback for DISPLAYING an unbound value in a history: its document's own date,
    labelled as such ("document date"), never presented as a date the quote gave it."""
    from . import timescope
    from .independence import cached_sources
    docs = cached_sources(store).docs
    best = None
    for sp in src.get("evidence") or []:
        d = timescope.doc_interval(store, sp.get("doc_id"),
                                   (docs.get(sp.get("doc_id")) or {}).get("text") or "")
        if d and (best is None or d[1] > best[1]):
            best = d
    if best is None:
        return None
    return {"as_of": timescope._label(*best), "text": "document date", "from_month": best[0],
            "to_month": best[1]}
