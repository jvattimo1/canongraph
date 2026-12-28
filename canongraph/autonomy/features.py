"""The measured facts about one finding that the policy reads.

Everything here is computed from the log, the projections and the document text the log holds —
never from a finding's prose (`rationale`) and never from anything a document says ABOUT itself.
`Context` is built once per sweep (one log fold, one source clustering, one claim index) and then
`features(pid)` is cheap per finding.

CLAIMS. A finding is a bundle of claims: an entity finding claims the entity exists with its type
(`E`) and one claim per informative property value (`P`); a relationship finding claims one edge
(`R`). Corroboration is per claim — "Samuel Ortega · employer: Tom Albrecht" is only corroborated
when some independent source ALSO says his employer is Tom Albrecht, not merely that he exists.
Names and values are matched with `contradictions.values_agree` (case/whitespace, numbers,
initialisms: "ARR" ~ "Annual recurring revenue", "CEO" ~ "Chief Executive Officer").
"""
from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional, Tuple

from ..contradictions import _is_empty, _normalize_value, values_agree
from . import logfold, policy, timescope, trust as _trust
from .independence import cached_sources

_IDENTITY = frozenset({"name"})
SCORER_VETO = 0.5


def _norm(s) -> str:
    return " ".join(str(s or "").split()).casefold()


_SKIP_WORDS = frozenset({"of", "and", "the", "for", "&", "to", "in"})


def _short_form(raw: str) -> Optional[str]:
    """`raw` as an initialism ("ARR"), the only short form `values_agree` folds onto a long name."""
    t = raw.strip().strip(".")
    return t if 2 <= len(t) <= 6 and t.isalpha() and t.isupper() and " " not in t else None


def _long_initials(raw: str) -> Optional[str]:
    words = [w for w in raw.replace("-", " ").split() if w.casefold() not in _SKIP_WORDS]
    return "".join(w[0] for w in words).upper() if 2 <= len(words) <= 6 else None


class _Names:
    """Within one entity type, fold names that `values_agree` into one canonical name.

    INDEXED (CG 2.4): two names of one type agree only when they are equal after normalization or
    one is the other's initialism, so a new name is compared against the entries sharing its
    normalized form or its initials — not against every name of the type. The result is the SAME
    as the linear scan it replaced (the earliest agreeing entry wins); the scan was quadratic, and
    a table of a thousand accounts made one sweep take minutes."""

    def __init__(self):
        self.by_type: Dict[str, Dict[str, Any]] = {}

    def canon(self, etype: str, name: str) -> str:
        # values_agree sees the ORIGINAL spelling: an initialism is recognised by its capitals.
        n, raw = _norm(name), " ".join(str(name or "").split())
        g = self.by_type.setdefault(etype, {"order": [], "exact": {}, "short": {}, "long": {}})
        sh, lg = _short_form(raw), _long_initials(raw)
        cands = set()
        if n in g["exact"]:
            cands.add(g["exact"][n])
        if sh:
            cands.update(g["long"].get(sh, ()))
        if lg:
            cands.update(g["short"].get(lg, ()))
        for i in sorted(cands):
            c, craw = g["order"][i]
            if c == n or values_agree(craw, raw):
                return c
        idx = len(g["order"])
        g["order"].append((n, raw))
        g["exact"].setdefault(n, idx)
        if sh:
            g["short"].setdefault(sh, []).append(idx)
        if lg:
            g["long"].setdefault(lg, []).append(idx)
        return n


def extractor_of(prop: Dict) -> str:
    sig = prop.get("signals") or {}
    if sig.get("extractor"):
        return sig["extractor"]
    if prop.get("origin") == "model" or str(prop.get("basis") or "").startswith("model"):
        return "model"
    if prop.get("origin") == "document_extraction" and prop.get("score") is not None:
        return "gliner2"
    return "agent"


import threading as _threading

_SHARED: Dict[int, Tuple[Tuple, "Context"]] = {}
_SHARED_LOCK = _threading.Lock()
_REFRESHING: set = set()
_REFRESH_AFTER: Dict[int, float] = {}


