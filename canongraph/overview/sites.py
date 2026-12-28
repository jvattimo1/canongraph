"""cg186 — locations read from the project's TABLES (no model call).

An application list or a site list carries its places in a column (Site, Location, Country ...).
The Overview's `t_sites` question reads only a few key documents' prose; this reads every current
document's table text from the table catalog, with plain SQL:

  * a column is a LOCATION column when its header is location vocabulary (English, German, French)
    AND at least 60% of its distinct non-empty values (2 to 400 distinct) resolve as a place or a
    country by the bundled gazetteer (`geo`). A "Location" column of cloud / on-premises never does;
  * one grouped query per column reads its distinct values with a row count and one example row;
    a city column and a country column of the same table are read as pairs by one more grouped
    query (per table, only when both qualify);
  * a row is placed by the certain-match rule of `geo.locate` (city + country); a city with no
    country beside it only when the name is ONE place in the whole gazetteer, or ONE place in the
    countries this project already has; a country value alone is a country-level presence; "Munich,
    Germany", "Munich (DE)", "DE - Munich" are split; anything else is an unplaced value.

`find(store, known_iso=...)` returns {sites, countries, unplaced, unplaced_more, columns, stats},
deterministic (sorted), each site / country with up to 3 citations {document, doc_id, sheet, cell,
value}. Only counts and cells leave a table; no value is written anywhere by this module.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import datetime as _dt

from . import geo, state as ST
from ..tabular import project as TP, service as TS

SHARE = 0.6                      # of the distinct values that must resolve
MIN_DISTINCT, MAX_DISTINCT = 1, 400
NAMED_MIN, NAMED_MAX, NAMED_WORDS = 2, 200, 5
MAX_PAIRS = 5000
MAX_UNPLACED = 50
CITES = 3
# cg207: a ONE-word city with no country beside it (a city column alone, a word inside a site's name) is
# placed only when the place has at least this many people. The list of 71,000 places holds towns named
# like ordinary words (Deal, March, Wells, Boom, Normal, Page, Orange, Sale ...); a dot on such a word is a
# wrong fact. A smaller town with a country beside it is placed as before (geo.locate).
CITY_ALONE_MIN = 50000

_COUNTRY = {"country", "countries", "land", "pays", "nation", "laender", "lander"}
_CITY = {"city", "town", "ort", "stadt", "ville", "municipality", "gemeinde"}
_OTHER = {"site", "sites", "location", "locations", "plant", "plants", "facility", "facilities",
          "office", "offices", "region", "standort", "standorte", "werk", "werke",
          "niederlassung", "usine", "usines", "etablissement", "etablissements", "lieu", "sitz",
          "branch", "warehouse", "factory", "headquarters", "hq"}
_SITE_TABLE = frozenset("""site sites location locations plant plants facility facilities footprint standort standorte werk werke
usine usines etablissement etablissements branches offices register""".split())
# cg232: a table with one of these columns is a list of systems, projects or actions BY site: its status
# columns say what state that thing is in, never whether the site is open
_ROW_IS_NOT_THE_SITE = frozenset("""system systems application applications app apps software tool tools module modules erp crm
project projects workstream workstreams initiative initiatives action actions task tasks milestone milestones
rollout migration finding findings risk risks issue issues ticket tickets""".split())
_SEP = re.compile(r"\s+[-–—/|:]\s+")

# cg186b: words that are not site names (hosting, scope, empty answers) ...
GENERIC = frozenset("""cloud saas iaas on-premises onpremises on premises on-prem onprem hosted hosting global all
various multiple n/a na n.a. tbd tba unknown none yes no true false internal external remote hybrid central
local other others misc miscellaneous shared group company worldwide international regional national
europe emea apac latam amer americas asia total tbc - -- ? colocation datacenter data-centre outsourced
vendor vendors third-party thirdparty managed""".split())
# ... and ordinary words of a site's name, never taken as a city on their own
SITE_WORDS = frozenset("""north south east west northern southern eastern western central centre center plant plants
park new old port works work yard site sites office offices factory factories warehouse depot hub campus
tower house building block unit lab labs base mill mine field farm station terminal branch store shop
main head headquarters hq production service services logistics distribution sales research industrial
business technology tech valley river lake mount saint san santa upper lower inner outer bay harbour
harbor island city town village""".split())
_OTHER_PARTY_ANY = frozenset("""customer customers client clients competitor competitors reseller resellers
distributor distributors kunde kunden wettbewerber wettbewerbers vendor vendors supplier suppliers
partner partners lieferant lieferanten fournisseur fournisseurs bank banks lender lenders investor investors
shareholder shareholders insurer insurers banken""".split())
_OTHER_PARTY_HEADER = frozenset("""customer customers client clients competitor competitors reseller resellers
distributor distributors kunde kunden wettbewerber wettbewerbers bank banks lender lenders investor investors
shareholder shareholders""".split())
# cg192: a person's country (an employee's home, birth, nationality) is not the company's presence
_PERSONAL = frozenset("home birth born nationality citizenship residence resident domicile".split())
# ... and a web site's or an address's column is not a place ("Web site", "Site URL")
_NOT_PLACE = frozenset("web website url urls homepage internet email mail domain link".split())
_URL = re.compile(r"(?i)(://|^www\.|@[\w-]+\.|\.(com|org|net|io|de|fr)\b)")
# cg192: a host name with no scheme ("larch.co.uk", "alder.ch/shop"): one word of dot-joined parts
_HOST = re.compile(r"(?i)^[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,10}(/\S*)?$")
_DATEISH = re.compile(r"(?i)(\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}|\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? \d{2,4}\b)")
_CODE = re.compile(r"^\W*[A-Za-z]{1,4}[-_ ]?\d+[A-Za-z]?\W*$")


def other_party(title: Any, sheet: Any, headers: Iterable[Any]) -> bool:
    """A table that lists other parties (customers, vendors ...) is not the company's footprint."""
    if set(geo.fold(f"{title or ''} {sheet or ''}").split()) & _OTHER_PARTY_ANY:
        return True
    return any(set(geo.fold(h).split()) & _OTHER_PARTY_HEADER for h in headers)


