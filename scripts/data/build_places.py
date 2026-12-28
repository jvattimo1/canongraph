#!/usr/bin/env python3
"""Build canongraph/overview/data/places.tsv (the Overview's offline place list) from GeoNames.

    git show fd65bb61:canongraph/overview/data/places.tsv > /tmp/old-places.tsv
    python scripts/data/build_places.py <folder with cities5000.txt and countryInfo.txt> --old /tmp/old-places.tsv [--out FILE]

The first line writes out the earlier list (Natural Earth populated places, public domain), as committed
before cg191; it is read from that path and is NOT kept in the repo (one file of place names only).

Deterministic and offline: the same two input files always give the same bytes. Source: GeoNames
(geonames.org) "cities5000" (places with a population over 5,000), licence Creative Commons
Attribution 4.0; the attribution is carried in legal/components.yaml and so in
legal/THIRD_PARTY_NOTICES.*. The GeoNames files are NOT kept in the repo.

Columns (tab-separated, as `canongraph.overview.geo._load` reads them):
    name  names  iso2  country  lat  lon  pop
`names` is `|`-joined: the primary spellings (name, then the ASCII name when it folds differently),
then an EMPTY item (`||`) when alternates follow, then the alternate spellings. geo._load reads the
items before the empty one as primary names. Country names: for an ISO code the earlier list (--old)
already had, its name is kept (the page tints countries by that name); otherwise GeoNames' own.
"""
from __future__ import annotations

import argparse
import collections
import difflib
import os
import sys
import unicodedata

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(REPO, "canongraph", "overview", "data", "places.tsv")
MAX_NAMES = 12          # the most spellings of one place (brief); smaller places keep fewer, see _cap
COLUMNS = "name\tnames\tiso2\tcountry\tlat\tlon\tpop"


def fold(t) -> str:
    """The same folding as canongraph.overview.geo.fold (kept here so the script stands alone)."""
    s = unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode()
    return " ".join(s.casefold().replace(".", " ").replace("-", " ").replace("'", "").split())


def _latin(s: str) -> bool:
    letters = [c for c in s if c.isalpha()]
    if not letters:
        return False
    for c in letters:
        try:
            if not unicodedata.name(c).startswith("LATIN"):
                return False
        except ValueError:
            return False
    return True


def _cap(pop: int) -> int:
    """Spellings kept for a place: the file is bounded (about 6 MB), and an exonym is looked for mostly
    for the larger places."""
    return MAX_NAMES if pop >= 100000 else 8 if pop >= 20000 else 5


def usable_alternate(s: str) -> bool:
    s = s.strip()
    if not (2 <= len(s) <= 40) or not _latin(s) or len(fold(s)) < 3:   # (a two-letter spelling is a code: Hr, It)
        return False
    if any(c.isdigit() for c in s):
        return False
    if len(s) <= 3 and s.isalpha() and s.isupper():      # a code (NYC, LA), not a spelling
        return False
    return True


def old_country_names(path: str) -> dict:
    """ISO code -> the country name most used for it in the previous file (ties: the first sorted)."""
    seen: dict = collections.defaultdict(collections.Counter)
    try:
        with open(path, encoding="utf-8") as fh:
            for ln in fh:
                if ln.startswith("#") or not ln.strip():
                    continue
                p = ln.rstrip("\n").split("\t")
                if len(p) >= 4 and p[2] and p[2] != "-99":
                    seen[p[2].upper()][p[3]] += 1
    except OSError:
        pass
    return {iso: sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[0][0] for iso, c in seen.items()}


def old_spellings(path: str) -> dict:
    """(ISO, folded spelling) -> [(lat, lon, every folded spelling of that old place)]: the spellings the
    previous list had for a place stay in the new one, whatever the dump's order puts first."""
    out: dict = collections.defaultdict(list)
    try:
        with open(path, encoding="utf-8") as fh:
            for ln in fh:
                if ln.startswith("#") or not ln.strip():
                    continue
                p = ln.rstrip("\n").split("\t")
                if len(p) < 6 or not p[2] or p[2] == "-99":
                    continue
                allf = {fold(n) for n in p[1].replace("||", "|").split("|")} | {fold(p[0])}
                allf.discard("")
                ent = (float(p[4]), float(p[5]), allf)
                for f in allf:
                    out[(p[2].upper(), f)].append(ent)
    except (OSError, ValueError):
        pass
    return out


def geonames_countries(path: str) -> dict:
    out = {}
    with open(path, encoding="utf-8") as fh:
        for ln in fh:
            if ln.startswith("#") or not ln.strip():
                continue
            p = ln.rstrip("\n").split("\t")
            if len(p) > 4:
                out[p[0].upper()] = p[4]
    return out


