"""cg228 item 1 - one system written long and short is ONE row.

A list of systems in one document and the same systems under shorter names in another (a product
family without its edition, an abbreviation, the name without the maker) are one system. Two names
merge only when ALL of:

  * the shorter name's significant words (its words without the maker, the edition, the version and
    generic words such as system, platform, suite, module, cloud) are all words of the longer name
    and there is at least one; or the shorter name is one token that is the longer name's initials;
    or the shorter name is the maker's or brand's name alone and the longer name begins with it;
  * the shorter name matches exactly ONE longer name among the project's system names;
  * no document has both names as rows (two rows of one list or table are two systems, always);
  * their categories, where both have one (other counts as none), do not contradict.

The merged row keeps the longer name; the shorter names go under `also_written`; the sources of
every row are kept in `sources`. Pure functions on the merged rows of `t_systems`; no model.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List, Set, Tuple

GENERIC = frozenset("""system systems platform platforms suite module modules cloud software solution solutions tool
tools application applications app apps edition editions version release server services service the for and of
by with on in a an der die das und le la les et du des de von edition-""".split())
# words that only name a tier of one product (kept apart from generic words: they never make a name distinct)
EDITION = frozenset("""enterprise standard professional pro premium plus lite basic essentials express community
ultimate advanced starter business core""".split())
_VERSION = re.compile(r"^(v?\d+(\.\d+)*[a-z]?|r\d+|20\d\d|19\d\d)$")


def _fold(s: Any) -> str:
    t = unicodedata.normalize("NFKD", str(s or ""))
    return "".join(c for c in t if not unicodedata.combining(c)).casefold()


def words(name: Any) -> List[str]:
    return [w for w in re.findall(r"[^\W_]+(?:[.'][^\W_]+)*", _fold(name)) if w]


def _maker_tokens(rows: List[Dict[str, Any]]) -> Set[str]:
    """The words that are a maker's name: every vendor cell of the project, and a first word that
    begins two or more different system names."""
    out: Set[str] = set()
    first: Dict[str, Set[str]] = {}
    for r in rows:
        f = r.get("fields") or {}
        out |= {w for w in words(f.get("vendor")) if len(w) > 2 and w not in GENERIC}
        ws = words(f.get("name"))
        if ws:
            first.setdefault(ws[0], set()).add(" ".join(ws))
    out |= {w for w, names in first.items() if len(names) >= 2 and len(w) > 2}
    return out


def significant(name: Any, makers: Set[str]) -> List[str]:
    return [w for w in words(name) if w not in GENERIC and w not in EDITION and w not in makers
            and not _VERSION.match(w)]


def _initials(name: Any) -> str:
    return "".join(w[0] for w in words(name) if not _VERSION.match(w))


def _cat(rows: List[Dict[str, Any]]) -> Set[str]:
    return {c for c in ((r.get("fields") or {}).get("category") for r in rows) if c and c != "other"}


def _vendors(rows: List[Dict[str, Any]]) -> Set[str]:
    return {w for r in rows for w in words((r.get("fields") or {}).get("vendor")) if len(w) > 2 and w not in GENERIC}


def _is_short_of(short: str, long: str, makers: Set[str]) -> bool:
    sw, lw = words(short), words(long)
    if not sw or not lw or _fold(short) == _fold(long):
        return False
    if len(sw) == 1 and len(sw[0]) >= 2 and len(lw) >= 2 and sw[0] == _initials(long) and \
            str(short).strip().replace(".", "").isalpha():
        return True
    sig = significant(short, makers)
    if not sig:
        # the product called by its maker's or brand's name alone ("Larch" for "Larch Finance Ledger"):
        # the same system when the longer name BEGINS with exactly those words. A maker with two
        # products is ambiguous, and that is the caller's rule (the short name must fit ONE longer name).
        core = [w for w in sw if w not in GENERIC and w not in EDITION and not _VERSION.match(w)]
        return bool(core) and all(w in makers for w in core) and len(lw) > len(core) and lw[:len(core)] == core
    if not set(sig) <= set(words(long)) or len(lw) <= len(sw):
        return False
    if any(w in makers for w in sw):
        if not {w for w in sw if w in makers} <= set(lw):
            return False                               # cg232: another maker's product of the same kind ("Oak Payroll")
        # a short name that carries the maker is a whole product name: the longer one may differ
        # only by edition, version and generic words, never by another product word
        return set(significant(long, makers)) == set(sig)
    return True


def merge_short_names(rows: List[Dict[str, Any]], all_rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """`rows`: the deduplicated `t_systems` rows (first row per name), `all_rows`: every row with its
    `doc_id` (a name may be in several documents). Returns the rows with short names folded into
    their one longer name."""
    by_name: Dict[str, List[Dict[str, Any]]] = {}
    for r in all_rows:
        n = _fold(" ".join(str((r.get("fields") or {}).get("name") or "").split()))
        if n:
            by_name.setdefault(n, []).append(r)
    names = list(by_name)
    if len(names) < 2:
        return rows
    makers = _maker_tokens(all_rows)
    docs = {n: {r.get("doc_id") for r in rs} for n, rs in by_name.items()}
    into: Dict[str, str] = {}
    # cg239: one name written as one word with inner capitals, as two words or with a hyphen ("PineLedger",
    # "Pine Ledger", "Pine-Ledger") is one system: the same letters in the same order, nothing else differs
    # (a real word more or less is never this rule). The first written stands; contradicting categories or
    # makers keep them apart.
    first_of: Dict[str, str] = {}
    for s in names:
        c = "".join(words(s))
        if not c:
            continue
        host = first_of.setdefault(c, s)
        if host == s:
            continue
        cs, cl = _cat(by_name[s]), _cat(by_name[host])
        vs, vl = _vendors(by_name[s]), _vendors(by_name[host])
        if (cs and cl and not (cs & cl)) or (vs and vl and not (vs & vl)):
            continue
        into[s] = host
    for s in names:
        if s in into:
            continue
        longs = [l for l in names if l != s and _is_short_of(by_name[s][0]["fields"]["name"],
                                                             by_name[l][0]["fields"]["name"], makers)]
        if len(longs) != 1:
            continue
        l = longs[0]
        if docs[s] & docs[l]:
            continue                                   # both in one document: two systems
        cs, cl = _cat(by_name[s]), _cat(by_name[l])
        if cs and cl and not (cs & cl):
            continue
        vs, vl = _vendors(by_name[s]), _vendors(by_name[l])
        if vs and vl and not (vs & vl):
            continue                                   # cg232: two makers named: two systems
        into[s] = l
    if not into:
        return rows

    def root(n: str) -> str:
        seen = set()
        while n in into and n not in seen:
            seen.add(n)
            n = into[n]
        return n

    out: List[Dict[str, Any]] = []
    index: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        n = _fold(" ".join(str(r["fields"].get("name") or "").split()))
        if root(n) == n:
            index[n] = {**r}
            out.append(index[n])
    for r in rows:
        n = _fold(" ".join(str(r["fields"].get("name") or "").split()))
        top = root(n)
        if top != n and top in index:
            host = index[top]
            w = host.setdefault("also_written", [])
            nm = " ".join(str(r["fields"].get("name")).split())
            if nm not in w:
                w.append(nm)
            srcs = host.setdefault("sources", [_src(host)])
            if _src(r) not in srcs:
                srcs.append(_src(r))
            f = host["fields"]
            for k in ("vendor", "hosting"):
                if not f.get(k) and r["fields"].get(k):
                    host["fields"] = f = {**f, k: r["fields"][k]}
            if (not f.get("category") or f.get("category") == "other") and r["fields"].get("category"):
                host["fields"] = {**f, "category": r["fields"]["category"]}
        elif top not in index:
            out.append(r)
    return out


def _src(r: Dict[str, Any]) -> Dict[str, Any]:
    return {"document": r.get("document") or "", "doc_id": r.get("doc_id") or "", "where": r.get("where"),
            "quote": r.get("quote") or ""}