def _generic(v: str) -> bool:
    f = geo.fold(v)
    return not f or f in GENERIC or all(w in GENERIC for w in f.split())


def _siteish(v: str) -> bool:
    """A value that could be a site's name: words, 1 to 5 of them, not a number, code, URL, date."""
    v = " ".join(str(v).split())
    if not v or len(v.split()) > NAMED_WORDS or _URL.search(v) or _HOST.match(v) or _DATEISH.search(v) or _generic(v):
        return False
    chars = [c for c in v if not c.isspace()]
    if sum(c.isdigit() for c in chars) * 2 >= len(chars):
        return False
    return bool(re.search(r"[^\W\d_]{2,}", v))


def _named_column(vals: List[Tuple[Any, int, int]]):
    """The kept values of a categorical, site-like column, or None when the column is not one."""
    raw = [(str(v).strip(), n, r) for v, n, r in vals if str(v).strip()]
    if not (NAMED_MIN <= len(raw) <= NAMED_MAX):
        return None
    bad = sum(1 for v, _n, _r in raw if _generic(v) or _URL.search(v) or _HOST.match(v) or _CODE.match(v) or not _siteish(v))
    if bad * 2 >= len(raw):
        return None
    return [(v, n, r) for v, n, r in raw if _siteish(v) and not _CODE.match(v)]


def place_by_name(name: str, scopes: List[Set[str]], small_ok: bool = False) -> Optional[Tuple[str, float, float, str]]:
    """The one gazetteer place named inside a site's name (a word or a two-word run of 4 letters or
    more, not an ordinary site word), unique within the first scope (set of countries) that has it."""
    words = geo.fold(name).split()
    cand: List[List[Tuple[Any, ...]]] = []
    one_word: List[bool] = []
    covered: Set[int] = set()
    # cg192: a run of 3 or 2 words that IS a place is read whole, even with an ordinary site word
    # in it ("New York", "San Diego", "Salt Lake City"): else its last word alone named another
    # town ("York"). A run made only of ordinary site words ("Lake City", "North Park") is not.
    for size in (3, 2):
        for i in range(len(words) - size + 1):
            span = set(range(i, i + size))
            run = words[i:i + size]
            if span & covered or all(w in SITE_WORDS for w in run) or len("".join(run)) < 4:
                continue
            ents = geo.places_named(" ".join(run), pop=True)
            if ents:
                cand.append(ents)
                one_word.append(False)
                covered |= span
    for i, w in enumerate(words):
        if i in covered or w in SITE_WORDS or w in GENERIC or len(w) < 4:
            continue
        ents = geo.places_named(w, pop=True)
        if ents:
            cand.append(ents)
            one_word.append(True)
    if len(cand) != 1:
        return None
    for k, scope in enumerate(scopes):
        if not scope:
            continue
        e = [x for x in cand[0] if x[0] in scope]
        if k > 0:
            small_ok = False                       # cg232: only the row's OWN country settles a small town
        if len(e) == 1:
            # a one-word town under CITY_ALONE_MIN: no dot, and no looking further (prefer none to a move)
            # cg228: `small_ok` - the row itself names the country (a country column beside the name), and the
            # place is the one town of that country the list has: the country settles what the size rule could not
            return None if one_word[0] and e[0][4] < CITY_ALONE_MIN and not small_ok else e[0][:4]
        if len(e) > 1:
            return None
    return None



