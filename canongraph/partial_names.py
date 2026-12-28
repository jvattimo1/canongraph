"""Duplicates by partial name: an acronym and its expansion, a short and a long form (CG 2.8).

WHY. Measured on a real 42-document folder (docs/cg2/GRAPH_REVIEW_R4.md, R5): one company stood in
the graph twice as a short and a long form ("Kestrel" / "Kestrel Maritime Data"), and as an
acronym next to its expansion ("KMD" / "Kestrel Maritime Data") even where the documents spell it
out: "Kestrel Maritime Data (KMD)". Identity folding (identity.py) is a string identity — case,
spacing, punctuation, a legal form — and refuses partial names by design, because "Acme" and
"Acme Holdings" are often two companies. The documents themselves say when they are one.

WHAT. A memory-wide pass after each batch (`plan`, then server `_names_pass`), over live nodes of
one type, pairing:

  * ACRONYM ⇄ EXPANSION — the short name is an acronym whose letters are exactly the initials of
    the long name's capitalised words (connectors and a legal form skipped);
  * SHORT ⇄ LONG — the short name's words are the first words of the long name.

and deciding, for each pair:

  1. GROUNDED -> MERGE. A document DEFINES one as the other: "Kestrel Maritime Data (KMD)",
     "Kestrel Maritime Data Ltd (“Kestrel”)", "KMD (Kestrel Maritime Data)". The short node is
     merged into the long one (the existing `merge` event), cited by the defining span. All merges
     of one pass are OWNED by one `names_folded` event (actor `policy:identity`) and form one
     activity entry — "Folded 3 names the documents define as one" · Undo — whose undo PURGES
     exactly those merges (the sanctioned exception to append-only that activity undo and the
     subject confirmation use) and rebuilds; a pair undone once is never folded automatically
     again.
  2. LIKELY -> A MERGE PROPOSAL. Not defined, but both names appear in one document and the pair
     fits (an acronym of 3+ letters spelling the long name's initials, or a short form of a longer
     name): a `merge` proposal for the review queue, citing a span of each name. Merges never
     auto-accept (proposals.NEVER_AUTO_ACCEPT_KINDS); a person decides.
  3. NEVER on similarity alone, and never a DESCRIPTOR variant: when the long name's extra words
     are Holdings / Group / Global / International / Capital / a region or country, the pair is
     left to the memory-subject confirmation (subject_links.py) — a parent is not its subsidiary.
     A pair that names the confirmed subject is also left to that confirmation.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from . import identity

ACTOR = "policy:identity"
FOLDED = "names_folded"
TYPES = frozenset({"organization", "product", "project", "technology", "service"})
# A long name whose extra words are only these is a different entity of the same brand.
DESCRIPTORS = frozenset("""
holding holdings group groups global international intl worldwide capital partners ventures
investments investment trust fund funds usa us uk eu europe european emea apac asia americas
america north south east west central nordic nordics latam mena africa uae china india japan
germany france australia canada singapore middle pacific foundation institute labs subsidiary
the of and
""".split())
_CONNECT = frozenset({"of", "and", "&", "for", "the", "de", "du", "des", "la", "le", "on", "in",
                      "to", "a", "an", "und", "y", "et"})
MIN_SHORT_LETTERS = 4


def enabled() -> bool:
    return (os.getenv("CG_PARTIAL_NAMES") or "on").strip().lower() not in ("0", "off", "false",
                                                                          "no")


# ── pairing (pure) ──────────────────────────────────────────────────────────────────────────

def _core_words(etype: str, name: str) -> List[str]:
    if etype in identity.ORG_TYPES:
        return identity.split_legal(name)[0]
    return identity._tokens(name)


def initials(etype: str, name: str) -> Optional[str]:
    """The initials of a name's capitalised words ("Kestrel Maritime Data" -> "KMD"); None when a
    word that is not a connector is lowercase (a phrase, not a name) or there are fewer than 2."""
    out = []
    for w in _core_words(etype, name):
        if w.casefold() in _CONNECT:
            continue
        if not w[:1].isupper():
            return None
        out.append(w[0])
    return "".join(out) if len(out) >= 2 else None


def acronym_of(short: str, long_: str, etype: str) -> bool:
    from .admission import acronym_letters
    letters = acronym_letters(short)
    return bool(letters) and initials(etype, long_) == letters


def short_form_of(short: str, long_: str, etype: str) -> Optional[List[str]]:
    """The long name's EXTRA words when `short`'s words are its first words, else None."""
    s = [w.casefold() for w in _core_words(etype, short)]
    lo = [w.casefold() for w in _core_words(etype, long_)]
    if not s or len(lo) <= len(s) or lo[:len(s)] != s:
        return None
    if sum(len(w) for w in s if w.isalpha()) < MIN_SHORT_LETTERS:
        return None
    return lo[len(s):]


def descriptor_variant(extra: Sequence[str]) -> bool:
    if all(w in DESCRIPTORS for w in extra):
        return True
    from .gazetteer import is_place
    return is_place(" ".join(extra))


def pair_kind(a: str, b: str, etype: str) -> Optional[Tuple[str, str, str]]:
    """(kind, short, long) for two names of one type, or None. kind: acronym | short_form |
    descriptor (left to the subject confirmation)."""
    for short, long_ in ((a, b), (b, a)):
        if acronym_of(short, long_, etype):
            return "acronym", short, long_
        extra = short_form_of(short, long_, etype)
        if extra is not None:
            return ("descriptor" if descriptor_variant(extra) else "short_form"), short, long_
    return None


def self_defined(short: str, long_: str, etype: str) -> Optional[str]:
    """The acronym when `long_` is exactly `short` followed by its own acronym in parentheses."""
    m = re.fullmatch(re.escape(short) + r"\s*\(\s*([A-Z][A-Za-z0-9&]{1,9})\s*\)", long_.strip())
    if not m:
        return None
    from .admission import acronym_letters
    letters, ini = acronym_letters(m.group(1)), initials(etype, short)
    # written side by side, the acronym need only spell the name's initials IN ORDER from the
    # first ("Maritime and Port Authority of Ardena (MPA)" — a trailing place is often dropped)
    if letters and ini and letters[0] == ini[0] and _subsequence(letters, ini):
        return m.group(1)
    return None


def _subsequence(a: str, b: str) -> bool:
    it = iter(b)
    return all(ch in it for ch in a)


_Q = "\"“”‘’'"


def definition(text: str, short: str, long_: str) -> Optional[Tuple[int, int]]:
    """The span of a document sentence that DEFINES `short` as `long_` (or the reverse):
    `Long [legal form] ([the|hereinafter] ["]Short["])` or `Short (Long)`."""
    # cg29: both names occur literally in any match, so a text lacking either cannot define them
    # (an exact prefilter — the regex below ran once per candidate pair per document)
    if short not in text or long_ not in text:
        return None
    legal = r"(?:\s*,?\s+(?:Ltd\.?|Limited|Inc\.?|LLC|plc|PLC|GmbH|AG|SA|S\.A\.|BV|B\.V\.|AS|ASA|AB|"\
            r"Corp\.?|Corporation|Co\.?|Pte\.?\s+Ltd\.?|Pty\.?\s+Ltd\.?))?"
    head = r"\s*\(\s*(?:the\s+|hereinafter\s+(?:the\s+)?|together\s*,?\s*the\s+)?[" + _Q + r"]?"
    tail = r"[" + _Q + r"]?\s*(?:\)|,|;|\s+or\b)"
    for a, b in ((long_, short), (short, long_)):
        rx = re.compile(r"(?<!\w)" + re.escape(a) + legal + head + re.escape(b) + tail)
        m = rx.search(text)
        if m:
            return m.start(), m.end()
    return None


def first_span(text: str, name: str) -> Optional[Tuple[int, int]]:
    if name not in text:                 # cg29: exact prefilter (the name is matched literally)
        return None
    m = re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text)
    return (m.start(), m.end()) if m else None


# ── the plan over a memory ─────────────────────────────────────────────────────────────────

def undone_pairs(store) -> Set[Tuple[str, str, str]]:
    """(type, short, long) pairs a person took back (an undone `names_folded` group)."""
    out: Set[Tuple[str, str, str]] = set()
    try:
        rows = store.query("SELECT kind, payload FROM event_log WHERE kind IN (?, ?)",
                           (FOLDED, "activity_undone"))
    except Exception:  # noqa: BLE001
        return out
    groups: Dict[str, List[Dict[str, Any]]] = {}
    undone: Set[str] = set()
    for r in rows:
        p = r["payload"]
        p = json.loads(p) if isinstance(p, str) else (p or {})
        if r["kind"] == FOLDED:
            groups[p.get("activity") or ""] = p.get("pairs") or []
        else:
            undone.add(p.get("group_id") or "")
            for pr in p.get("pairs") or []:          # cg80: one merge of a pass undone
                out.add((pr["entity_type"], pr["short"].casefold(), pr["long"].casefold()))
    for gid in undone:
        for pr in groups.get(gid, []):
            out.add((pr["entity_type"], pr["short"].casefold(), pr["long"].casefold()))
    return out


def plan(store, docs: Sequence[Dict[str, Any]], subject_id: Optional[str] = None,
         types: Iterable[str] = TYPES) -> Dict[str, List[Dict[str, Any]]]:
    """`{merge: [...], propose: [...], skipped: {reason: n}}` over the live nodes. Each item:
    `{entity_type, short, long, kind, doc_id, span (a, b) | spans [(doc, a, b), (doc, a, b)]}`.
    `docs` = [{doc_id, text}]. Mutates nothing."""
    out: Dict[str, Any] = {"merge": [], "propose": [], "skipped": {}}
    if not enabled():
        return out
    want = set(types)
    nodes: Dict[str, List[Tuple[str, str]]] = {}
    for r in store.query("SELECT entity_id, entity_type, natural_key, properties, demoted "
                         "FROM entity"):
        if r["entity_type"] not in want or r["demoted"]:
            continue
        p = r["properties"]
        p = json.loads(p) if isinstance(p, str) else (p or {})
        nodes.setdefault(r["entity_type"], []).append(
            (r["entity_id"], str(p.get("name") or r["natural_key"])))
    gone = undone_pairs(store)
    texts = [(d["doc_id"], d.get("text") or "") for d in docs]

    def skip(why):
        out["skipped"][why] = out["skipped"].get(why, 0) + 1

    for et, rows in nodes.items():
        # index by first core word and by initials, so pairing is not all-pairs over big memories
        by_first: Dict[str, List[Tuple[str, str]]] = {}
        by_init: Dict[str, List[Tuple[str, str]]] = {}
        for eid, name in rows:
            cw = _core_words(et, name)
            if cw:
                by_first.setdefault(cw[0].casefold(), []).append((eid, name))
            ini = initials(et, name)
            if ini:
                by_init.setdefault(ini, []).append((eid, name))
        seen: Set[Tuple[str, str]] = set()
        cands = []
        for eid, name in rows:
            from .admission import acronym_letters
            letters = acronym_letters(name)
            others = list(by_init.get(letters, [])) if letters else []
            cw = _core_words(et, name)
            if cw:
                others += by_first.get(cw[0].casefold(), [])
            for oid, oname in others:
                if oid == eid or (min(eid, oid), max(eid, oid)) in seen:
                    continue
                seen.add((min(eid, oid), max(eid, oid)))
                pk = pair_kind(name, oname, et)
                if pk is None:
                    continue
                kind, short, long_ = pk
                ids = {eid: name, oid: oname}
                cands.append((kind, short, long_, [i for i, n in ids.items() if n == short][0],
                              [i for i, n in ids.items() if n == long_][0]))
        for kind, short, long_, sid, lid in cands:
            if kind == "descriptor":
                skip("a descriptor variant (Holdings, Group, Global, a region): the subject "
                     "confirmation's call")
                continue
            if subject_id and subject_id in (sid, lid):
                skip("names the confirmed subject: the subject confirmation's call")
                continue
            if (et, short.casefold(), long_.casefold()) in gone:
                skip("a person undid this fold")
                continue
            item = {"entity_type": et, "short": short, "long": long_, "kind": kind}
            sd = self_defined(short, long_, et)
            if sd is not None:
                # "Port Authority of Ardena (PAA)" next to "Port Authority of Ardena": the long
                # name IS the short one with its acronym — it defines itself; the clean name wins
                out["merge"].append({**item, "kind": "self_defined", "winner": short,
                                     "loser": long_, "doc_id": None, "span": None})
                continue
            hit = None
            for did, text in texts:
                sp = definition(text, short, long_)
                if sp:
                    hit = (did, sp)
                    break
            if hit:
                out["merge"].append({**item, "doc_id": hit[0], "span": hit[1]})
                continue
            if kind == "short_form" and et in identity.ORG_TYPES and identity.split_legal(long_)[1]:
                # "Harbor" / "Harbor Shipping Company LLC": a REGISTERED company of the brand is
                # usually a subsidiary (measured on a real folder: 13 of 15 such pairs were two
                # entities) — only a definition in the text folds it
                skip("a registered company of the same brand (usually a subsidiary)")
                continue
            if kind == "short_form" and et not in identity.ORG_TYPES:
                # "Beacon" / "Beacon IQ" / "Beacon – Single User": for a product or project a
                # longer name is usually another edition or module, not the same thing
                skip("a longer name of a product or project (often another edition)")
                continue
            if kind == "acronym" and len(short.rstrip("s")) < 3:
                skip("a two-letter acronym, never defined")
                continue
            both = None
            for did, text in texts:
                a, b = first_span(text, short), first_span(text, long_)
                if a and b:
                    both = [(did, a[0], a[1]), (did, b[0], b[1])]
                    break
            if both:
                out["propose"].append({**item, "spans": both})
            else:
                skip("never named in one document")
    return out


# ── events ──────────────────────────────────────────────────────────────────────────────────

def _validate_folded(store, entity_type, entity_key, payload) -> None:
    if not isinstance(payload, dict):
        raise ValueError(f"{FOLDED} payload must be an object")
    for f in ("actor", "activity"):
        if not isinstance(payload.get(f), str) or not payload[f].strip():
            raise ValueError(f"{FOLDED} event requires payload.{f}")
    pairs = payload.get("pairs")
    if not isinstance(pairs, list) or not pairs:
        raise ValueError(f"{FOLDED} payload.pairs must be a non-empty list")
    for p in pairs:
        if not isinstance(p, dict) or not all(isinstance(p.get(k), str) and p[k]
                                              for k in ("entity_type", "short", "long")):
            raise ValueError(f"{FOLDED} pairs need entity_type, short and long")
    ids = payload.get("fold_event_ids") or []
    if not isinstance(ids, list) or not all(isinstance(i, int) and not isinstance(i, bool)
                                            for i in ids):
        raise ValueError(f"{FOLDED} payload.fold_event_ids must be a list of event ids")


def register_kinds() -> None:
    from .backends.kinds import KindHandler, register
    register(KindHandler(FOLDED, _validate_folded, is_marker=False, forces_full_replay=False,
                         materializes=False))


def now() -> str:
    return datetime.now(timezone.utc).isoformat()
