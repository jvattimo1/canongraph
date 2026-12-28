"""Text-level contradictions: two passages about the same entity that never became comparable
facts ("the migration finished in March" vs "the migration is still underway").

CANDIDATES (deterministic, cheap): sentences in DIFFERENT documents that link the same graph
entity (linker), whose embeddings are similar (cosine >= SIMILARITY — same topic) — and that no
structured claim pair already compares. At most MAX_PAIRS per pass, most similar first.

JUDGEMENT (the local model only): one forward pass per pair (`llm.score`, JEV-style) —
"A: they contradict each other · B: consistent · C: unrelated". Recorded as a
`text_conflict_scored` event: the answer IS the event, replay never re-asks. Runs in the model's
lane (never the fast lane). p(A) >= CONTRADICT_BAR becomes a `conflict` finding (detector
`text`); p(A) below it is recorded and not surfaced. Without the model: nothing (the structured
detectors still run).
"""
from __future__ import annotations

import hashlib
import math
import re
from datetime import datetime, timezone
from typing import Any, Dict, List

SIMILARITY = 0.55
MAX_PAIRS = 40
CONTRADICT_BAR = 0.6
LABELS = {"A": "contradicts", "B": "consistent", "C": "unrelated"}


def _cos(a, b) -> float:
    num = sum(x * y for x, y in zip(a, b))
    da = math.sqrt(sum(x * x for x in a))
    db = math.sqrt(sum(y * y for y in b))
    return num / (da * db) if da and db else 0.0


def _pid(eid, a, b) -> str:
    x, y = sorted([f"{a['doc_id']}:{a['start']}", f"{b['doc_id']}:{b['start']}"])
    return "tp:" + hashlib.sha256(f"{eid}|{x}|{y}".encode()).hexdigest()[:16]


def _short_names(corpus) -> Dict[str, str]:
    """{first word: entity id} for first words (>= 5 letters, capitalised) that begin exactly ONE
    multi-word entity name and are not ordinary capitalised words."""
    seen: Dict[str, List[str]] = {}
    for eid, name in corpus.names.items():
        parts = str(name or "").split()
        if len(parts) >= 2 and re.fullmatch(r"[A-Z][a-z]{4,}", parts[0]) and \
                parts[0].lower() not in _COMMON:
            seen.setdefault(parts[0], []).append(eid)
    return {w: ids[0] for w, ids in seen.items() if len(ids) == 1}


_COMMON = {"project", "global", "first", "north", "south", "united", "general", "national",
           "american", "british", "capital", "group", "health", "digital", "smart", "great"}


# An entity named in thousands of sentences (the project's subject) made millions of pairs: on a
# 500-document memory 247 million in all, 8.5 GB, before a single one was scored. Only MAX_PAIRS
# are ever kept, so each entity gives at most PER_ENTITY sentences, taken in turn from each of
# its documents so every document stays represented.
PER_ENTITY = 40


def _spread(ss: List[Dict[str, Any]], cap: int) -> List[Dict[str, Any]]:
    if len(ss) <= cap:
        return ss
    by_doc: Dict[str, List[Dict[str, Any]]] = {}
    for x in ss:
        by_doc.setdefault(x["doc_id"], []).append(x)
    out: List[Dict[str, Any]] = []
    depth = 0
    while len(out) < cap:
        took = False
        for rows in by_doc.values():
            if depth < len(rows):
                out.append(rows[depth])
                took = True
                if len(out) >= cap:
                    break
        if not took:
            break
        depth += 1
    return out


def candidates(S, corpus=None, limit: int = MAX_PAIRS) -> List[Dict[str, Any]]:
    from .claims import Corpus, all_claims, sentences
    corpus = corpus or Corpus(S)
    # a sentence whose claim already has a COMPARABLE partner (same entity + aspect, another
    # document) is judged by the structured detectors; one whose claim has none (a status
    # sentence facing prose that states no status) is still a text candidate
    cl = all_claims(S, corpus)
    keys: Dict[tuple, set] = {}
    for c in cl:
        keys.setdefault((c["entity_id"], c["aspect"]), set()).add(c["doc_id"])
    claimed = {(c["doc_id"], c.get("char_start")) for c in cl
               if len(keys[(c["entity_id"], c["aspect"])]) > 1}
    by_entity: Dict[str, List[Dict]] = {}
    short = _short_names(corpus)
    from .claims import TABULAR_EXT
    for doc_id, d in corpus.docs.items():
        if str(d.get("source") or "").lower().endswith(TABULAR_EXT):
            continue                           # a table's flattened rows are not prose
        for a, b, sent in sentences(d["text"]):
            if len(sent) < 25 or (doc_id, a) in claimed or sent.lstrip().startswith(("#", "|")) \
                    or len(sent.split()) < 6:
                continue                       # headings, table rows and fragments state nothing
            # names, aliases and coreference in the sentence (document offsets)
            ids = {m[2] for m in corpus.mentions_in(doc_id, a, b) if a <= m[0] and m[1] <= b}
            # prose shortens names ("Brightwave's FDA submission" for Brightwave Health): a
            # distinctive FIRST word of exactly one entity's name counts as naming it
            for w in re.findall(r"\b[A-Z][a-z]{4,}\b", sent):
                if w in short:
                    ids.add(short[w])
            if not ids and corpus.subject(doc_id):
                # a sentence that names nothing is about its document's subject ("The Reno
                # plant has not started production" in a memo about Voltra Cells)
                ids = {corpus.subject(doc_id)}
            for eid in ids:
                by_entity.setdefault(eid, []).append(
                    {"doc_id": doc_id, "start": a, "end": b, "text": sent})
    cands = []
    for eid, ss in by_entity.items():
        docs = {x["doc_id"] for x in ss}
        if len(docs) < 2:
            continue
        ss = _spread(ss, PER_ENTITY)
        for i, a in enumerate(ss):
            for b in ss[i + 1:]:
                if a["doc_id"] != b["doc_id"]:
                    cands.append((eid, a, b))
    if not cands:
        return []
    texts = sorted({x["text"] for _e, a, b in cands for x in (a, b)})
    try:
        vecs = dict(zip(texts, S._embedder().embed(texts)))
    except Exception:  # noqa: BLE001
        return []
    scored = []
    for eid, a, b in cands:
        sim = _cos(vecs[a["text"]], vecs[b["text"]])
        if sim >= SIMILARITY:
            scored.append({"pair_id": _pid(eid, a, b), "entity_id": eid, "a": a, "b": b,
                           "similarity": round(sim, 4)})
    scored.sort(key=lambda x: (-x["similarity"], x["pair_id"]))
    seen, out = set(), []
    for c in scored:
        if c["pair_id"] in seen:
            continue
        seen.add(c["pair_id"])
        out.append(c)
    return out[:limit]