def build(folder: str, old_path: str) -> str:
    gn = geonames_countries(os.path.join(folder, "countryInfo.txt"))
    keep = old_country_names(old_path)
    olds = old_spellings(old_path)
    rows = []
    held: dict = collections.defaultdict(list)       # (ISO, folded spelling) -> [(lat, lon)] of the GeoNames rows
    newest = ""
    with open(os.path.join(folder, "cities5000.txt"), encoding="utf-8") as fh:
        for ln in fh:
            p = ln.rstrip("\n").split("\t")
            if len(p) < 19:
                continue
            gid, name, ascii_name, alts, lat, lon, _fc, _fcode, iso = p[:9]
            pop = p[14]
            newest = max(newest, p[18])
            if not name.strip() or not iso:
                continue
            primary = [name.strip()]
            if fold(ascii_name) and fold(ascii_name) != fold(name):
                primary.append(ascii_name.strip())
            cap = _cap(int(pop or 0))
            seen = {fold(x) for x in primary}
            alt = []
            for a in alts.split(","):
                a = a.strip()
                f = fold(a)
                if f in seen or not usable_alternate(a):
                    continue
                seen.add(f)
                alt.append(a)
            room = cap - len(primary)
            if len(alt) > room:
                # GeoNames lists alternates in no useful order: keep the ones closest to the name
                # (München, Muenchen, Munchen for Munich), the dump's order breaking ties
                base = fold(name)
                had: set = set()
                for f0 in {base, fold(ascii_name)}:
                    for la, lo, allf in olds.get((iso.upper(), f0), ()):
                        if abs(la - float(lat)) < 0.5 and abs(lo - float(lon)) < 0.5:
                            had |= allf
                score = [-2.0 if fold(a) in had else
                         -difflib.SequenceMatcher(None, base, fold(a), autojunk=False).ratio() for a in alt]
                order = sorted(range(len(alt)), key=lambda i: (score[i], i))[:max(room, 0)]
                alt = [alt[i] for i in sorted(order)]
            names = "|".join(primary) + (("||" + "|".join(alt)) if alt else "")
            iso = iso.upper()
            country = keep.get(iso) or gn.get(iso) or iso
            for n in names.replace("||", "|").split("|"):
                held[(iso, fold(n))].append((round(float(lat), 3), round(float(lon), 3)))
            rows.append((iso, -int(pop or 0), name, int(gid), "\t".join(
                [name, names, iso, country, f"{float(lat):.3f}", f"{float(lon):.3f}", str(int(pop or 0))])))
    # the union: every row of the earlier list that the GeoNames rows do not already hold (same country, a
    # spelling equal after folding, within 0.3 degrees) stays as it was: the places under 5,000 people, the
    # spellings GeoNames writes differently, the countries it does not know
    gn_by_name = {fold(v): k for k, v in gn.items()}
    added = 0
    with open(old_path, encoding="utf-8") as fh:
        for i, ln in enumerate(fh):
            if ln.startswith("#") or not ln.strip():
                continue
            q = ln.rstrip("\n").split("\t")
            if len(q) < 7:
                continue
            oname, onames, oiso, ocountry, olat, olon, opop = q[:7]
            oiso = oiso.upper()
            other = gn_by_name.get(fold(ocountry))
            usual = {fold(keep.get(oiso, "")), fold(gn.get(oiso, ""))}
            if other and other != oiso and (oiso == "-99" or fold(ocountry) not in usual):
                oiso = other                       # Niue is NU, Kosovo XK, though Natural Earth said NZ / -99
            spell = [oname] + [n for n in onames.split("|") if n]
            la, lo = float(olat), float(olon)
            if all(any(abs(la - a) < 0.3 and abs(lo - b) < 0.3 for a, b in held.get((oiso, fold(n)), ()))
                   for n in spell if fold(n)):
                continue
            added += 1
            rows.append((oiso, -int(float(opop or 0)), oname, 10 ** 9 + i, "\t".join(
                [oname, "|".join(dict.fromkeys(spell)), oiso, ocountry, f"{la:.3f}", f"{lo:.3f}", str(int(float(opop or 0)))])))
    rows.sort(key=lambda r: r[:4])
    head = ("# GeoNames cities5000 (places over 5,000 people), geonames.org, licence Creative Commons "
            f"Attribution 4.0; dump of {newest}; plus {added} places of Natural Earth 10m populated places "
            "(naturalearthdata.com, public domain) that it does not hold. Reduced to name, spellings, country, "
            "latitude, longitude, population. See legal/components.yaml.\n"
            f"# {COLUMNS}\n")
    return head + "".join(r[4] + "\n" for r in rows)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--old", required=True,
                    help="the earlier list (git show fd65bb61:canongraph/overview/data/places.tsv): its country "
                         "names and spellings are kept and its rows GeoNames does not hold are added")
    a = ap.parse_args(argv)
    if not os.path.isfile(a.old):
        ap.error(f"--old {a.old}: no such file (see the header for the command that writes it)")
    text = build(a.folder, a.old)
    with open(a.out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    print(f"{a.out}: {len(text.encode('utf-8'))} bytes, {text.count(chr(10)) - 2} rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