def role_of(header: Any) -> Optional[str]:
    """'country' | 'city' | 'other' for a header that is location vocabulary, else None."""
    toks = set(geo.fold(header).split())
    if toks & (_PERSONAL | _NOT_PLACE):
        return None
    if toks & _COUNTRY:
        return "country"
    if toks & _CITY:
        return "city"
    if toks & _OTHER:
        return "other"
    return None


def _code_only(v: Any) -> bool:
    """A value that is a country only as its two-letter code ("IT", "GA"), not by name or alias."""
    f = geo.fold(v)
    return len(f) <= 3 and geo.country_code(v) == f


def parse(value: Any, role: str = "country") -> Optional[Tuple[str, Any, Any]]:
    """What one cell value says: ("country", None, iso) | ("split", city, iso) | ("name", text,
    None) | None (empty or a number). cg192: a bare code ("IT", "HR", a US state's "GA") is a
    country only in a country column, and "City, CC" names that country only when the city is in
    it ("Atlanta, GA" is not Gabon)."""
    v = " ".join(str(value if value is not None else "").split())
    if not v or not re.search(r"[^\W\d_]", v):
        return None
    iso = geo.country_code(v)
    if iso and (role == "country" or not _code_only(v)):
        return ("country", None, iso)
    parts: List[str] = []
    m = re.match(r"^(.+?)\s*\(([^()]+)\)$", v)
    if m:
        parts = [m.group(1), m.group(2)]
    elif "," in v:
        parts = [p.strip() for p in v.split(",")]
        parts = [parts[0], parts[-1]]
    else:
        sp = _SEP.split(v)
        if len(sp) == 2:
            parts = sp
    if len(parts) == 2:
        a, b = parts[0].strip(), parts[1].strip()
        ia, ib = geo.country_code(a), geo.country_code(b)
        if ib and not ia and a and (not _code_only(b) or geo.locate(a, ib)):
            return ("split", a, ib)
        if ia and not ib and b and (not _code_only(a) or geo.locate(b, ia)):
            return ("split", b, ia)
    return ("name", v, None)


def _resolves(p: Optional[Tuple[str, Any, Any]]) -> bool:
    if p is None:
        return False
    if p[0] == "country":
        return True
    if p[0] == "split":
        return geo.has_place(p[1], p[2])
    return bool(geo.places_named(p[1]))


def sheet_label(t: Dict[str, Any]) -> str:
    """How a table's place in its document is named in a citation and in a "not ours" choice: the
    sheet, or "page N" for a table of a paged document (the two must match, cg192)."""
    return t.get("sheet") or (f"page {t['page']}" if t.get("page") else "")


def is_location_column(store, doc_id: Any, sheet: Any, column: Any) -> bool:
    """cg192: True when (doc_id, sheet, column) is a location-header column of a current table of
    one of the project's current documents: what "not one of our locations" may name, and nothing
    else (never free text)."""
    if not all(isinstance(x, str) for x in (doc_id, column)) or not isinstance(sheet, (str, type(None))):
        return False
    if not doc_id or not column or not TS.supports_tables(store):
        return False
    TS._schema_once(store)
    with TS.read_conn(store) as conn:
        live = _live(conn)
        if live is not None and doc_id not in live:
            return False
        for t in TP.catalog(conn, doc_id=doc_id):
            if t.get("hidden") or sheet_label(t) != (sheet or ""):
                continue
            if any((c.get("label") or c["name"]) == column and role_of(c.get("label") or c["name"])
                   for c in t["columns"]):
                return True
    return False


def _copies(store) -> Dict[str, str]:
    """{doc_id: family id} for documents the engine's families call copies (the same bytes, an
    import twice, a file in a zip and loose); others are themselves. Never raises."""
    try:
        from ..families import service as FS
        fam = FS.families(store)
        kinds = {f["family_id"]: f.get("kind") for f in fam.get("families") or []}
        return {d: f for d, f in (fam.get("of") or {}).items() if kinds.get(f) == "copies"}
    except Exception:  # noqa: BLE001 - no families: every document is its own source
        return {}


