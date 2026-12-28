"""cg170 — coordinates for a site, offline.

A bundled gazetteer (`data/places.tsv`: GeoNames cities5000, CC BY 4.0, plus Natural Earth places, public domain; see
legal/THIRD_PARTY_NOTICES.md) is matched on city name AND country. No network, no geocoding service.
A site gets coordinates only when the match is certain (cg191, a list of 70,000 places):
  * a PRIMARY name (the place's own name or its ASCII name) beats an alternate spelling: when the text
    is the primary name of exactly one place in the country, that place is it, unless a LARGER place
    there has the text as an alternate (cg207: then none, never a dot moved to the smaller town);
  * several places with that primary name in the country: the largest is it only when it has at least
    50,000 people and at least 10 times the next one's population; otherwise none;
  * an alternate spelling (an exonym, a translation) is used only when no place in the country has it as
    a primary name; it places a city when it names exactly one place there, or when the largest of
    several is at least 50,000 people and 10 times the next ("New York" is an alternate of New York City
    and of a village called York: the city is meant).
Names are folded for case and accents. A city not in the list, or a country that is not recognised: no
coordinates (never a guess).
"""
from __future__ import annotations

import os
import sys
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "places.tsv")


def _paths() -> List[str]:
    """Where the place list may be: beside this module, and, in the frozen app, under the bundle
    root (`sys._MEIPASS/canongraph/overview/data`, where the spec's `datas` line puts it; a protected
    build may keep this module's own `__file__` somewhere else)."""
    out = [_PATH]
    if getattr(sys, "frozen", False):
        for root in (getattr(sys, "_MEIPASS", None), os.path.dirname(os.path.abspath(sys.executable))):
            if root:
                out.append(os.path.join(root, "canongraph", "overview", "data", "places.tsv"))
    return out
_ALIASES = {"usa": "us", "u.s.": "us", "u.s.a.": "us", "united states of america": "us",
            "united states": "us", "america": "us", "uk": "gb", "u.k.": "gb", "britain": "gb",
            "great britain": "gb", "united kingdom": "gb", "england": "gb", "scotland": "gb",
            "wales": "gb", "czechia": "cz", "czech republic": "cz", "holland": "nl",
            "the netherlands": "nl", "south korea": "kr", "korea": "kr", "russia": "ru",
            "uae": "ae", "united arab emirates": "ae", "ivory coast": "ci", "turkiye": "tr",
            "türkiye": "tr", "deutschland": "de", "österreich": "at", "schweiz": "ch",
            "suisse": "ch", "espana": "es", "españa": "es", "italia": "it", "polska": "pl"}
_STATE: Dict[str, Any] = {}


def fold(t: Any) -> str:
    s = unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode()
    return " ".join(s.casefold().replace(".", " ").replace("-", " ").replace("'", "").split())


BIG_MIN = 50000      # the largest of several same-named places must have at least this many people ...
BIG_RATIO = 10       # ... and at least this many times the next one's


Ent = Tuple[float, float, str, int]       # lat, lon, name, population


def _put(d: Dict[Tuple[str, str], Any], k: Tuple[str, str], ent: Ent) -> bool:
    """Add a place to the same-named places at key `k` (a place, or a list of them: most names have one,
    and a list costs memory). One within half a degree of one already there is the same place (a suburb
    or a duplicate row): the more populated stays. True when the key is new."""
    cur = d.get(k)
    if cur is None:
        d[k] = ent
        return True
    lst = [cur] if isinstance(cur, tuple) else cur
    for i, c in enumerate(lst):
        if abs(c[0] - ent[0]) < 0.5 and abs(c[1] - ent[1]) < 0.5:
            if ent[3] > c[3]:
                lst[i] = ent
            break
    else:
        lst.append(ent)
    d[k] = lst[0] if len(lst) == 1 else lst
    return False


def _ents(v: Any) -> List[Ent]:
    return [] if v is None else [v] if isinstance(v, tuple) else list(v)