class Context:
    def __init__(self, server, store=None):
        self.S = server
        self.s = store or server._store()
        self.fold = logfold.cached(self.s)
        self.sources = cached_sources(self.s)
        self.trust = _trust.index(self.s)
        self.sv: Dict[str, set] = {}
        for e in getattr(server._topo(), "entities", []) or []:
            self.sv[e.key] = set(getattr(e, "single_valued", []) or [])
        self.names = _Names()
        self.claims: Dict[Tuple, List[Dict]] = {}     # claim key -> [{pid, evidence, extractor}]
        self._entity_cache: Dict[Tuple[str, str], Optional[Dict]] = {}
        self._doc_dates: Dict[str, Any] = {}
        from ..docdates import fiscal as _fiscal
        self.fy_start = _fiscal.start_month(self.s)     # FY labels in quotes (CG 2.7)
        for pid, p in sorted(self.fold.proposals.items(), key=lambda kv: kv[1]["event_id"]):
            res = self.fold.resolutions.get(pid) or {}
            if res.get("status") == "rejected":
                continue
            for key in self.claim_keys(res.get("applied_change") or p.get("change") or {}):
                self.claims.setdefault(key, []).append(
                    {"pid": pid, "evidence": list(p.get("evidence") or [])
                     + list(p.get("sightings") or []),
                     "extractor": extractor_of(p)})

    OWN_STALE_SECONDS = 30.0

    def warm_pending(self) -> "Context":
        """cg38: resolve the entity every PENDING entity finding is about, now. A dossier asks
        "which pending findings dispute THIS entity" (`review._disputes`), which resolves each
        pending finding's entity — two queries apiece, ~1 s for 1,200 — and a Context
        is replaced after every write, so the first dossier on each new one paid it. Called where
        the Context is built, off the request."""
        for pid, p in self.fold.proposals.items():
            if (self.fold.resolutions.get(pid) or {}).get("status") in ("accepted", "rejected"):
                continue
            ch = p.get("change") or {}
            if ch.get("kind") == "entity":
                try:
                    self.existing_entity(ch)
                except Exception:  # noqa: BLE001
                    pass
        return self

    @classmethod
    def shared(cls, server, store=None, allow_own_stale: bool = False) -> "Context":
        """cg31: ONE Context per memory state for the READ paths (a review page built two, 0.75 s
        each; a dossier, the activity feed and the review queue each built their own). Keyed by
        the log signature, the materialized watermark and the topology object, so any write — in
        any process — or a schema change gives the next read a fresh one. Writers (the sweep)
        keep constructing their own."""
        s = store or server._store()
        try:
            key = (s.log_signature(), s._materialized_watermark(), id(server._topo()))
        except Exception:  # noqa: BLE001 — a store without those simply never shares
            return cls(server, s)
        with _SHARED_LOCK:
            hit = _SHARED.get(id(s))
            if hit is not None and hit[0] == key and hit[1].s is s:
                return hit[1]
        # In the desktop engine, while only the extract worker has written since (this process
        # wrote nothing), the last Context serves the read — its verbs decorate a review page —
        # and a fresh one is built off the request (derived.py's rule for every whole-memory view)
        from .. import derived as _derived
        # `allow_own_stale` (cg31, the review queue's "needs you" reasons only): also right after
        # THIS process's own decision, for at most OWN_STALE_SECONDS — a person's accept must
        # not make the next page wait for a whole-memory fold; the row itself is gone at once
        # (the queue is read fresh), only other rows' reasons may lag a few seconds
        # cg38: no age limit any more (`OWN_STALE_SECONDS` was 30 s): with a curator deciding every
        # few seconds the limit was always passed, so every dossier and review page built a whole
        # Context (1.7-4 s unloaded) on the request. The refresh below runs behind every read.
        fresh_enough = hit is not None
        if hit is not None and hit[1].s is s and hit[0][2] == key[2] and \
                _derived.stale_reads_ok() and (_derived.external_only(s, "autonomy_context")
                                              or (allow_own_stale and fresh_enough)):
            with _SHARED_LOCK:
                # cg38: one at a time, and not again until twice the last build's time has passed
                # (min 3 s) — a refresh per read kept the engine rebuilding behind a busy writer
                busy = id(s) in _REFRESHING or time.monotonic() < _REFRESH_AFTER.get(id(s), 0.0)
                if not busy:
                    _REFRESHING.add(id(s))
            if not busy:
                def refresh():
                    from .. import bgpriority
                    bgpriority.mark()
                    bgpriority.never_create()       # cg277
                    t0 = time.monotonic()
                    try:
                        _derived.mark(s, "autonomy_context")
                        fresh = cls(server, s).warm_pending()
                        with _SHARED_LOCK:
                            _SHARED[id(s)] = (key, fresh, time.monotonic())
                    except Exception:  # noqa: BLE001 — the next read builds it
                        pass
                    finally:
                        with _SHARED_LOCK:
                            _REFRESH_AFTER[id(s)] = time.monotonic() + max(
                                3.0, 2.0 * (time.monotonic() - t0))
                            _REFRESHING.discard(id(s))
                _threading.Thread(target=refresh, daemon=True, name="cg-ctx-refresh").start()
            return hit[1]
        _derived.mark(s, "autonomy_context")
        ctx = cls(server, s)
        if _derived.stale_reads_ok():
            ctx.warm_pending()
        with _SHARED_LOCK:
            _SHARED[id(s)] = (key, ctx, time.monotonic())
        return ctx

    # ── claims ──────────────────────────────────────────────────────────────────────────────

    def claim_keys(self, change: Dict) -> List[Tuple]:
        kind = change.get("kind")
        if kind == "entity":
            et = change.get("entity_type") or ""
            props = change.get("properties") or {}
            name = self.names.canon(et, change.get("entity_key") or props.get("name") or "")
            out = [("E", et, name)]
            for k, v in sorted(props.items()):
                if k in _IDENTITY or _is_empty(v):
                    continue
                out.append(("P", et, name, k, _normalize_value(v), str(v)))
            return out
        if kind == "relationship":
            return [("R", change.get("rel_key"),
                     self.names.canon(change.get("from_type") or "", change.get("from_key") or ""),
                     self.names.canon(change.get("to_type") or "", change.get("to_key") or ""))]
        return []

    def _claim_mentions(self, key: Tuple) -> List[Dict]:
        if key[0] != "P":
            return self.claims.get(key, [])
        # property values agree up to values_agree, not only exact normalization — compared only
        # among the claims about the same (type, entity, property), indexed once per Context
        if getattr(self, "_by_prop", None) is None:
            idx: Dict[Tuple, List[Tuple]] = {}
            for k2, rows in self.claims.items():
                if k2[0] == "P":
                    idx.setdefault(k2[:4], []).append((k2, rows))
            self._by_prop = idx
        out = []
        for k2, rows in self._by_prop.get(key[:4], ()):
            if k2[4] == key[4] or values_agree(k2[5], key[5]):
                out.extend(rows)
        return out

    def independent(self, key: Tuple) -> Dict:
        rows = self._claim_mentions(key)
        spans = [e for r in rows for e in r["evidence"]]
        got = self.sources.independent_count(spans)
        got["extractors"] = sorted({r["extractor"] for r in rows})
        return got

    # ── the graph as it stands ──────────────────────────────────────────────────────────────

    def existing_entity(self, change: Dict) -> Optional[Dict]:
        et = change.get("entity_type")
        key = change.get("entity_key") or (change.get("properties") or {}).get("name")
        ck = (et, _norm(key))
        if ck not in self._entity_cache:
            eid = _trust._entity_id(self.s, et, key, change.get("properties") or {})
            row = None
            if eid:
                rows = self.s.entities_by_ids([eid])
                row = rows[0] if rows else None
                if row is not None and isinstance(row.get("properties"), str):
                    import json
                    row = {**row, "properties": json.loads(row["properties"])}
            self._entity_cache[ck] = row
        return self._entity_cache[ck]

    def endpoint_exists(self, etype: str, key: str) -> bool:
        eid = _trust._endpoint_id(self.s, etype, key)
        return bool(eid and self.s.entities_by_ids([eid]))

    def doc_date(self, doc_id: str):
        if doc_id not in self._doc_dates:
            text = (self.sources.docs.get(doc_id) or {}).get("text") or ""
            # the AUTHORITATIVE date (canongraph/docdates: metadata, cover, file name, stated
            # date, a person's correction) — the header alone missed file-name-dated documents
            self._doc_dates[doc_id] = timescope.doc_interval(self.s, doc_id, text)
        return self._doc_dates[doc_id]

    def quote(self, span: Dict) -> str:
        if span.get("cites") == "file_name":
            # CG 2.6: a file-name citation reads as the document's file name, never as its text
            import os
            src = (self.sources.docs.get(span.get("doc_id")) or {}).get("source") or ""
            return os.path.basename(src)
        text = (self.sources.docs.get(span.get("doc_id")) or {}).get("text") or ""
        a, b = span.get("char_start"), span.get("char_end")
        if not isinstance(a, int) or not isinstance(b, int) or not 0 <= a <= b <= len(text):
            return ""
        return text[a:b]

    def sentence_bounds(self, span: Dict, cap: int = 600):
        """(start, end) in the document of the sentence(s) holding a span, stripped of edge
        whitespace — or the span itself when that sentence is longer than `cap`. None when the
        span does not fit the document."""
        text = (self.sources.docs.get(span.get("doc_id")) or {}).get("text") or ""
        a, b = span.get("char_start"), span.get("char_end")
        if not isinstance(a, int) or not isinstance(b, int) or not 0 <= a <= b <= len(text):
            return None
        import re
        dot = text.rfind(". ", 0, a)
        # cg32: no ". " before the span (it opens the document) starts the sentence at 0, not 1
        lo = max(dot + 2 if dot >= 0 else 0, text.rfind("\n", 0, a) + 1, 0)
        m = re.compile(r"[.!?](?=\s|$)|\n").search(text, b)
        hi = m.end() if m else len(text)
        if hi - lo > cap:
            return a, b
        while lo < hi and text[lo].isspace():
            lo += 1
        while hi > lo and text[hi - 1].isspace():
            hi -= 1
        return lo, hi

    def sentence(self, span: Dict, cap: int = 600) -> str:
        """The sentence(s) holding a span — a bare-name span cannot state a type, its sentence
        can. Used for the scorer's quote and the spot-check card."""
        got = self.sentence_bounds(span, cap)
        if got is None:
            return ""
        text = (self.sources.docs.get(span.get("doc_id")) or {}).get("text") or ""
        return text[got[0]:got[1]]

    def time_scopes(self, change: Dict, evidence: List[Dict]) -> Dict[str, Dict]:
        """{prop: scope} for the finding's properties, read from the quote that states each."""
        out = {}
        for k, v in (change.get("properties") or {}).items():
            if k in _IDENTITY or _is_empty(v):
                continue
            for sp in evidence:
                q = self.quote(sp)
                if q and str(v).casefold() in q.casefold():
                    sc = timescope.scope_in(q, str(v), self.doc_date(sp.get("doc_id")),
                                            self.fy_start)
                    if sc:
                        out[k] = sc
                        break
        return out

    # ── one finding ─────────────────────────────────────────────────────────────────────────

    def features(self, pid: str) -> Dict[str, Any]:
        p = self.fold.proposals.get(pid) or {}
        change = p.get("change") or {}
        sig = p.get("signals") or {}
        evidence = [e for e in (p.get("evidence") or []) if isinstance(e, dict)]
        quotes = [self.quote(e) for e in evidence]
        kind = change.get("kind")
        f: Dict[str, Any] = {"proposal_id": pid, "change_kind": kind,
                             "stratum": policy.stratum_of(change, extractor_of(p)),
                             "extractor": extractor_of(p),
                             "score": p.get("score"), "undone": pid in self.fold.undone,
                             "ambiguous": bool(sig.get("ambiguous")),
                             "far": bool(sig.get("far")),
                             # CG 2.8 (canongraph/relcues.py): the joining words do not state it
                             "unsupported": bool(sig.get("unsupported")),
                             # stated only through a resolved reference ("she", "the company"),
                             # canongraph/coref.py — the spotter's and the conductor's marking
                             "coref": sig.get("basis") == "coref" or bool(sig.get("coref")),
                             "doc_ids": sorted({e["doc_id"] for e in evidence})}
        if kind == "relationship" and not f["unsupported"] and f["extractor"] == "gliner2" and \
                (getattr(self.fold, "vetoed", None) or {}).get(pid, {}).get("legacy_prose"):
            # cg119 (autonomy/legacy_prose.py): a prose edge put back for review is held as a
            # new one is - the policy takes it again only when a second source states it
            f["unsupported"] = True
        if kind == "entity":
            props = change.get("properties") or {}
            name = change.get("entity_key") or props.get("name") or ""
            from ..spotter import looks_like_a_name
            f["name_like"] = sig.get("name_like", looks_like_a_name(name))
            lq = [q.casefold() for q in quotes]
            ok = bool(name) and any(_norm(name) in " ".join(q.split()) for q in lq)
            derived = set(sig.get("derived_props") or ())   # given by the filing pass, not read
            for k, v in props.items():
                if k in _IDENTITY or k in derived or _is_empty(v):
                    continue
                if not any(str(v).casefold() in q for q in lq):
                    ok = False
            # Graph 2.0 B3: a table cell the document text does not hold (long tables are clipped
            # in the text) is cited by its address, checked at planning time to hold the name
            f["verified_quote"] = ok or (bool(sig.get("cell_cited")) and bool(name)
                                         and not any(k not in _IDENTITY and k not in derived
                                                     and not _is_empty(v)
                                                     for k, v in props.items()))
        elif kind == "relationship":
            a, b = _norm(change.get("from_key")), _norm(change.get("to_key"))
            both = [q for q in quotes if a and b and a in _norm(q) and b in _norm(q)]
            anc = sig.get("anchor") if isinstance(sig.get("anchor"), dict) else {}
            if not both and anc.get("subject") and _norm(anc["subject"]) in (a, b):
                # CG 2.5 subject anchoring (canongraph/subject.py): "The Company competes with X"
                # names only X; the subject is named by a SECOND span of the same document (the
                # anchor). Verified when one quote names the other end and, in that one document,
                # a quote names the subject — so both ends are still read off the page.
                other = b if _norm(anc["subject"]) == a else a
                core = "".join(w for w in re.findall(r"[^\W_]+", a if other == b else b))
                one_doc = len({e.get("doc_id") for e in evidence}) == 1
                names_other = any(other in _norm(q) for q in quotes) or bool(sig.get("cell_cited"))
                names_subj = any(core and core in "".join(re.findall(r"[^\W_]+", _norm(q)))
                                 for q in quotes)
                both = [True] if (one_doc and names_other and (names_subj or len(quotes) >= 2
                                                               or sig.get("cell_cited"))
                                  ) else []
                f["anchored"] = bool(both)
            if not both and sig.get("cell_cited") and isinstance(sig.get("table"), dict) \
                    and sig["table"].get("names_checked"):
                # cg46 row links (tabular/rowlinks.py): the document text does not hold the table;
                # the row's cells were checked at planning time to name both ends
                both = [True]
            f["verified_quote"] = bool(both)
            from ..spotter import looks_like_a_name
            f["name_like"] = sig.get("both_named", looks_like_a_name(change.get("from_key") or "")
                                     and looks_like_a_name(change.get("to_key") or ""))
            f["ends_exist"] = (self.endpoint_exists(change.get("from_type"), change.get("from_key"))
                               and self.endpoint_exists(change.get("to_type"),
                                                        change.get("to_key")))
        else:
            f["verified_quote"] = False
        # ── corroboration, per claim ─────────────────────────────────────────────────────────
        per_claim = []
        for key in self.claim_keys(change):
            got = self.independent(key)
            per_claim.append({"claim": _claim_label(key), "independent": got["independent"],
                              "documents": got["documents"], "extractors": got["extractors"],
                              "copies": got["copies"]})
        f["claims"] = per_claim
        f["min_independent"] = min((c["independent"] for c in per_claim), default=0)
        f["corroborated"] = bool(per_claim) and f["min_independent"] >= 2
        f["extractor_agreement"] = any(len(set(c["extractors"]) - {"agent"}) >= 2
                                       for c in per_claim)
        # ── the scorer (optional) ────────────────────────────────────────────────────────────
        # The local model's one-pass check (autonomy/scoring.py) is a VETO, never a boost: when it
        # reads the quote as more likely NOT stating the claim (p(no) >= SCORER_VETO) the finding
        # cannot be accepted automatically. MEASURED on the labelled e2e corpus
        # (scripts/autonomy_eval.py): among the spotter's score >= 0.95 findings the veto removed
        # 8 of 10 wrong ones and 4 of 37 right ones. Its p(yes) is NOT calibrated (agreement with
        # the labels at 0.5 is ~0.65), which is why it may only lower, and why spot-checks — not
        # the scorer — are what promote a type.
        scored = self.fold.scored.get(pid)
        f["scorer"] = ({"p_yes": scored["probs"].get("yes"), "probs": scored["probs"],
                        "model_id": (scored.get("model") or {}).get("model_id")}
                       if scored else None)
        f["scorer_veto"] = bool(scored) and float(scored["probs"].get("no") or 0.0) >= SCORER_VETO
        # Graph 2.0 L2 (canongraph/linking.py): the VERIFIER re-read an agent's or the assistant's
        # acceptance and found its quote does not state it — demoted; never re-accepted
        # automatically while that veto stands (a person decides, or undoes the veto)
        vt = (getattr(self.fold, "vetoed", None) or {}).get(pid)
        f["verifier_veto"] = None
        if vt and vt.get("verifier"):
            why = next((d.get("why") for d in vt.get("doubts") or []
                        if isinstance(d, dict) and d.get("proposal_id") == pid), None)
            f["verifier_veto"] = why or "the verifier read the quote as not stating it"
        f["policy_score"] = p.get("score")
        f["awaiting_scorer"] = bool(sig.get("awaiting_scorer")) and not scored
        # ── against the graph ────────────────────────────────────────────────────────────────
        f.update(conflict=False, changes_existing=False, history=False, conflicts={})
        if kind == "entity":
            scopes = sig.get("time_scope") or self.time_scopes(change, evidence)
            f["time_scope"] = scopes
            known = self.existing_entity(change)
            et = change.get("entity_type")
            if known is not None:
                for k, v in (change.get("properties") or {}).items():
                    if k in _IDENTITY or _is_empty(v):
                        continue
                    have = (known.get("properties") or {}).get(k)
                    if _is_empty(have):
                        continue
                    if values_agree(have, v):
                        # CG 2.6: the same value stated as OVER ("former CFO", "CFO until
                        # 2023") is not a corroboration of a current value — it ENDS it. A
                        # person sees it (the engine never ends a value by itself).
                        inc = scopes.get(k)
                        if timescope.is_ended(inc):
                            ksrcs = self.trust.value_sources(known["entity_id"], k, have)
                            kscope = next((s.get("time_scope") for s in ksrcs
                                           if s.get("time_scope")), None) \
                                or self._scope_from_sources(ksrcs, k, have)
                            if not timescope.is_ended(kscope):
                                f["changes_existing"] = True
                                f["ends_existing"] = True
                                f["conflicts"][k] = {"known": have, "incoming": v, "ends": True,
                                                     "known_trust": _trust.best(
                                                         s["trust"] for s in ksrcs),
                                                     "known_scope": _public(kscope),
                                                     "incoming_scope": _public(inc)}
                        continue
                    f["changes_existing"] = True
                    known_srcs = self.trust.value_sources(known["entity_id"], k, have)
                    known_scope = next((s.get("time_scope") for s in known_srcs
                                        if s.get("time_scope")), None) \
                        or self._scope_from_sources(known_srcs, k, have)
                    incoming_scope = scopes.get(k)
                    # A HISTORY needs at least one side DATED BY ITS QUOTE; the other side may
                    # fall back to its document's date. Two undated values from two differently
                    # dated documents stay a conflict — that is supersession-by-guess.
                    hist = None
                    basis = None
                    if known_scope or incoming_scope:
                        hist = timescope.order_as_history(
                            known_scope or self._doc_scope(known_srcs),
                            incoming_scope or self._doc_scope([{"evidence": evidence}]))
                        basis = "time_scope" if hist else None
                    known_trust = _trust.best(s["trust"] for s in known_srcs)
                    held = None
                    if hist is None and not (_bound_scope(known_scope)
                                             or _bound_scope(incoming_scope)):
                        # THE RECENCY RULE (docdates/recency.py, CG 2.7): neither quote dates its
                        # value, but the two DOCUMENTS' dates do not overlap and the property can
                        # change — the newer source's value is current, the older is history.
                        # The same rule the conflicts engine and the radar apply.
                        ks, ins = self._doc_scope(known_srcs), \
                            self._doc_scope([{"evidence": evidence}])
                        d = self._recency(et, k, ks, ins, have, v, known_trust, known_srcs,
                                          evidence)
                        if d["update"]:
                            o = d["order"]
                            hist = ("a", "b") if o == "a_then_b" else ("b", "a")
                            basis = "newer_source"
                        else:
                            held = d.get("held")
                    entry = {"known": have, "incoming": v, "known_trust": known_trust,
                             "known_scope": _public(known_scope),
                             "incoming_scope": _public(incoming_scope)}
                    if basis:
                        entry["history_basis"] = basis
                    if held:
                        entry["held"] = held
                    if k in self.sv.get(et, set()):
                        if hist is not None:
                            f["history"] = True
                            entry["history"] = ("known_then_incoming" if hist == ("a", "b")
                                                else "incoming_then_known")
                        else:
                            f["conflict"] = True
                    if known_trust in _trust.UNREVIEWED and not entry.get("history"):
                        # A disagreement with a value only the ENGINE vouched for re-opens it —
                        # single-valued or not (a tentative `employer` another document
                        # contradicts is as unsettled as a tentative `role`).
                        entry["reopens"] = [s.get("proposal_id") for s in known_srcs
                                            if s.get("proposal_id")]
                    f["conflicts"][k] = entry
            ents = list(f["conflicts"].values())
            # The newer document's values may land like any new fact (the policy still decides —
            # corroboration, calibration) when EVERY disagreement is a newer-source history in
            # which the incoming value is the newer one and the older value is only the
            # engine's word. A value a person confirmed or an agent wrote is never overwritten
            # automatically: the recency rule holds that pair for a person (a conflict).
            f["newer_source_wins"] = bool(ents) and not f["conflict"] and all(
                e.get("history_basis") == "newer_source"
                and e.get("history") == "known_then_incoming"
                and e.get("known_trust") in _trust.UNREVIEWED for e in ents)
            # CG 2.7: a finding from an OLDER source whose every disagreement is a history in
            # which it is the EARLIER value (and changeable — the recency rule, or its quote dates
            # it) is recorded as DATED HISTORY by the engine (engine.sweep → `record_history`),
            # undoable; it never moves the current value.
            f["older_history"] = bool(ents) and not f["conflict"] and all(
                e.get("history") == "incoming_then_known" and not e.get("ends")
                for e in ents)
        if kind in ("entity", "relationship"):
            bb = self._below_bar(f, change)
            if bb:
                f["below_bar"] = bb
            # Graph 2.0 G3 (canongraph/shapes.py): the topology's domain / range, cardinality,
            # required properties and value types — a violation is a doubt, never a write
            try:
                from .. import shapes as _shapes
                known = self.existing_entity(change) if kind == "entity" else None
                why = _shapes.violation(self.S._topo(), change, self.s,
                                        (known or {}).get("properties"))
            except Exception:  # noqa: BLE001 - a shape check never fails the read
                why = None
            if why:
                f["shape"] = why
        return f

    def _below_bar(self, f: Dict[str, Any], change: Dict) -> Optional[Dict[str, Any]]:
        """cg36 (canongraph/precision.py): the finding's extraction path, when its measured
        precision is below the bar for automatic writing (None when cleared or off)."""
        from .. import precision as _prec
        if not _prec.enabled() or f.get("extractor") not in _prec.ENGINE_EXTRACTORS:
            return None
        types = getattr(self, "_doc_types_cache", None)
        if types is None:
            try:
                from ..doctypes import fold as _dtf
                types = _dtf.types(self.s)
            except Exception:  # noqa: BLE001
                types = {}
            self._doc_types_cache = types
        from ..doctypes.profiles import type_class
        kind = change.get("kind")
        what = (type_class(change.get("entity_type")) if kind == "entity"
                else str(change.get("rel_key") or ""))
        v = _prec.finding_verdict(f.get("extractor"), kind, what,
                                  [types.get(d) for d in f.get("doc_ids") or []])
        return None if v.get("cleared") else v

    def _recency(self, et, prop, ks, ins, have, v, known_trust, known_srcs, evidence) -> Dict:
        """docdates.recency.decide for a held value (known) vs a finding (incoming)."""
        fam = self._family_recency(known_srcs, evidence, known_trust)
        if fam is not None:
            return fam
        from ..docdates import recency
        a = (ks["from_month"], ks["to_month"]) if ks and ks.get("from_month") is not None \
            else None
        b = (ins["from_month"], ins["to_month"]) if ins and ins.get("from_month") is not None \
            else None
        rel = self._reliability()
        wk = min((rel.weight(sp.get("doc_id")) for s in known_srcs
                  for sp in (s.get("evidence") or []) if isinstance(sp, dict)), default=1.0)
        wi = min((rel.weight(sp.get("doc_id")) for sp in (evidence or [])
                  if isinstance(sp, dict)), default=1.0)
        try:
            desc = recency.description_of(self.S._topo(), et, prop)
        except Exception:  # noqa: BLE001
            desc = None
        return recency.decide(a, b, prop=prop, description=desc, values=(have, v),
                              trusts=(known_trust, None), weights=(wk, wi))

    def _family_recency(self, known_srcs, evidence, known_trust) -> Optional[Dict]:
        """cg36 (canongraph/families): when every document behind the held value and every
        document behind the finding are members of ONE family, the member order decides — the
        newer version's value is current, the older one history — whatever the documents' dates
        say (versions of one workbook often share a date). A person's or an agent's older value
        is still held for a person. None when they are not one family."""
        kd = {sp.get("doc_id") for s_ in known_srcs for sp in (s_.get("evidence") or [])
              if isinstance(sp, dict) and sp.get("doc_id")}
        idocs = {sp.get("doc_id") for sp in (evidence or []) if isinstance(sp, dict)
                 and sp.get("doc_id")}
        if not kd or not idocs or kd & idocs:
            return None
        try:
            from ..families import fold as _ff
            fam = _ff.families(self.s)
        except Exception:  # noqa: BLE001
            return None
        of, rank = fam.get("of") or {}, fam.get("rank") or {}
        fids = {of.get(d) for d in kd | idocs}
        if len(fids) != 1 or None in fids:
            return None
        if min(rank.get(d, 0) for d in idocs) > max(rank.get(d, 0) for d in kd):
            if known_trust in ("confirmed", "agent"):
                return {"order": "a_then_b", "update": False,
                        "held": "the older version's value was confirmed by a person or written "
                                "by an agent — a newer version never replaces it automatically"}
            return {"order": "a_then_b", "update": True, "held": None, "family": True}
        if max(rank.get(d, 0) for d in idocs) < min(rank.get(d, 0) for d in kd):
            return {"order": "b_then_a", "update": True, "held": None, "family": True}
        return None

    def _reliability(self):
        rel = getattr(self, "_rel", None)
        if rel is None:
            from ..conflicts import reliability as _rel
            try:
                rel = _rel.from_store(self.s)
            except Exception:  # noqa: BLE001
                rel = _rel.Reliability()
            self._rel = rel
        return rel

    def _scope_from_sources(self, srcs: List[Dict], prop: str, value) -> Optional[Dict]:
        """An accepted value's scope when none was recorded: read it from its quote, falling back
        to its document's own date (an unscoped value is taken as true when it was written)."""
        for s in srcs:
            for sp in s.get("evidence") or []:
                q = self.quote(sp)
                if q and str(value).casefold() in q.casefold():
                    sc = timescope.scope_in(q, str(value), self.doc_date(sp.get("doc_id")),
                                            self.fy_start)
                    if sc:
                        return sc
        return None

    def _doc_scope(self, srcs: List[Dict]) -> Optional[Dict]:
        """An undated value is taken as true when its document was written. With several sources
        the LATEST document date is used — the value was still being asserted then, so a history
        may only begin after it (the conservative reading: an Overview dated September 2026 that
        says CFO is not "previously CFO" to a call that says COO since July)."""
        best = None
        for s in srcs:
            for sp in s.get("evidence") or []:
                d = self.doc_date(sp.get("doc_id"))
                if d and (best is None or d[1] > best[1]):
                    best = d
        if best is None:
            return None
        return {"as_of": timescope._label(*best), "text": "document date",
                "from_month": best[0], "to_month": best[1]}


def _bound_scope(scope: Optional[Dict]) -> bool:
    """A scope the QUOTE gave the value (not the document-date fallback)."""
    return bool(scope) and scope.get("text") != "document date"


def _public(scope: Optional[Dict]) -> Optional[Dict]:
    return {k: scope[k] for k in ("valid_from", "as_of", "valid_until", "ended", "text")
            if k in scope} if scope else None


def _claim_label(key: Tuple) -> str:
    if key[0] == "E":
        return f"{key[1]}: {key[2]}"
    if key[0] == "P":
        return f"{key[1]}: {key[2]} · {key[3]} = {key[5]}"
    return f"{key[1]}: {key[2]} -> {key[3]}"