def _live(conn) -> Optional[Set[str]]:
    try:
        return {r[0] for r in conn.execute("SELECT doc_id FROM document")}
    except Exception:  # noqa: BLE001 - no document table to ask: every catalog row counts
        return None


def _skip_sql(skip: Iterable[int]) -> str:
    ids = sorted(int(i) for i in skip)
    return f' AND "_row" NOT IN ({",".join(str(i) for i in ids)})' if ids else ""


def _distinct(conn, sql_name: str, col: str, has_kind: bool, skip: Iterable[int] = ()) -> List[Tuple[Any, int, int]]:
    """ONE grouped query: [(value, rows, example _row)] of the column, empty values left out."""
    w = f'"{col}" IS NOT NULL AND TRIM(CAST("{col}" AS TEXT)) <> \'\''
    if has_kind:
        w += f' AND "{TP.KIND_COLUMN}" IS NULL'
    w += _skip_sql(skip)
    q = (f'SELECT "{col}", COUNT(*), MIN("_row") FROM "{sql_name}" WHERE {w} '
         f'GROUP BY "{col}" LIMIT {MAX_DISTINCT + 1}')
    return [(r[0], int(r[1]), int(r[2])) for r in conn.execute(q).fetchall()]


def _pairs(conn, sql_name: str, a: str, b: str, has_kind: bool, skip: Iterable[int] = ()):
    w = f'"{a}" IS NOT NULL AND TRIM(CAST("{a}" AS TEXT)) <> \'\''
    if has_kind:
        w += f' AND "{TP.KIND_COLUMN}" IS NULL'
    w += _skip_sql(skip)
    q = (f'SELECT "{a}", "{b}", COUNT(*), MIN("_row") FROM "{sql_name}" WHERE {w} '
         f'GROUP BY "{a}", "{b}" LIMIT {MAX_PAIRS}')
    return [(r[0], r[1], int(r[2]), int(r[3])) for r in conn.execute(q).fetchall()]


def _state_rows(conn, t: Dict[str, Any], names: Set[str], label: Dict[str, str], has_kind: bool,
                today: "_dt.date") -> Dict[int, Tuple[str, str, str]]:
    """cg228: {_row: (class, state as written, the state column)} of the rows of a table that are
    closed, sold, planned or not yet open, by the table's own status / opened / closed columns. A
    status column counts only when some of its values are state words."""
    heads = set()
    for c in t["columns"]:
        heads |= set(re.findall(r"[^\W_]+", geo.fold(c.get("label") or c["name"])))
    if heads & _ROW_IS_NOT_THE_SITE:
        return {}                                      # cg232: a rollout tracker's status is the system's or project's, not the site's
    cols = [(c["name"], ST.header_role(c.get("label") or c["name"])) for c in t["columns"]]
    cols = [(n, r) for n, r in cols if r and n in names]
    if not cols:
        return {}
    sel = ", ".join(f'"{n}"' for n, _r in cols)
    w = f' WHERE "{TP.KIND_COLUMN}" IS NULL' if has_kind else ""
    try:
        data = conn.execute(f'SELECT "_row", {sel} FROM "{t["sql_name"]}"{w}').fetchall()
    except Exception:  # noqa: BLE001 - a table that cannot be read has no state column
        return {}
    keep = []
    for i, (n, r) in enumerate(cols):
        if r == "status":
            vals = [str(row[i + 1]) for row in data if row[i + 1] not in (None, "")]
            if not any(ST.site_state_of_text(v) for v in vals):
                continue
        keep.append((i, n, r))
    out: Dict[int, Tuple[str, str, str]] = {}
    for row in data:
        for i, n, r in keep:
            got = ST.site_row_state(r, label.get(n, n), row[i + 1], today)
            if got:
                prior = out.get(int(row[0]))
                if prior is None or (prior[0] == "planned" and got[0] == "closed"):
                    out[int(row[0])] = (got[0], got[1], n)
    return out


