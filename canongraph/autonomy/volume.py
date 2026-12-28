"""Review volume (cg32): two model-free passes that take what carries no decision out of Needs you.

Measured on a real diligence memory (289 documents, ~2,400 pending findings): about half of the
queue was findings nobody could act on — a common noun mentioned once with nothing said about it,
or a relationship whose endpoint was never filed as a node — and a few dozen restated what the
memory already held. Both passes are POLICY decisions recorded as events, shown in Activity as one
entry per pass, undoable exactly, and switchable (`CG_SET_ASIDE` / `CG_AUTO_KNOWN`, or the memory's
`autonomy_setting` — admin, `POST /api/v1/autonomy {set_aside, known}`).

SET ASIDE (`plan_set_aside`, `set_aside_pass`) — admission's demotion semantics applied to PENDING
findings. A finding is set aside (`proposal_set_aside`, actor `policy:set-aside`; the row's status
becomes `set_aside`) when it is ZERO-VALUE:

  entity        an extractor's (GLiNER2, a prose pattern, the local model — never a table row, never
                an agent's), no property beyond its name, its name in at most ONE passage across the
                whole memory (every finding of any type with that name counted), no node of that name
                in the graph, no relationship that could land naming it, AND a weak name — not a
                name at all (a common noun, a number) or a low-salience one (admission.low_salience:
                a common-noun type, a score below 0.9, an unsure single word). A confidently read
                proper name stays in Needs you even when mentioned once: admission measured that
                such names are usually right;
  relationship  an endpoint that is neither in the graph nor filed as a live finding (it was never
                admitted as a node — a role noun, a label — or it was itself set aside); cg34: or
                a live finding the endpoint policy would not file (autonomy/endpoints.py — not a
                corroborated proper name), so the edge never waits in Needs you on it.

Nothing is deleted or decided: the row stays decidable (accept / reject work as on a pending row)
and findable under the "Set aside" filter (`GET /v1/proposals?status=set_aside`). It comes back
(`proposal_restored`, same actor) as soon as it earns a place — a second passage, an edge, a value,
an endpoint that lands. A person's restore (undo of the pass, or Restore on the row) PINS it: the
policy never sets it aside again (admission's rule: a person's undo is never overridden).

MENTION LEVEL (Graph 2.0 D2, FIX ROUND 1 I2 — `plan_mentions`, `mention_pass`). In a memory with
a spine (canongraph/spine.py), a finding that can only ever add to MENTIONS — an entity of a type
that is not in the spine, a relationship that is not a spine relation — is not a question about
the graph, and it must not wait unseen either. An extractor's (never an agent's or the local
model's filling pass, never one a person sent back) is HANDLED: accepted by the policy as a
mention-level fact when its evidence passes every gate (`policy.gates_pass`: a verified quote, a
name, no disagreement, the topology's shape) — rule `mention_level`, trust `tentative`, one
activity group, undoable — so it is searchable, citable and resolvable like any mention; or, when
the evidence does not pass, SET ASIDE (reason `mention_level`, by the set-aside pass below, so a
change that makes it pass restores it and the next pass accepts it). Merges and aliases are
identity decisions and are never handled here.

ALREADY KNOWN (`plan_known`, `known_pass`) — a pending finding that restates exactly what the graph
holds (reconcile's `noop` / `corroborate` / `repeats`: the node or edge exists and every value it
carries agrees) is not a decision. It is accepted by the policy as CORROBORATION (rule
`already_known`, trust `tentative`): its citation lands on the existing fact — so a second,
independent document still counts as a source and the ordinary upgrade (`engine.upgrade`) can
lift a tentative fact it confirms — and nothing in the graph changes value. Only extractor findings
(GLiNER2, table, pattern); never a finding a person sent back (an undo), never one that disagrees.
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

SET_ASIDE_ACTOR = "policy:set-aside"
KNOWN_RULE = "already_known"
KNOWN_VERBS = ("noop", "corroborate", "repeats")
# extractors whose zero-value findings may be set aside (a table row is grounded by definition; an
# agent's proposal is an agent's statement, never set aside by the engine)
SET_ASIDE_EXTRACTORS = ("gliner2", "pattern", "model")
KNOWN_EXTRACTORS = ("gliner2", "table", "pattern")

R_ONE_OFF = "one_off"                 # entity: mentioned once, no edge, no value, no table
R_ORPHAN = "endpoint_never_filed"     # relationship: an endpoint is not a node and never will be
R_MENTION = "mention_level"           # D2: can only add to mentions and its evidence fails a gate
R_UNCLEAR = "not_stated"              # cg80: the quote does not clearly state it (below a gate)
R_UNNAMED = "not_a_name"              # cg80: a project / contract written as a generic phrase
R_TABLE_FIGURE = "table_figure"       # cg80: a table row's figures differing from another table's
UNCLEAR_EXTRACTORS = ("gliner2", "pattern")
MENTION_RULE = "mention_level"
MENTION_EXTRACTORS = ("gliner2", "table", "pattern")


def _switch(env: str, fold, key: str) -> Dict[str, Any]:
    v = (os.getenv(env) or "").strip().lower()
    if v in ("0", "off", "false", "no"):
        return {"enabled": False, "source": "env", "reason": f"{env}=off"}
    if v in ("1", "on", "true", "yes"):
        return {"enabled": True, "source": "env", "reason": f"{env}=on"}
    got = (getattr(fold, "settings", None) or {}).get(key) if fold is not None else None
    if got in ("on", "off"):
        return {"enabled": got == "on", "source": "memory",
                "reason": f"this memory's setting is {got}"}
    return {"enabled": True, "source": "default", "reason": "on by default"}


def set_aside_mode(fold=None) -> Dict[str, Any]:
    return _switch("CG_SET_ASIDE", fold, "set_aside")


def known_mode(fold=None) -> Dict[str, Any]:
    return _switch("CG_AUTO_KNOWN", fold, "known")


def _norm(x) -> str:
    return " ".join(str(x or "").split()).casefold()


def _informative(props) -> bool:
    for k, v in (props or {}).items():
        if k == "name" or v in (None, "", [], {}):
            continue
        return True
    return False


def _graph_names(store) -> Optional[Set[str]]:
    """Every node name in the graph (any type, demoted included): a finding about an existing node
    is a restatement or a type variant, never zero-value."""
    out: Set[str] = set()
    try:
        for r in store.query("SELECT natural_key, json_extract(properties, '$.name') AS name "
                             "FROM entity"):
            for v in (r.get("name"), r.get("natural_key")):
                if v:
                    n = _norm(v)
                    out.add(n)
                    if n.startswith("name="):
                        out.add(n[5:])
    except Exception:  # noqa: BLE001 - a backend without the SQL surface sets nothing aside
        return None
    return out


def _spans(p: Dict) -> Set[Tuple[str, str]]:
    return {(e.get("doc_id"), e.get("chunk_id")) for e in
            list(p.get("evidence") or []) + list(p.get("sightings") or [])
            if isinstance(e, dict) and e.get("doc_id")}


def plan_set_aside(S, fold=None, rows: Optional[List[Dict]] = None,
                   unclear: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """{set_aside: {pid: reason}, restore: [pid], considered} — a pure function of the log and the
    graph (no clock): what this pass would set aside and what it would bring back."""
    from ..admission import low_salience
    from ..salience import looks_like_a_quantity
    from ..spotter import looks_like_a_name
    from .features import extractor_of
    from .logfold import cached
    s = S._store()
    fold = fold or cached(s)
    status: Dict[str, str] = {}
    try:
        for r in s.query("SELECT proposal_id, status FROM proposal WHERE status IN "
                         "('pending', 'set_aside')"):
            status[r["proposal_id"]] = r["status"]
    except Exception:  # noqa: BLE001
        return {"set_aside": {}, "restore": [], "considered": 0}
    names = _graph_names(s)
    if names is None:                     # cannot tell what the graph holds: set nothing aside
        return {"set_aside": {}, "restore": [], "considered": 0}
    mentions: Dict[str, Set[Tuple[str, str]]] = {}
    ent_live: Dict[str, Set[str]] = {}            # name -> live (undecided/accepted) entity pids
    rels: List[Tuple[str, Dict, str]] = []          # (pid, change, status)
    for pid, p in fold.proposals.items():
        ch = p.get("change") or {}
        res = (fold.resolutions.get(pid) or {}).get("status")
        if ch.get("kind") == "entity":
            n = _norm(ch.get("entity_key") or (ch.get("properties") or {}).get("name"))
            mentions.setdefault(n, set()).update(_spans(p))
            if res != "rejected":
                ent_live.setdefault(n, set()).add(pid)
        elif ch.get("kind") == "relationship" and res != "rejected":
            rels.append((pid, ch, res or status.get(pid, "pending"),
                         bool((p.get("signals") or {}).get("table"))))
    # entities that are zero-value on everything but edges
    e0: Dict[str, str] = {}                        # pid -> name
    for pid, st in status.items():
        p = fold.proposals.get(pid)
        if p is None or pid in fold.pinned or pid in fold.undone:
            continue
        ch = p.get("change") or {}
        if ch.get("kind") != "entity" or extractor_of(p) not in SET_ASIDE_EXTRACTORS:
            continue
        if (p.get("signals") or {}).get("table") or _informative(ch.get("properties")):
            continue
        raw = ch.get("entity_key") or (ch.get("properties") or {}).get("name")
        n = _norm(raw)
        if not n or n in names or len(mentions.get(n) or ()) > 1:
            continue
        # admission's measured rule: a confidently read multi-word proper name mentioned once is
        # usually RIGHT (demoting every lone one-off removed seven right nodes for each wrong one)
        # — it stays in Needs you; a common noun, a number, or a weakly read name is set aside
        if looks_like_a_name(str(raw or "")) and not looks_like_a_quantity(str(raw or "")) and \
                not low_salience(ch.get("entity_type") or "", str(raw or ""), p.get("score")):
            continue
        e0[pid] = n
    # cg34 (autonomy/endpoints.py): an edge may wait on a not-yet-a-node end only when that end is
    # one the endpoint policy would FILE (a corroborated proper name) — the same verdict, so the
    # import-time pass and this one never set aside and restore the same edge in turn
    from . import endpoints as _ep
    ep = _ep.Evaluator(S, fold) if _ep.enabled() else None

    def _fileable(n: str, t: str, k: str, table: bool) -> bool:
        return ep is None or _ep.edge_alive(ep, t or "", k or "", table)

    _typed: Dict[Tuple[str, str], bool] = {}

    def _node(n: str, t: str, k: str) -> bool:
        """Is this end a node? With the endpoint policy on, a node OF THE EDGE'S TYPE (an edge to
        "X" as a person cannot land on "X" the organization — the policy reads it the same way)."""
        if ep is None:
            return n in names
        key = (t or "", n)
        if key not in _typed:
            _typed[key] = _ep._endpoint_exists(s, t or "", k or "")
        return _typed[key]

    # fixed point: an entity set aside cannot keep an edge alive, and an edge whose endpoint is
    # neither a node nor a live finding cannot keep an entity alive
    cand = dict(e0)
    while True:
        dead_names = {n for n in set(cand.values())
                      if not ((ent_live.get(n) or set()) - set(cand))}
        alive = lambda n: n in names or (n in ent_live and n not in dead_names)  # noqa: E731
        orphans: Dict[str, str] = {}
        live_ends: Set[str] = set()
        for pid, ch, st, tbl in rels:
            a, b = _norm(ch.get("from_key")), _norm(ch.get("to_key"))
            ok_a = _node(a, ch.get("from_type"), ch.get("from_key")) or (
                alive(a) and _fileable(a, ch.get("from_type"), ch.get("from_key"), tbl))
            ok_b = _node(b, ch.get("to_type"), ch.get("to_key")) or (
                alive(b) and _fileable(b, ch.get("to_type"), ch.get("to_key"), tbl))
            if st == "accepted" or (ok_a and ok_b):
                live_ends.update((a, b))
            else:
                orphans[pid] = R_ORPHAN
        nxt = {pid: n for pid, n in cand.items() if n not in live_ends}
        if nxt == cand:
            break
        cand = nxt
    out: Dict[str, str] = {pid: R_ONE_OFF for pid in cand}
    for pid, why in orphans.items():
        p = fold.proposals.get(pid) or {}
        if pid in status and pid not in fold.pinned and pid not in fold.undone \
                and extractor_of(p) != "agent":
            out[pid] = why
    for pid, why in _mention_level(S, fold, status, accept=False).items():
        if pid not in out:
            out[pid] = why
    for pid, why in (_unclear(S, fold, status) if unclear is None else
                     {p: w for p, w in unclear.items() if p in status and p not in fold.pinned
                      and p not in fold.undone}).items():
        if pid not in out:
            out[pid] = why
    for pid, why in _schema_quiet(fold, status).items():
        if pid not in out:
            out[pid] = why
    from . import quiet as _quiet           # cg83: uncertain merges and evidence-failing findings
    for pid, why in _quiet.aside_plan(S, fold, status).items():
        if pid not in out:
            out[pid] = why
    restore = sorted(pid for pid, m in fold.set_aside.items()
                     if m.get("actor") == SET_ASIDE_ACTOR and pid not in out
                     and status.get(pid) == "set_aside")
    new = {pid: why for pid, why in out.items() if status.get(pid) == "pending"}
    return {"set_aside": new, "restore": restore, "considered": len(status),
            "zero_value": len(out)}


def set_aside_pass(S, actor: str = SET_ASIDE_ACTOR) -> Dict[str, Any]:
    """Run the set-aside pass: one `proposal_set_aside` marker (and one `proposal_restored` for
    what earned its place back) under ONE activity group. Returns counts and the group id."""
    from .logfold import cached
    s = S._store()
    fold = cached(s)
    mode = set_aside_mode(fold)
    if not mode["enabled"]:
        return {"set_aside": 0, "restored": 0, "skipped": mode["reason"]}
    if os.getenv("CG_READ_ONLY") == "1":
        return {"set_aside": 0, "restored": 0, "skipped": "read-only"}
    # cg80: the features read behind `not_stated` are computed BEFORE the write lock (a person's
    # accept or undo is not held up by them); the set-aside event only moves rows that are still
    # pending, so a decision made in between is never overwritten
    try:
        st0 = {r["proposal_id"]: r["status"] for r in s.query(
            "SELECT proposal_id, status FROM proposal WHERE status IN ('pending', 'set_aside')")}
        pre = _unclear(S, fold, st0)
    except Exception:  # noqa: BLE001 - computed under the lock instead
        pre = None
    with s.write_lock():
        fold = cached(s)
        pl = plan_set_aside(S, fold, unclear=pre)
        if not pl["set_aside"] and not pl["restore"]:
            return {"set_aside": 0, "restored": 0, "zero_value": pl.get("zero_value", 0)}
        gid = f"setaside:{s.head_event_id()}"
        at = datetime.now(timezone.utc).isoformat()
        evs = []
        if pl["set_aside"]:
            ids = sorted(pl["set_aside"])
            evs.append({"kind": "proposal_set_aside", "actor": actor, "payload": {
                "proposal_ids": ids, "reasons": {pid: pl["set_aside"][pid] for pid in ids},
                "actor": actor, "activity": gid, "at": at}})
        if pl["restore"]:
            evs.append({"kind": "proposal_restored", "actor": actor, "payload": {
                "proposal_ids": pl["restore"], "actor": actor, "activity": gid, "at": at,
                "reason": "earned a place: a second passage, an edge, a value or a landed "
                          "endpoint"}})
        s.append_events(evs)
        s.apply_incremental(floor=S._demote_floor())
        S._projector().project()
    return {"set_aside": len(pl["set_aside"]), "restored": len(pl["restore"]), "group_id": gid,
            "zero_value": pl.get("zero_value", 0)}


def restore(S, proposal_ids: List[str], actor: str, group_id: Optional[str] = None) -> Dict:
    """A PERSON brings set-aside findings back to Needs you — pinned: never set aside again."""
    from .logfold import cached
    s = S._store()
    with s.write_lock():
        fold = cached(s)
        ids = sorted({pid for pid in proposal_ids if pid in fold.set_aside})
        if not ids:
            return {"restored": 0, "proposal_ids": []}
        s.append_events([{"kind": "proposal_restored", "actor": actor, "payload": {
            "proposal_ids": ids, "actor": actor, "by_person": True,
            "at": datetime.now(timezone.utc).isoformat(),
            **({"undo_of": group_id} if group_id else {})}}])
        s.apply_incremental(floor=S._demote_floor())
        S._projector().project()
    return {"restored": len(ids), "proposal_ids": ids}


# ── mention level (Graph 2.0 D2) ────────────────────────────────────────────────────────────

def _mention_level(S, fold, status: Dict[str, str], accept: bool) -> Dict[str, str]:
    """{pid: reason} of the undecided mention-level extractor findings whose evidence passes
    every gate (`accept=True`: to accept) or does not (`accept=False`: to set aside)."""
    from .. import spine
    from . import policy
    from .features import Context, extractor_of
    s = S._store()
    spec = spine.spec_of(s)
    if spec is None:
        return {}
    cands = []
    for pid, st in status.items():
        p = fold.proposals.get(pid)
        if p is None or pid in fold.pinned or pid in fold.undone:
            continue
        if st == "set_aside" and (fold.set_aside.get(pid) or {}).get("reason") != R_MENTION:
            continue
        ch = p.get("change") or {}
        if ch.get("kind") not in ("entity", "relationship") or \
                extractor_of(p) not in MENTION_EXTRACTORS:
            continue
        if spine.finding_reaches_graph(spec, ch):
            continue
        cands.append(pid)
    if not cands:
        return {}
    ctx = Context(S)                      # a writer's own (features.Context.shared is for reads)
    out: Dict[str, str] = {}
    for pid in cands:
        try:
            f = ctx.features(pid)
            ok, why = policy.gates_pass(f)
        except Exception:  # noqa: BLE001 - unreadable: left where it is
            continue
        if f.get("awaiting_scorer"):
            continue                     # the local model's check is coming: decided then
        if ok == accept:
            out[pid] = why if accept else R_MENTION
    return out


def unclear_mode(fold=None) -> Dict[str, Any]:
    """`CG_SET_ASIDE_UNCLEAR=off` turns the `not_stated` rule off (an engine switch; on by
    default). Not a per-memory setting."""
    return _switch("CG_SET_ASIDE_UNCLEAR", None, "set_aside_unclear")


def _unclear(S, fold, status: Dict[str, str]) -> Dict[str, str]:
    """cg80 — {pid: R_UNCLEAR} for the undecided extractor findings whose quote does not clearly
    state them: below a policy gate (the words between the names do not state the relation, no
    quoted span, one span read as two types, endpoints far apart), resolved only through a
    reference ("she", "the company"), or doubted by the local model's check. The graph is a map
    and answers come from the documents, so these are not questions for a person: set aside,
    findable, restored by themselves when a second source states them (the pass then no longer
    returns them). Never a disagreement (conflict, history, a changed value), never an agent's or
    the local model's own finding, never one a person restored or sent back.

    Keyed on the specific "not stated" signals only — no verified quote, endpoints in different
    sentences, words that do not state the relation (uncorroborated), a reference instead of a
    name, a type the extractor could not settle, the model's or verifier's doubt — NEVER on the
    auto-accept gate as a whole: a finding below the precision bar, one whose endpoint is still a
    finding, or a common noun keeps waiting where it was (review cg80 #5)."""
    from .. import salience_gate as _sg
    from .features import Context, extractor_of
    if not unclear_mode(fold)["enabled"]:
        return {}
    cands = []
    for pid, st in status.items():
        p = fold.proposals.get(pid)
        if p is None or pid in fold.pinned or pid in fold.undone:
            continue
        if st == "set_aside" and (fold.set_aside.get(pid) or {}).get("reason") not in (
                R_UNCLEAR, R_UNNAMED, R_TABLE_FIGURE):
            continue
        ch = p.get("change") or {}
        ex = extractor_of(p)
        if ch.get("kind") not in ("entity", "relationship") or \
                ex not in UNCLEAR_EXTRACTORS + ("table",):
            continue
        if ex == "table" and (ch.get("kind") != "entity" or not table_figures_mode()["enabled"]):
            continue
        cands.append(pid)
    if not cands:
        return {}
    ctx = Context(S)
    out: Dict[str, str] = {}
    for pid in cands:
        try:
            f = ctx.features(pid)
        except Exception:  # noqa: BLE001 - unreadable: left where it is
            continue
        if extractor_of(fold.proposals.get(pid) or {}) == "table":
            if _table_figures_only(f):
                out[pid] = R_TABLE_FIGURE
            continue                     # a table row is grounded by its cells: no quote rules
        if f.get("conflict") or f.get("history") or f.get("changes_existing") or f.get("shape"):
            continue                     # a real question stays with the person
        if f.get("awaiting_scorer"):
            continue                     # the local model's check is coming
        if f.get("undone"):
            continue
        ch = (fold.proposals.get(pid) or {}).get("change") or {}
        if ch.get("kind") == "entity" and ch.get("entity_type") in _sg.UNNAMED_TYPES and \
                not _sg._named(str(ch.get("entity_key") or "")):
            out[pid] = R_UNNAMED          # tag less, for findings filed before it (and patterns)
            continue
        rel = f.get("change_kind") == "relationship"
        if (f.get("verifier_veto") or f.get("scorer_veto") or f.get("coref")
                or not f.get("verified_quote") or f.get("ambiguous")
                or (rel and f.get("far"))
                or (rel and f.get("unsupported") and not f.get("corroborated"))):
            out[pid] = R_UNCLEAR
    return out


R_SCHEMA = "schema_automatic"
# Only what the ENGINE filed by itself: the auto-schema pass's property questions (origin
# `topology_induction`, rationale "auto-schema: ..."). `drift` is how an AGENT argues for an
# extension (handoff.py) — never set aside here (review cg80 #6).
SCHEMA_ORIGINS = ("topology_induction",)


def _schema_quiet(fold, status: Dict[str, str]) -> Dict[str, str]:
    """cg80 — a schema question the engine filed by itself (auto-schema properties, drift) is not
    a person's to answer: the schema grows automatically. Set aside (findable, restorable);
    `CG_SCHEMA_QUESTIONS=on` keeps them in Needs you. A schema change an agent or a person asked
    for (the local model's design, `schema(op=...)`) is never touched."""
    if (os.getenv("CG_SCHEMA_QUESTIONS") or "off").strip().lower() in ("1", "on", "true", "yes"):
        return {}
    out: Dict[str, str] = {}
    for pid, st in status.items():
        p = fold.proposals.get(pid)
        if p is None or pid in fold.pinned or pid in fold.undone:
            continue
        if st == "set_aside" and (fold.set_aside.get(pid) or {}).get("reason") != R_SCHEMA:
            continue
        ch = p.get("change") or {}
        if ch.get("kind") in ("extend", "schema_change") and p.get("origin") in SCHEMA_ORIGINS \
                and str(p.get("rationale") or "").startswith("auto-schema:"):
            out[pid] = R_SCHEMA
    return out


def table_figures_mode(fold=None) -> Dict[str, Any]:
    """`CG_SET_ASIDE_TABLE_FIGURES=off` keeps a table row's differing figures in Needs you."""
    return _switch("CG_SET_ASIDE_TABLE_FIGURES", None, "set_aside_table_figures")


_NUMERIC = re.compile(r"^[-+~≈<>]?[$€£¥]?\s?\d[\d,.]*\s?(?:%|k|m|bn|x)?$", re.IGNORECASE)


_FLAG = frozenset("yes no y n true false on off high medium med low none active inactive".split())


def _numeric(v) -> bool:
    """A figure or a table flag cell (Yes / No, High / Low) — never a word like a role."""
    if isinstance(v, (bool, int, float)):
        return True
    t = str(v or "").strip()
    return bool(_NUMERIC.match(t)) or t.casefold() in _FLAG


def _table_figures_only(f: Dict[str, Any]) -> bool:
    """cg80 — a TABLE row whose only disagreements with the graph are FIGURES that only the engine
    vouched for: a monthly sheet's sign-ups after last month's, a budget column after an actual
    one. The graph is a map, not a store of figures — the tables keep both values, cited by cell
    (`cg.figures`, the `tables` tool), and an ordered series is not a question for a person. Never
    a value a person or an agent stands behind (no `reopens` = someone confirmed it), never a word
    or a role, never a history or an ended value (those already have their own path)."""
    conf = f.get("conflicts") or {}
    if not conf or f.get("history") or f.get("ends_existing") or f.get("shape"):
        return False
    for e in conf.values():
        if not e.get("reopens") or e.get("history") or e.get("ends"):
            return False
        if not (_numeric(e.get("known")) and _numeric(e.get("incoming"))):
            return False
        if e.get("known_scope") and e.get("incoming_scope"):
            # review cg80 M5: both values name their period and still disagree — FY24 revenue
            # 41.2 in one table, 38.9 in another — a real conflict, never set aside
            return False
    return True


def plan_mentions(S, fold=None) -> List[str]:
    """Undecided mention-level findings to accept now (their evidence passes every gate)."""
    from .logfold import cached
    s = S._store()
    fold = fold or cached(s)
    try:
        status = {r["proposal_id"]: r["status"] for r in s.query(
            "SELECT proposal_id, status FROM proposal WHERE status IN ('pending', 'set_aside')")}
    except Exception:  # noqa: BLE001
        return []
    return sorted(_mention_level(S, fold, status, accept=True))


def mention_pass(S) -> Dict[str, Any]:
    """Accept every mention-level finding whose evidence passes the gates — ONE policy append,
    one activity group (`mentions:<head>`), undoable from the feed. Off with the set-aside switch
    (it is the same review-volume decision) or `CG_SPINE_ADMISSION=off`."""
    from . import activity as _activity
    from .logfold import cached
    s = S._store()
    mode = set_aside_mode(cached(s))
    if not mode["enabled"]:
        return {"accepted": 0, "skipped": mode["reason"]}
    if os.getenv("CG_READ_ONLY") == "1":
        return {"accepted": 0, "skipped": "read-only"}
    plan = plan_mentions(S)
    if not plan:
        return {"accepted": 0}
    gid = f"mentions:{s.head_event_id()}"
    why = ("a mention, not part of the graph (its type or relation is not in the memory's spine) "
           "— kept as a searchable, citable mention; its quote passed every check")
    to_accept = []
    for pid in plan:
        res = {"proposal_id": pid, "deduped": False, "auto_accepted": False,
               "auto_accept_reason": why, "trust": "tentative"}
        block = {"mode": None, "rule": MENTION_RULE, "reason": why, "override": None}
        to_accept.append((res, {"confidence": None}, why, None,
                          {"trust": "tentative", "activity": gid, "policy": block}))
    with _activity.scope(gid):
        S._accept_batch(to_accept, {"auto_accepted": 0})
    n = sum(1 for r, *_ in to_accept if r.get("auto_accepted"))
    return {"accepted": n, "group_id": gid if n else None}


# ── already known ───────────────────────────────────────────────────────────────────────────

def plan_known(S, fold=None) -> List[Dict[str, Any]]:
    """[{proposal_id, verb, reason}] — pending extractor findings that restate the graph exactly."""
    from .features import extractor_of
    from .logfold import cached
    s = S._store()
    fold = fold or cached(s)
    rows = []
    try:
        rows = s.proposals(status="pending", limit=10 ** 7)
    except Exception:  # noqa: BLE001
        return []
    keep = []
    for r in rows:
        pid = r["proposal_id"]
        p = fold.proposals.get(pid)
        if p is None or pid in fold.undone or extractor_of(p) not in KNOWN_EXTRACTORS:
            continue
        if (r.get("change") or {}).get("kind") not in ("entity", "relationship"):
            continue
        if not any(isinstance(e, dict) and e.get("doc_id") and e.get("chunk_id")
                   for e in r.get("evidence") or []):
            continue
        keep.append(r)
    if not keep:
        return []
    annotated = S._annotate_reconcile([dict(r) for r in keep])
    out = []
    for r in annotated:
        rec = r.get("reconcile") or {}
        if rec.get("verb") in KNOWN_VERBS and not rec.get("conflicts") and not rec.get("ends"):
            out.append({"proposal_id": r["proposal_id"], "verb": rec["verb"],
                        "reason": rec.get("reason") or "already known"})
    return out


def known_pass(S) -> Dict[str, Any]:
    """Accept every already-known finding as corroboration — ONE policy append, one activity
    group (`known:<head>`), undoable from the feed."""
    from . import activity as _activity
    from .logfold import cached
    s = S._store()
    mode = known_mode(cached(s))
    if not mode["enabled"]:
        return {"accepted": 0, "skipped": mode["reason"]}
    if os.getenv("CG_READ_ONLY") == "1":
        return {"accepted": 0, "skipped": "read-only"}
    plan = plan_known(S)
    if not plan:
        return {"accepted": 0}
    gid = f"known:{s.head_event_id()}"
    to_accept = []
    for it in plan:
        why = ("restates what the memory already holds (" + it["reason"] + ") — recorded as "
               "corroboration, nothing changes value")
        res = {"proposal_id": it["proposal_id"], "deduped": False, "auto_accepted": False,
               "auto_accept_reason": why, "trust": "tentative"}
        block = {"mode": None, "rule": KNOWN_RULE, "reason": why, "override": None,
                 "verb": it["verb"]}
        to_accept.append((res, {"confidence": None}, why, None,
                          {"trust": "tentative", "activity": gid, "policy": block}))
    with _activity.scope(gid):
        S._accept_batch(to_accept, {"auto_accepted": 0})
    n = sum(1 for r, *_ in to_accept if r.get("auto_accepted"))
    return {"accepted": n, "group_id": gid if n else None,
            "by_verb": {v: sum(1 for it in plan if it["verb"] == v) for v in KNOWN_VERBS}}


def _endpoints_pass(S) -> Dict[str, Any]:
    from .endpoints import endpoint_pass
    return endpoint_pass(S)


def review_volume_pass(S) -> Dict[str, Any]:
    """The passes in order: cg34's endpoint policy (an edge waiting on a corroborated endpoint
    lands, the rest are set aside), then known (a restatement accepted as corroboration is not a
    set-aside candidate), then set aside. Never raises: the report carries the error instead."""
    rep: Dict[str, Any] = {}
    from . import quiet as _quiet
    for name, fn in (("endpoints", _endpoints_pass), ("known", known_pass),
                     ("mentions", mention_pass), ("quiet", _quiet.tentative_pass),
                     ("set_aside", set_aside_pass)):
        try:
            rep[name] = fn(S)
        except Exception as exc:  # noqa: BLE001 - never takes the worker down
            rep[name] = {"error": f"{type(exc).__name__}: {exc}"}
    return rep