def _load() -> Tuple[Dict[str, Any], Dict[str, str]]:
    """(places, country). `places` holds the two indexes (primary / alternate spellings) keyed
    (folded name, iso); `country` maps a folded country name or code to its two-letter code."""
    if _STATE:
        return _STATE["places"], _STATE["country"]
    prim: Dict[Tuple[str, str], Any] = {}
    alt: Dict[Tuple[str, str], Any] = {}
    country: Dict[str, str] = {}
    cnames: Dict[str, str] = {}
    byname: Dict[str, Any] = {}        # folded name -> iso, or a tuple of iso codes
    path = next((p for p in _paths() if os.path.isfile(p)), _PATH)
    try:
        with open(path, encoding="utf-8") as fh:
            for ln in fh:
                if ln.startswith("#") or not ln.strip():
                    continue
                name, names, iso, cname, lat, lon, pop = ln.rstrip("\n").split("\t")
                iso = sys.intern(iso.lower())
                if not iso or iso == "-99":
                    iso = sys.intern(fold(cname))
                country.setdefault(fold(cname), iso)
                country.setdefault(iso, iso)
                cnames.setdefault(iso, cname)
                try:
                    ent = (float(lat), float(lon), name, int(float(pop or 0)))
                except ValueError:
                    continue
                # `names` is "primary|primary||alternate|alternate"; an old file has no `||` (all primary)
                head, sep, tail = names.partition("||")
                pset = {fold(n) for n in head.split("|")} | {fold(name)}
                aset = {fold(n) for n in tail.split("|")} - pset if sep else set()
                for d, group in ((prim, pset), (alt, aset)):
                    for f in group:
                        if not f:
                            continue
                        k = (f, iso)
                        if _put(d, k, ent) and (d is prim or k not in prim):
                            cur = byname.get(f)
                            byname[f] = iso if cur is None else (cur if iso == cur else
                                                                 (cur + (iso,) if isinstance(cur, tuple) else (cur, iso)))
    except OSError:
        pass
    for a, iso in _ALIASES.items():
        country.setdefault(fold(a), iso)
    _STATE.update(places=(prim, alt), country=country, cnames=cnames, byname=byname)
    return (prim, alt), country


def has_place(city: Any, iso: Any) -> bool:
    """True when the list has a place of that name (any spelling, certain or not) in that country."""
    (prim, alt), _c = _load()
    k = (fold(city), str(iso or "").lower())
    return k in prim or k in alt


def _certain(prim: List[Ent], alt: List[Ent]) -> Tuple[Optional[Ent], List[Ent]]:
    """(the one certain place or None, the places that stay candidates) for one name in one country."""
    if prim:
        top = sorted(prim, key=lambda e: -e[3])
        one = top[0] if len(top) == 1 or (top[0][3] >= BIG_MIN and top[0][3] >= BIG_RATIO * top[1][3]) else None
        # cg207: a primary name does not beat a LARGER place that has the text as an alternate ("Halle" is
        # a town of 21,000 and Halle (Saale), 238,000): which one is meant is not certain, so none (a dot
        # moved to the smaller town would look like a fact)
        if one and any(a[3] > one[3] and (abs(a[0] - one[0]) >= 0.5 or abs(a[1] - one[1]) >= 0.5) for a in alt):
            return None, top + [a for a in alt if a[3] > one[3]]
        return (one, [one]) if one else (None, top)
    if len(alt) == 1:
        return alt[0], alt
    top = sorted(alt, key=lambda e: -e[3])
    if len(top) > 1 and top[0][3] >= BIG_MIN and top[0][3] >= BIG_RATIO * top[1][3]:
        return top[0], [top[0]]
    return None, top


def country_code(country: Any) -> Optional[str]:
    return _load()[1].get(fold(country))


def locate(city: Any, country: Any) -> Optional[Dict[str, Any]]:
    """{lat, lon, place} when `city` certainly names one gazetteer place in `country` (see the module
    docstring for the rule); else None."""
    (prim, alt), _c = _load()
    iso = country_code(country)
    if not iso or not fold(city):
        return None
    k = (fold(city), iso)
    one, _cands = _certain(_ents(prim.get(k)), _ents(alt.get(k)))
    if not one:
        return None
    return {"lat": one[0], "lon": one[1], "place": one[2], "iso": iso}


def country_name(iso: Any) -> str:
    """The gazetteer's name of a country (from its two-letter code), or the code."""
    _load()
    return _STATE.get("cnames", {}).get(str(iso or "").lower()) or str(iso or "")


def places_named(city: Any, pop: bool = False) -> List[Tuple[Any, ...]]:
    """The gazetteer places of that name in ANY country, one entry for a country where the same rule as
    `locate` makes it certain, and every candidate for a country where it does not: [(iso, lat, lon,
    name)], in file order (cg186: a city named in a table with no country beside it; one entry in all
    means a place unique in the whole list). `pop`: each entry also carries the place's population
    (iso, lat, lon, name, population)."""
    (prim, alt), _c = _load()
    f = fold(city)
    isos = _STATE.get("byname", {}).get(f)
    out: List[Tuple[str, float, float, str]] = []
    for iso in ([isos] if isinstance(isos, str) else isos or ()):
        one, cands = _certain(_ents(prim.get((f, iso))), _ents(alt.get((f, iso))))
        for e in ([one] if one else cands):
            out.append((iso, e[0], e[1], e[2], e[3]) if pop else (iso, e[0], e[1], e[2]))
    return out