def find(store, known_iso: Iterable[str] = (), excluded: Iterable[Tuple[str, str, str]] = (),
         excluded_docs: Iterable[str] = (), today: Any = None) -> Dict[str, Any]:
    """The locations the tables name (see the module docstring). Never raises for a store with no
    tables: the result is then empty. `excluded`: {(doc_id, sheet, column label)} the person said
    are not the company's locations. `excluded_docs` (cg201): documents about another company; their
    tables are not candidates (counted in `left_out.other_company_tables`)."""
    stats: Dict[str, Any] = {"header_columns": 0, "columns": 0, "distinct_values": 0,
                             "by_role": {}, "named_columns": 0, "single_value_columns": 0,
                             "other_party_tables": 0, "excluded_columns": 0, "other_company_tables": 0}
    today = today or _dt.date.today()
    closed_hits: List[Dict[str, Any]] = []
    empty = {"sites": [], "countries": [], "unplaced": [], "unplaced_more": 0, "named": [], "closed": [],
             "columns": 0, "left_out": {"other_parties": 0, "excluded": [], "other_company_tables": 0},
             "stats": stats}
    if not TS.supports_tables(store):
        return empty
    TS._schema_once(store)
    excl = {(str(a), str(b or ""), str(c)) for a, b, c in excluded}
    other_docs = {str(d) for d in excluded_docs or ()}
    left_excl: List[Dict[str, Any]] = []
    hits: List[Dict[str, Any]] = []        # one per (table, value group): what it says and how often
    ncols: List[Dict[str, Any]] = []       # site-like columns whose values are not places
    t_isos: Dict[str, Set[str]] = {}       # the countries a table's own country columns name

    def bump(role: str, key: str) -> None:
        r = stats["by_role"].setdefault(role, {})
        r[key] = r.get(key, 0) + 1

    canon = _copies(store)
    with TS.read_conn(store) as conn:
        live = _live(conn)
        for t in TP.catalog(conn):
            if live is not None and t["doc_id"] not in live:
                continue
            if t.get("hidden") or ST.illustrative(t.get("title"), t.get("sheet"), t.get("caption")):
                continue                               # cg228: an illustration or example is not a fact
            if t["doc_id"] in other_docs:
                stats["other_company_tables"] += 1
                continue
            # cg192: copies of one file (same bytes) are ONE table for the "several tables" rule
            t["_src"] = "|".join(str(x or "") for x in (
                canon.get(t["doc_id"], t["doc_id"]), t.get("sheet"), t.get("page"),
                "\x1f".join(str(c.get("label") or c["name"]) for c in t["columns"])))
            names = {c["name"] for c in t["columns"]}
            label = {c["name"]: (c.get("label") or c["name"]) for c in t["columns"]}
            cand = []
            for c in t["columns"]:
                r = role_of(c.get("label") or c["name"])
                if r and c.get("type") not in ("int", "real", "date", "bool"):
                    cand.append((c["name"], r))
            if not cand:
                continue
            stats["header_columns"] += len(cand)
            if other_party(t.get("title"), t.get("sheet"),
                           [label[n] for n in names if n not in {c[0] for c in cand}]):
                stats["other_party_tables"] += 1
                continue
            cand2 = []
            for name, role in cand:
                if (t["doc_id"], sheet_label(t), label[name]) in excl:
                    stats["excluded_columns"] += 1
                    left_excl.append({"doc_id": t["doc_id"], "document": t.get("source") or "",
                                      "sheet": sheet_label(t), "column": label[name]})
                    continue
                cand2.append((name, role))
            cand = cand2
            if not cand:
                continue
            has_kind = TS._has_kind(conn, t["sql_name"])
            # cg228: a status column says what state a SITE is in only in a table about sites: its first column
            # is a location column, or its sheet / title names sites (an application list's "Status" is not)
            site_table = t["columns"][0]["name"] in {c[0] for c in cand} or bool(
                set(geo.fold(f"{t.get('title') or ''} {t.get('sheet') or ''} {t.get('caption') or ''}").split()) & _SITE_TABLE)
            gone_rows = _state_rows(conn, t, names, label, has_kind, today) if site_table else {}
            qual: List[Tuple[str, str, List[Tuple[Any, int, int]]]] = []
            for name, role in cand:
                if name not in names:
                    continue
                vals = _distinct(conn, t["sql_name"], name, has_kind, gone_rows)
                if not vals or len(vals) > MAX_DISTINCT:
                    continue
                parsed = [(parse(v[0], role), v) for v in vals]
                parsed = [x for x in parsed if x[0] is not None]
                if parsed and sum(1 for p, _v in parsed if _resolves(p)) / len(parsed) >= SHARE:
                    qual.append((name, role, vals))
                    stats["columns"] += 1
                    stats["distinct_values"] += len(vals)
                    bump(role, "gazetteer")
                    if len(vals) == 1:
                        stats["single_value_columns"] += 1
                    continue
                if role in ("other", "city"):
                    kept = _named_column(vals)
                    if kept:
                        ncols.append({"table": t, "col": name, "label": label[name], "role": role,
                                      "vals": kept})
            ctry_q = [q for q in qual if q[1] == "country"]
            for c in ncols:
                if c["table"] is t and "row_iso" not in c and ctry_q:
                    c["row_iso"] = {}
                    for a, b, _n, _row in _pairs(conn, t["sql_name"], c["col"], ctry_q[0][0], has_kind, gone_rows):
                        iso = geo.country_code(b) if b is not None else None
                        if iso:
                            c["row_iso"].setdefault(geo.fold(a), set()).add(iso)
            if gone_rows:
                # cg232: a table whose every row is closed or planned qualifies no column on what is left; its rows
                # must still reach the closed group, never vanish from the page
                closed_hits.append({"table": t, "rows": gone_rows,
                                    "cols": [(n, r) for n, r, _v in qual] or [(n, r) for n, r in cand if n in names],
                                    "label": label, "has_kind": has_kind})
            if qual:
                for n, r, vals in qual:
                    if r == "country":
                        for v, _n, _row in vals:
                            p = parse(v)
                            if p and p[0] == "country":
                                t_isos.setdefault(t["sql_name"], set()).add(p[2])
                countries = [q for q in qual if q[1] == "country"]
                others = [q for q in qual if q[1] != "country"]
                ctx = {"table": t, "has_kind": has_kind}
                if countries and others:
                    cname = countries[0][0]
                    for name, r, vals in others:
                        for a, b, n, row in _pairs(conn, t["sql_name"], name, cname, has_kind, gone_rows):
                            hits.append({**ctx, "col": name, "role": r, "a": a, "b": b, "rows": n,
                                         "row": row, "bcol": cname, "label": label})
                    for name, r, vals in countries[1:]:
                        for v, n, row in vals:
                            hits.append({**ctx, "col": name, "role": r, "a": v, "b": None, "rows": n,
                                         "row": row, "label": label})
                else:
                    for name, r, vals in qual:
                        for v, n, row in vals:
                            hits.append({**ctx, "col": name, "role": r, "a": v, "b": None, "rows": n,
                                         "row": row, "label": label})
        # a site-like column counts when the same name is in 2 tables, or it repeats (3+ values, 2+ rows each)
        in_tables: Dict[str, Set[str]] = {}
        for c in ncols:
            for v, _n, _r in c["vals"]:
                in_tables.setdefault(geo.fold(v), set()).add(c["table"]["_src"])
        named_hits: List[Dict[str, Any]] = []
        for c in ncols:
            vals = c["vals"]
            repeat = len(vals) >= 3 and sum(n for _v, n, _r in vals) / len(vals) >= 2
            shared = any(len(in_tables[geo.fold(v)]) >= 2 for v, _n, _r in vals)
            if not (repeat or shared):
                continue
            stats["named_columns"] += 1
            stats["distinct_values"] += len(vals)
            bump(c["role"], "named")
            for v, n, row in vals:
                named_hits.append({"table": c["table"], "col": c["col"], "label": {c["col"]: c["label"]},
                                   "a": v, "rows": n, "row": row,
                                   "row_iso": (c.get("row_iso") or {}).get(geo.fold(v), set())})
        out = _aggregate(conn, hits, {str(i).lower() for i in known_iso}, named_hits, t_isos)
        out["closed"] = _closed(conn, closed_hits)
    out["left_out"] = {"other_parties": stats["other_party_tables"],
                       "other_company_tables": stats["other_company_tables"],
                       "excluded": sorted(left_excl, key=lambda e: (e["document"], e["sheet"], e["column"]))}
    stats["how"] = out.pop("how")
    out["stats"] = stats
    out["columns"] = stats["columns"]
    return out