def prompt(entity: str, a: str, b: str) -> str:
    return (f"Two passages from different documents both mention {entity}.\n\n"
            f"Passage 1: \"{' '.join(a.split())[:500]}\"\n\nPassage 2: \"{' '.join(b.split())[:500]}\"\n\n"
            f"About {entity}, do the two passages contradict each other? Answer with one letter: "
            "A = they state incompatible facts; B = they are consistent (or one updates the "
            "other over time); C = they are about different things.")


def score_pairs(S, limit: int = MAX_PAIRS) -> Dict[str, Any]:
    """Model lane: judge the unjudged candidate pairs and record each judgement."""
    from .. import llm
    if not llm.configured():
        return {"ran": False, "reason": "local model off"}
    from .claims import Corpus
    corpus = Corpus(S)
    done = {e["payload"]["pair_id"] for e in _scored_events(S._store())}
    events = []
    for c in candidates(S, corpus, limit):
        if c["pair_id"] in done:
            continue
        name = corpus.names.get(c["entity_id"], c["entity_id"])
        r = llm.score(prompt(name, c["a"]["text"], c["b"]["text"]), list(LABELS))
        if r is None:
            break
        events.append({"kind": "text_conflict_scored", "actor": "conductor", "payload": {
            "pair_id": c["pair_id"], "entity_id": c["entity_id"], "similarity": c["similarity"],
            "a": {k: c["a"][k] for k in ("doc_id", "start", "end")},
            "b": {k: c["b"][k] for k in ("doc_id", "start", "end")},
            "probs": {LABELS[k]: v for k, v in r["probs"].items()},
            "model": {"model_id": r["model_id"], "model_sha256": r["model_sha256"],
                      "prompt_sha256": r["prompt_sha256"]},
            "at": datetime.now(timezone.utc).isoformat()}})
    if events:
        from ..autonomy.engine import append_log_only
        append_log_only(S, events)
    return {"ran": True, "scored": len(events)}


def _scored_events(store) -> List[Dict[str, Any]]:
    """The `text_conflict_scored` events, oldest first (read by kind; cg218)."""
    if hasattr(store, "read_events_of"):
        return store.read_events_of(("text_conflict_scored",))
    return [e for e in store.read_events() if e["kind"] == "text_conflict_scored"]


def recorded(S, corpus, reliability) -> List[Dict[str, Any]]:
    """The model's recorded judgements that call a pair contradictory, as conflict findings."""
    from .detect import materiality, side
    out = []
    for e in _scored_events(S._store()):
        p = e["payload"]
        if float((p.get("probs") or {}).get("contradicts") or 0) < CONTRADICT_BAR:
            continue
        sides = []
        for k in ("a", "b"):
            s = p[k]
            doc = corpus.docs.get(s["doc_id"])
            if doc is None:
                break
            quote = doc["text"][s["start"]:s["end"]].strip()
            sides.append({"id": f"{p['pair_id']}:{k}", "entity_id": p["entity_id"],
                          "aspect": "text", "vtype": "text", "value_text": quote[:160],
                          "quote": quote, "doc_id": s["doc_id"], "char_start": s["start"],
                          "char_end": s["end"], "chunk_id": corpus.chunk_of(s["doc_id"],
                                                                            s["start"], s["end"]),
                          "source_kind": "text", "doc_date": doc["date"], "trust": None,
                          "scope": {}})
        if len(sides) != 2:
            continue
        v = {"verdict": "conflict", "reason": (
            f"the local model reads these passages as contradicting each other "
            f"(p = {p['probs']['contradicts']:.2f}, {p['model']['model_id']}) — a model's "
            "reading, not a compared value")}
        mat = materiality(sides[0], sides[1], v, corpus, reliability)
        out.append({"id": "cf:" + p["pair_id"][3:], "detector": "text",
                    "entity_id": p["entity_id"],
                    "entity": corpus.names.get(p["entity_id"], p["entity_id"]),
                    "aspect": "text", "verdict": "conflict", "reason": v["reason"],
                    "model_probability": p["probs"]["contradicts"],
                    "materiality": mat["score"], "materiality_parts": mat["parts"],
                    "sides": [side(sides[0], corpus, reliability),
                              side(sides[1], corpus, reliability)]})
        from .detect import k1
        k1(out[-1], sides[0], sides[1], v, corpus)
    return out