def _closed(conn, groups: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """cg228: the rows a site table says are closed, sold, planned or not yet open: {name, country,
    state (as written), class, sources: [the place's cell, the state's cell]}, never counted."""
    out: List[Dict[str, Any]] = []
    for g in groups:
        t = g["table"]
        m = TP._meta(conn, t["sql_name"])
        letters = TP.source_cols(conn, t["sql_name"])
        names = [n for n, r in g["cols"]]
        sel = ", ".join(f'"{n}"' for n in names)
        for row, (cls, state, scol) in sorted(g["rows"].items()):
            try:
                vals = conn.execute(f'SELECT {sel} FROM "{t["sql_name"]}" WHERE "_row" = ?', (row,)).fetchone()
            except Exception:  # noqa: BLE001
                continue
            if vals is None:
                continue
            place = [(n, r, str(v).strip()) for (n, r), v in zip(g["cols"], vals) if v not in (None, "")]
            main = next(((n, v) for n, r, v in place if r != "country"), None) or \
                next(((n, v) for n, r, v in place), None)
            if main is None:
                continue
            ctry = next((v for n, r, v in place if r == "country"), "")

            def cell(col: str) -> Optional[str]:
                if m is not None and m.src_row(row) is not None and letters.get(col):
                    return f"{letters[col]}{m.src_row(row)}"
                return None

            where = t.get("sheet") or (f"page {t['page']}" if t.get("page") else None)
            iso = geo.country_code(ctry) if ctry else None
            out.append({"name": main[1], "country": geo.country_name(iso) if iso else ctry, "class": cls,
                        "state": state,
                        "sources": [{"document": t.get("source") or "", "doc_id": t["doc_id"], "sheet": where,
                                     "cell": cell(main[0]), "value": main[1],
                                     "column": g["label"].get(main[0], main[0])},
                                    {"document": t.get("source") or "", "doc_id": t["doc_id"], "sheet": where,
                                     "cell": cell(scol), "value": state, "column": g["label"].get(scol, scol)}]})
    out.sort(key=lambda e: (e["class"], e["name"].casefold(), e["state"]))
    seen, uniq = set(), []
    for e in out:
        k = (e["name"].casefold(), e["country"].casefold(), e["state"].casefold())
        if k not in seen:
            seen.add(k)
            uniq.append(e)
    return uniq


def _aggregate(conn, hits: List[Dict[str, Any]], known: Set[str], named_hits: List[Dict[str, Any]],
               t_isos: Dict[str, Set[str]]) -> Dict[str, Any]:
    # pass 1: what is certain, and which countries the project has
    seen: List[Tuple[Dict[str, Any], Optional[Tuple[str, Any, Any]], Optional[str]]] = []
    for h in hits:
        pa = parse(h["a"], h.get("role") or "country")
        if pa is None:
            continue
        piso = geo.country_code(h["b"]) if h.get("b") is not None else None
        if pa[0] == "country":
            known.add(pa[2])
            seen.append((h, pa, None))
            continue
        if pa[0] == "split":
            known.add(pa[2])
        elif piso:
            known.add(piso)
        seen.append((h, pa, piso))
    sites: Dict[Tuple[str, str], Dict[str, Any]] = {}
    countries: Dict[str, Dict[str, Any]] = {}
    unplaced: Dict[str, Dict[str, Any]] = {}
    named: Dict[str, Dict[str, Any]] = {}
    how = {"city_country": 0, "city_alone": 0, "name": 0}

    def note(bucket: Dict[str, Any], key: Any, base: Dict[str, Any], h: Dict[str, Any], col: str,
             row: int, value: Any) -> Dict[str, Any]:
        e = bucket.setdefault(key, {**base, "rows": 0, "_tables": set(), "_cands": []})
        e["rows"] += h["rows"]
        e["_tables"].add(h["table"].get("_src") or h["table"]["sql_name"])
        e["_cands"].append((h["table"]["doc_id"], h["table"]["sql_name"], col, row, str(value)))
        return e

    for h, pa, piso in seen:
        a_col = h["col"]
        if pa[0] == "country":
            if h.get("b") is not None:        # a country-valued "other" column beside a country column
                continue
            note(countries, pa[2], {"iso": pa[2]}, h, a_col, h["row"], h["a"])
            continue
        iso, city = (pa[2], pa[1]) if pa[0] == "split" else (piso, pa[1])
        placed = None
        alone = False
        if iso:
            placed = geo.locate(city, iso)
        else:
            ents = geo.places_named(city, pop=True)
            if known:                          # cg192: only a place in a country the project has
                ents = [e for e in ents if e[0] in known]
            if len(ents) == 1 and (len(geo.fold(city).split()) > 1 or ents[0][4] >= CITY_ALONE_MIN):  # cg207
                placed = {"lat": ents[0][1], "lon": ents[0][2], "place": ents[0][3], "iso": ents[0][0]}
                iso = ents[0][0]
                alone = True
        if placed:
            key = (placed["iso"], f'{placed["lat"]:.3f},{placed["lon"]:.3f}')
            e = note(sites, key, {"city": placed["place"], "iso": placed["iso"], "lat": placed["lat"],
                                  "lon": placed["lon"], "_alone": alone}, h, a_col, h["row"], h["a"])
        else:
            if iso:                            # the country is known even if the city is not placed
                note(countries, iso, {"iso": iso}, h, h.get("bcol") or a_col, h["row"], h["b"] or h["a"])
            note(unplaced, geo.fold(h["a"]), {"value": str(h["a"]).strip()}, h, a_col, h["row"], h["a"])

    spell: Dict[str, Dict[str, int]] = {}
    for h in named_hits:
        f = geo.fold(h["a"])
        spell.setdefault(f, {})
        spell[f][str(h["a"]).strip()] = spell[f].get(str(h["a"]).strip(), 0) + h["rows"]
        note(named, f, {"_f": f}, h, h["col"], h["row"], h["a"])
    for f, e in named.items():
        e["name"] = sorted(spell[f].items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        tabs = {c[1] for c in e["_cands"]}
        own: Set[str] = set()
        for tn in tabs:
            own |= t_isos.get(tn, set())
        rowiso: Set[str] = set()
        for h in named_hits:
            if geo.fold(h["a"]) == f:
                rowiso |= h.get("row_iso") or set()
        g = place_by_name(e["name"], [rowiso, own, known], small_ok=len(rowiso) == 1) if rowiso else \
            place_by_name(e["name"], [own, known])
        if g:
            e.update(iso=g[0], lat=g[1], lon=g[2], placed_by="name", place=g[3])
            how["name"] += 1
        else:
            e.update(iso=None, lat=None, lon=None, placed_by=None, place=None)

    cells: Dict[Tuple[str, str], Any] = {}

    def cite(c: Tuple[str, str, str, int, str], lab: Dict[str, Any]) -> Dict[str, Any]:
        doc_id, sql, col, row, val = c
        t = next(h["table"] for h in (hits + named_hits) if h["table"]["sql_name"] == sql)
        m = TP._meta(conn, sql)
        letters = cells.get((sql, "cols"))
        if letters is None:
            letters = cells[(sql, "cols")] = TP.source_cols(conn, sql)
        cell = None
        if m is not None and m.src_row(row) is not None and letters.get(col):
            cell = f"{letters[col]}{m.src_row(row)}"
        return {"document": t.get("source") or "", "doc_id": doc_id,
                "sheet": t.get("sheet") or (f"page {t['page']}" if t.get("page") else None),
                "cell": cell, "value": val, "column": lab.get(col, col)}

    labels: Dict[Tuple[str, str], str] = {}
    for h in hits + named_hits:
        for k, v in (h.get("label") or {}).items():
            labels[(h["table"]["sql_name"], k)] = v

    def finish(e: Dict[str, Any], n: int) -> Dict[str, Any]:
        cands = sorted(e.pop("_cands"), key=lambda c: (c[0], c[1], c[3], c[2]))
        seen_c, picked = set(), []
        for c in cands:
            k = (c[1], c[2], c[3])
            if k in seen_c:
                continue
            seen_c.add(k)
            picked.append(c)
            if len(picked) >= n:
                break
        e["tables"] = len(e.pop("_tables"))
        e["sources"] = [cite(c, {c[2]: labels.get((c[1], c[2]), c[2])}) for c in picked]
        return e

    out_sites = []
    for e in sites.values():
        alone = e.pop("_alone")
        how["city_alone" if alone else "city_country"] += 1
        e = finish(e, CITES)
        e["country"] = geo.country_name(e["iso"])
        out_sites.append(e)
    out_sites.sort(key=lambda s: (-s["rows"], s["country"], s["city"], s["lat"], s["lon"]))
    out_c = []
    for e in countries.values():
        e = finish(e, CITES)
        e["country"] = geo.country_name(e["iso"])
        out_c.append(e)
    out_c.sort(key=lambda c: (-c["rows"], c["country"]))
    ups = sorted(unplaced.values(), key=lambda u: (-u["rows"], u["value"].casefold(), u["value"]))
    out_u = []
    for e in ups[:MAX_UNPLACED]:
        e = finish(e, 1)
        e["source"] = e.pop("sources")[0] if e["sources"] else None
        out_u.append(e)
    out_n = []
    for e in sorted(named.values(), key=lambda e: (-e["rows"], e["name"].casefold(), e["name"])):
        e.pop("_f")
        e = finish(e, CITES)
        e["country"] = geo.country_name(e["iso"]) if e.get("iso") else ""
        out_n.append(e)
    # the names several tables use come first: they are the surest sites
    out_n.sort(key=lambda e: (-int(e.get("tables") or 0), -int(e.get("rows") or 0),
                              e["name"].casefold(), e["name"]))
    return {"sites": out_sites, "countries": out_c, "unplaced": out_u,
            "unplaced_more": max(0, len(ups) - MAX_UNPLACED), "named": out_n, "how": how}
