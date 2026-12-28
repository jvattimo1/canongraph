"""cg167 — key people: from the fact sheet's people answers (name, role, organisation, quote) and
from calls (participants; the organisation the call states). Merged by name with the engine's own
person resolution (`identity.fold_key`: case, punctuation and spacing; the call's linker match to
a known person), plus one narrow rule for a name written two ways: the same surname and a first
name that differs by at most one letter ("Katharina" / "Katarina"), only when neither side names a
different organisation. At most MAX_PEOPLE (30), ordered by the seniority words of the role (chief and
C-level titles, then head / director / president, then the rest), then by first appearance (the
fact sheet's people before call participants). Each person lists where they appear.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

MAX_PEOPLE = 30             # cg213: the page's table scrolls; the order is by seniority, then first appearance
PLACES_MAX = 4


def _key(name: str) -> Optional[str]:
    from ..identity import fold_key
    fk = fold_key("person", name)
    return fk[0] if fk else None


def _parts(name: str) -> List[str]:
    from ..identity import _tokens
    return [t.casefold() for t in _tokens(name)]


def _one_letter(a: str, b: str) -> bool:
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1 or min(len(a), len(b)) < 3:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = j = diff = 0
    while i < len(a) and j < len(b):
        if a[i] == b[j]:
            i += 1
            j += 1
            continue
        diff += 1
        if diff > 1:
            return False
        if len(a) == len(b):
            i += 1
        j += 1
    return diff + (len(b) - j) + (len(a) - i) <= 1


def same_person(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    if a.get("entity_id") and a.get("entity_id") == b.get("entity_id"):
        return True
    ka, kb = _key(a["name"]), _key(b["name"])
    if ka and ka == kb:
        return True
    pa, pb = _parts(a["name"]), _parts(b["name"])
    if len(pa) < 2 or len(pb) < 2 or pa[-1] != pb[-1]:
        return False
    oa, ob = (a.get("org") or "").casefold(), (b.get("org") or "").casefold()
    if oa and ob and oa not in ob and ob not in oa:
        return False
    return _one_letter(pa[0], pb[0])


_DMY = re.compile(r"(?<!\d)(\d{1,2})\.(\d{1,2})\.(\d{4})(?!\d)")
_NAME_DATE = re.compile(r"(?<!\d)(?<!\d[.,])((?:19|20)\d{2})([-_.]?)(0[1-9]|1[0-2])(?:\2(0[1-9]|[12]\d|3[01]))?(?!\d)(?![.,]\d)")
_VER = re.compile(r"(?i)(?<![a-z0-9])(?:v|ver|version|rev|revision)[ ._-]?(\d+)(?:\.(\d+))?(?![a-z0-9])")


def doc_stamp(name: Any, head: Any) -> Tuple[Optional[Tuple[int, int, int]], Optional[Tuple[int, int]]]:
    """cg228: (the document's own date (y, m, d) from its opening text, its version order (major, minor)
    from its file name), either None. A date is the first one stated in the opening 3,000 characters."""
    from .timeline import parse_precise
    t = str(head or "")[:3000]
    d = None
    m = _DMY.search(t)
    iso, _prec = parse_precise(t)
    if m and (iso is None or t.find(m.group(0)) < t.find(str(iso.year))):
        try:
            import datetime as _dt
            d = _dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            d = None
    d = d or iso
    if d is None:                       # cg239: no date in its opening text: a full date in its file name ("2026-03", "20260314")
        fm = _NAME_DATE.search(str(name or ""))
        if fm:
            try:
                import datetime as _dt
                d = _dt.date(int(fm.group(1)), int(fm.group(3)), int(fm.group(4) or 1))
            except ValueError:
                d = None
    v = _VER.search(str(name or ""))
    return ((d.year, d.month, d.day) if d else None,
            (int(v.group(1)), int(v.group(2) or 0)) if v else None)


def newer(a: Any, b: Any) -> Optional[bool]:
    """Is stamp `a` a newer document than stamp `b`? By the document's date when both have one, else by
    version order when both have one; None when they cannot be told."""
    if not a or not b:
        return None
    if a[0] and b[0] and a[0] != b[0]:
        return a[0] > b[0]
    if a[1] and b[1] and a[1] != b[1]:
        return a[1] > b[1]
    return None


def _add(people: List[Dict[str, Any]], row: Dict[str, Any]) -> None:
    from . import names as _NM
    if _NM.is_status_word(row.get("name")):           # cg294
        return
    for p in people:
        if same_person(p, row):
            _merge_into(p, row)
            return
    people.append({**row, "spellings": []})


def _merge_into(p: Dict[str, Any], row: Dict[str, Any]) -> None:
    r_new, r_old = row.get("role"), p.get("role")
    oa, ob = str(row.get("org") or "").casefold(), str(p.get("org") or "").casefold()
    same_org = not (oa and ob and oa not in ob and ob not in oa)       # a namesake elsewhere lends no title
    if same_org and r_new and r_old and " ".join(str(r_new).casefold().split()) != " ".join(str(r_old).casefold().split()):
        n = newer(row.get("stamp"), p.get("stamp"))
        if n is True:                                 # the newest document's title stands, the older one is kept
            p.setdefault("also_roles", [])
            if r_old not in p["also_roles"]:
                p["also_roles"].append(r_old)
            p["role"], p["stamp"] = r_new, row.get("stamp")
        else:                                         # older, or cannot be told (cg232): the title is kept, never lost
            p.setdefault("also_roles", [])
            if r_new not in p["also_roles"]:
                p["also_roles"].append(r_new)
    for k in ("role", "org", "entity_id"):
        if not p.get(k) and row.get(k):
            p[k] = row[k]
            if k == "role":
                p["stamp"] = row.get("stamp")
    if row["name"] != p["name"] and row["name"] not in p["spellings"]:
        p["spellings"].append(row["name"])
    for pl in row["places"]:
        if pl not in p["places"]:
            p["places"].append(pl)
    p["weight"] += row["weight"]
    p["calls"] += row.get("calls", 0)
    p["in_facts"] = p["in_facts"] or row.get("in_facts", False)
    p["in_text"] = p.get("in_text", False) or row.get("in_text", False)
    for r in row.get("also_roles") or []:          # a merged person's own older titles stay reachable
        if r != p.get("role") and r not in p.setdefault("also_roles", []):
            p["also_roles"].append(r)
    for sp in row.get("spellings") or []:
        if sp != p["name"] and sp not in p["spellings"]:
            p["spellings"].append(sp)


_HONORIFIC = re.compile(r"(?i)^(?:dr|prof|mr|mrs|ms|miss|herr|frau|mme|mlle|sir)\.?\s+")   # never "M." (an initial)
_WORD = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*")


def _initial_and_surname(name: Any) -> Optional[Tuple[str, str, bool]]:
    """(first letter, surname, written with an initial only) of a two-or-more-word name, else None."""
    toks = _WORD.findall(_HONORIFIC.sub("", " ".join(str(name or "").split())))
    if len(toks) < 2:
        return None
    return toks[0][0].casefold(), toks[-1].casefold(), len(toks[0]) == 1


def _merge_initials(people: List[Dict[str, Any]]) -> None:
    """cg239: "J. Ashgrove" and "Juniper Ashgrove" are one person when exactly one full name fits the
    initial and the surname (and neither names a different organisation); two full names that fit
    ("Juniper" and "Jasmine Ashgrove") leave the initial on its own. The full name is shown, the initial
    kept as another spelling, the newer document's title stands."""
    for p in list(people):
        k = _initial_and_surname(p["name"])
        if not k or not k[2]:
            continue
        fits = []
        for q in people:
            kq = _initial_and_surname(q["name"])
            if q is p or not kq or kq[2] or kq[:2] != k[:2]:
                continue
            oa, ob = str(p.get("org") or "").casefold(), str(q.get("org") or "").casefold()
            if oa and ob and oa not in ob and ob not in oa:
                continue
            fits.append(q)
        if len(fits) == 1:
            q = fits[0]
            _merge_into(q, {**p, "name": p["name"]})
            if p["name"] not in q["spellings"]:
                q["spellings"].append(p["name"])
            people.remove(p)


def from_facts(facts: Dict[str, Dict[str, Any]], stamps: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for f in facts.values():
        if f.get("kind") != "people":
            continue
        for it in f.get("items") or []:
            name = it.get("name") or it.get("value")
            if not name:
                continue
            place = {"document": it.get("document"), "doc_id": it.get("doc_id"),
                     "where": it.get("where"), "quote": it.get("quote")}
            _add(out, {"name": name, "role": it.get("role"), "org": it.get("org"), "places": [place],
                       "weight": 1, "calls": 0, "in_facts": True, "in_text": True,
                       "stamp": (stamps or {}).get(it.get("doc_id"))})
    return out


def from_calls(S) -> List[Dict[str, Any]]:
    try:
        from ..calls import service as CSV
        rows = CSV.list_calls(S, limit=200).get("calls") or []
    except Exception:  # noqa: BLE001
        return []
    out: List[Dict[str, Any]] = []
    for c in rows:
        for p in c.get("participants") or []:
            name = str(p.get("name") or "").strip()
            if not name or name.casefold().startswith("speaker"):
                continue
            place = {"call": c.get("title") or c.get("source"), "doc_id": c.get("doc_id"),
                     "date": c.get("date")}
            day = re.match(r"(\d{4})-(\d{2})-(\d{2})", str(c.get("date_day") or ""))
            stamp = ((int(day.group(1)), int(day.group(2)), int(day.group(3))), None) if day else None
            _add(out, {"name": name, "role": p.get("role"), "org": p.get("org") or p.get("org_domain"),
                       "entity_id": p.get("entity_id"), "places": [place], "weight": 1, "calls": 1,
                       "in_facts": False, "stamp": stamp})       # cg239: a call's title is as new as the call
    return out


def _resolve(S, people: List[Dict[str, Any]]) -> None:
    """The engine's own person match (the linker over known people) for the fact-sheet names."""
    if not people:
        return
    try:
        from ..calls import people as PE
        ld = S._link_dictionary()
        got = PE.resolve_participants(ld, [{"name": p["name"]} for p in people])
    except Exception:  # noqa: BLE001
        return
    for p, g in zip(people, got):
        if g.get("match") == "exact" and g.get("entity_id"):
            p["entity_id"] = g["entity_id"]


import re

_TOP = re.compile(r"(?i)\b(?:chief|c[a-z]o|ceo|cfo|coo|cto|cio|cmo|chro|ciso|cdo|cpo|cso|chair(?:man|woman|person)?|"
                  r"founder|co-founder|managing partner|general partner|geschaeftsfuehrer(?:in)?|"
                  r"geschäftsführer(?:in)?|directeur general|directeur général|directrice générale|pdg|"
                  r"vorstand|vorstandsvorsitzende[rn]?|vorsitzende[rn]?|gérant|gérante)\b")
# cg225: "president" is the top of a company, "vice president" is not (it is in _SENIOR below)
_PRESIDENT = re.compile(r"(?i)(?<!vice )(?<!vice-)\b(?:president|président|présidente|präsident|präsidentin)\b")
# cg225: "owner" is the top only as a role of its own ("Owner", "Founder and owner", "Co-owner"), never as
# the head of a job title ("Product Owner", "Process owner", "System owner")
_OWNER = re.compile(r"(?i)(?:^|[,;/&|+]|\b(?:and|und|et)\b)\s*(?:the\s+)?(?:(?:co|sole|majority|minority|joint)[\s-]+)?"
                    r"(?:owner|inhaber|inhaberin|eigentümer|eigentümerin|propriétaire)\b")
_SENIOR = re.compile(r"(?i)\b(?:head|director|managing director|vice[ -]president|vice[ -]président|vice[ -]présidente|"
                     r"vizepräsident|vizepräsidentin|vp|svp|evp|partner|principal|"
                     r"leiter|leiterin|direktor|direktorin|directeur|directrice|general manager|gm)\b")


def seniority(role: Any) -> int:
    """0 chief / C-level / president / owner, 1 head, director, vice president and the like, 2 anything else."""
    r = str(role or "").strip()
    if _TOP.search(r) or _PRESIDENT.search(r) or _OWNER.search(r):
        return 0
    if _SENIOR.search(r):
        return 1
    return 2


def key_people(S, facts: Dict[str, Dict[str, Any]], with_calls: bool = True, *,
               rows: Optional[List[Dict[str, Any]]] = None, company: Optional[List[str]] = None,
               others: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """The company's people. cg238: `rows` are people read from tables (no call), merged with the ones
    the model found; `company` the names the company goes by (with it, a person whose organisation is
    stated as another one, or whose title is another entity's, is not the company's) and `others`, a
    list, receives those people ("Other people named", with who they are with, as written)."""
    stamps: Dict[str, Any] = {}
    try:
        from . import factsheet as F
        items = [it for f in facts.values() for it in ((f.get("items") or []) if f.get("kind") == "people" else [])]
        for it in items + list(rows or []):
            did = it.get("doc_id")
            if did and did not in stamps:
                d = F.document(S, did)
                stamps[did] = doc_stamp(it.get("document") or (d or {}).get("name"), (d or {}).get("text"))
    except Exception:  # noqa: BLE001 - no dates: the first title stands as before
        stamps = {}
    people = from_facts(facts, stamps)
    for it in rows or []:
        place = {"document": it.get("document"), "doc_id": it.get("doc_id"), "where": it.get("where"), "quote": it.get("quote")}
        _add(people, {"name": it["name"], "role": it.get("role"), "org": it.get("org"), "places": [place], "weight": 1,
                      "calls": 0, "in_facts": True, "in_text": False, "stamp": stamps.get(it.get("doc_id"))})
    _resolve(S, people)
    if with_calls:
        for row in from_calls(S):
            _add(people, {k: v for k, v in row.items() if k != "spellings"})
    _merge_initials(people)
    if company:
        mine = []
        for p in people:
            if is_other_person(p, company):
                if others is not None:
                    others.append(p)
            else:
                mine.append(p)
        people = mine
        if others is not None:
            others[:] = [_shape(p) for p in select(others)]
    return [_shape(p) for p in select(people)]


def select(people: List[Dict[str, Any]], cap: int = MAX_PEOPLE) -> List[Dict[str, Any]]:
    """cg239: who is kept when there are more than `cap`, and in which order they are shown. The people
    the documents' own text names (the fact sheet's reading: management and deal contacts) are kept
    first, every one of them up to the cap; only the places left are filled with people found only in a
    table or only on a call (by seniority, then first appearance). The kept people are then shown by
    seniority, the text's before the others, then first appearance. A table's people never push the
    text's out."""
    order = {id(p): i for i, p in enumerate(people)}              # first appearance
    ranked = sorted(people, key=lambda p: (0 if p.get("in_text") else 1, seniority(p.get("role")),
                                           0 if p.get("in_facts") else 1, order[id(p)]))
    kept = ranked[:cap]
    kept.sort(key=lambda p: (seniority(p.get("role")), 0 if p.get("in_text") else 1,
                             0 if p.get("in_facts") else 1, order[id(p)]))
    return kept


def _shape(p: Dict[str, Any]) -> Dict[str, Any]:
    return {"name": p["name"], "role": p.get("role"), "org": p.get("org"),
            "also_written": p["spellings"], "also_roles": p.get("also_roles") or [], "places": p["places"][:PLACES_MAX],
            "calls": p["calls"]}


# ── whose people (cg238) ─────────────────────────────────────────────────────────────────────

_LEGAL_W = frozenset("gmbh ag plc bv nv llp ltd limited se kft ab inc co corp corporation sa srl spa oy as llc the "
                     "and und et of de du des von der die das la le les el".split())
_GENERIC_ORG = frozenset("company group holding holdings management team board leadership executive executives "
                         "organisation organization business division department unit target seller parent "
                         "industries industrie international global".split())
_COMPANY_SELF = re.compile(r"(?i)^(?:the )?(?:company|target|management|management team|leadership|executive team|"
                           r"executive management|board|the business|business|n/?a|-)$")
# a title that is another entity's: "Group CFO", "CEO of the parent", "Divisional president, Fabrication division"
_TOPW = (r"chief|ceo|cfo|coo|cto|cio|cro|chro|ciso|cdo|cmo|president|chairman|chairwoman|chair|managing director|"
         r"general counsel|head of|vorstand\w*|vorsitzende\w*|geschaeftsfuehrer\w*|geschäftsführer\w*|pdg|directeur\w*")
_OTHER_TITLE = re.compile(rf"(?i)^\s*(?:group|konzern|gruppen|parent|holding|seller'?s?)[\s-]+(?:{_TOPW})\b|"
                          r"(?<![a-z])(?:external|outside|independent|industry|market|sector|third[- ]party)\s+expert\b")
# cg239: an expert by their title ("Expert", "Expert, former sales director of a competitor") or a person who
# no longer works there ("Former CFO", "ex-employee")
_OUTSIDER = re.compile(r"(?i)^\s*(?:the\s+)?expert\b|\bexpert\s+(?:network|call|interview|panel)\b|"
                       r"(?<![a-z])(?:former|formerly|ex-|retired|ehemalige\w*|ancien|ancienne)(?![a-z])")
# a call whose title says it is an expert call, an expert interview or a market / channel check
_EXPERT_CALL = re.compile(r"(?i)(?<![a-z])(?:expert(?:\s+(?:call|interview|session|network))?|expertengespr\w*|"
                          r"market (?:call|check|interview)|channel check|industry (?:call|interview)|"
                          r"customer (?:reference )?(?:call|interview)|reference call)(?![a-z])")
_OF_ELSE = re.compile(r"(?i)\b(?:chief [a-z]+ officer|ceo|cfo|coo|cto|cio|president|chairman|chairwoman|chair|director|"
                      r"member|executive|officer|vorstand|vorsitzende[rn]?)\s+(?:of|at|from|bei|von|chez)\s+(?:the\s+)?"
                      r"(?:group|parent(?: company)?|holding|seller)(?:\s+(?:board|management|executive board|committee))?\s*$")


def _name_tokens(s: Any) -> set:
    from .contracts import fold
    return {w for w in fold(s).split() if w not in _LEGAL_W and w not in _GENERIC_ORG and len(w) > 1}


def company_names(*names: Any) -> List[str]:
    """The names the company goes by (the fact sheet's company name, the project's subject)."""
    seen: List[str] = []
    for n in names:
        for x in (n if isinstance(n, (list, tuple)) else [n]):
            x = " ".join(str(x or "").split())
            if x and x.casefold() not in {y.casefold() for y in seen}:
                seen.append(x)
    return seen


_INTERIM = re.compile(r"(?i)(?<![a-z])(?:interim|acting|ad interim|kommissarisch\w*|par int[ée]rim)(?![a-z])")
_GROUP_WORD = re.compile(r"(?i)(?<![a-z])(?:group|gruppe|groupe|grupo|gruppo|konzern)(?![a-z])")
_ROLE_SPLIT = re.compile(r"(?i)\s*(?:;|,|/|\||&|\band\b|\bund\b|\bet\b|\balso\b)\s*")


def _is_group(company: List[str]) -> bool:
    """The company's own name says it is a group ("Birchfield Group"): its "Group CFO" is its own."""
    return any(_GROUP_WORD.search(str(c or "")) for c in company)


def _other_title(role: str, company_is_group: bool) -> bool:
    """cg239: a title that is another entity's, read part by part: "Chief Executive Officer and member of the
    parent's board" is the company's CEO (one part is an ordinary title); "Group CFO" is the company's own
    when the company is itself a group."""
    parts = [x for x in _ROLE_SPLIT.split(role) if x and x.strip()] or [role]
    def other(x: str) -> bool:
        if _OF_ELSE.search(x) or _OUTSIDER.search(x):
            return True
        return bool(_OTHER_TITLE.search(x)) and not (company_is_group and re.match(r"(?i)^\s*(?:group|konzern|gruppen)\b", x))
    titles = [x for x in parts if _JOB.search(x) or _TOP.search(x) or _PRESIDENT.search(x) or other(x)] or [role]
    return all(other(x) for x in titles)  # a part that is no title ("Cedar Holding") neither keeps nor sends away


def is_other_person(p: Dict[str, Any], company: List[str]) -> bool:
    """cg238: a person is NOT the company's when the document names a different organisation for
    them (a parent's executive, an adviser's or vendor's staff, an expert), or their title is another
    entity's ("Group CFO"). No organisation and an ordinary title: the company's, as before. A person
    seen on a call keeps the organisation the call gives; a person with two organisations is the
    company's when one of them is."""
    org = " ".join(str(p.get("org") or "").split())
    mine = set()
    for c in company:
        mine |= _name_tokens(c)
    role = str(p.get("role") or "")
    if role and _INTERIM.search(role) and not _OF_ELSE.search(role):
        return False                      # cg239: an interim or acting manager serves the company, whoever employs them
    if org and not _COMPANY_SELF.match(org):
        ot = _name_tokens(org)
        if ot and mine and not (ot & mine):
            return True
        if ot and mine and (ot & mine):
            return False
    if role and _other_title(role, _is_group(company)):
        return True
    places = p.get("places") or []
    if not p.get("in_facts") and places and all(pl.get("call") is not None for pl in places) and \
            any(_EXPERT_CALL.search(str(pl.get("call") or "")) for pl in places):
        return True                       # seen only on an expert call (and never named in a document): the expert or the buyer's team
    return False


# ── people named in tables, no call (cg238) ──────────────────────────────────────────────────

MAX_TABLE_PEOPLE = 60
MAX_PEOPLE_TABLE_ROWS = 60

_NAME_HEAD = frozenset(("name", "names", "full name", "person", "employee", "manager", "contact", "contact person",
                        "ansprechpartner", "ansprechpartnerin", "mitarbeiter", "vorname nachname", "nom", "nom et prenom",
                        "nombre", "nome", "persona", "nombre y apellidos", "nome e cognome", "cognome nome", "responsable", "name of person", "executive", "member"))
_ROLE_HEADS = (("title", "job title", "position", "role", "titel", "rolle", "stelle", "poste", "titre", "cargo", "puesto",
                "ruolo", "qualifica", "posizione", "designation", "job role", "stellung", "bezeichnung", "fonction",
                "funktion", "function", "responsabilidad", "responsabilite", "cargo", "puesto", "ruolo", "funzione", "funcion", "función"),)
_ROLE_WORDS = [w for grp in _ROLE_HEADS for w in grp]
_ORG_HEAD = frozenset(("company", "organisation", "organization", "employer", "firm", "entity", "unternehmen",
                       "organisme", "entreprise", "societe", "empresa", "azienda", "organizzazione", "organización",
                       "legal entity", "affiliation", "works for", "represents"))
_REPORTS = frozenset(("reports to", "report to", "reporting to", "supervisor", "line manager", "berichtet an",
                      "vorgesetzter", "vorgesetzte", "rattache a", "responsable hierarchique", "reports", "superior"))
# what a table that is a LIST OF THE COMPANY'S PEOPLE is called (title, sheet, caption, document name)
_CUE = re.compile(
    r"(?<![a-z0-9])(?:management|manager team|leadership|executives?|executive team|senior team|directors?|board|"
    r"team|organi[sz]ation(?:al)?(?: chart)?|org chart|organigram\w*|organigramme|key (?:people|contacts?|persons?|staff|personnel|employees)|"
    r"people|leitung|fuehrung|führung|geschaeftsleitung|geschäftsleitung|vorstand|geschaeftsfuehrung|geschäftsführung|"
    r"managementteam|organisation|organigramm|direction|equipe|équipe|comite de direction|comité de direction|"
    r"direccion|dirección|equipo directivo|equipo de gestion|equipo de gestión|direzione|organigrama|organigramma|team di gestione|ansprechpartner|contacts)(?![a-z0-9])")
# ... and what it must not be called: another party's people, a list of signatories or attendees
_DOC_CUE = re.compile(r"(?<![a-z0-9])(?:org(?:ani[sz]ation)? chart|organigram\w*|key people|key contacts|management team|"
                      r"leadership team|managementteam|organisationsplan|organigramme)(?![a-z0-9])")
_NEG = re.compile(
    r"(?<![a-z0-9])(?:customers?|clients?|vendors?|suppliers?|advis[eo]rs?|consultants?|working group|signator\w*|signatures?|"
    r"attendees?|attendance|participants?|invitees?|guests?|speakers?|panel|experts?|interviewee\w*|bidders?|buyers?|"
    r"counterpart\w*|lenders?|banks?|auditors?|investors?|shareholders?|parent|group board|holding|seller|"
    r"kunden?|lieferanten?|berater|teilnehmer\w*|unterzeichner\w*|gaeste|gäste|clients|fournisseurs?|participants|"
    r"invites?|distribution list|steering committee|lenders|bidder|data room|nda|term sheet|engagement letter|"
    r"process letter|statement of work|proposal|agreement|contract|invoice|minutes|"
    # cg239: lists of people that are not the management: who signs, who attends, who is trained, who is on
    # call, who may access or approve, who is interviewed, who is responsible in a project (RACI)
    r"signing|signature pages?|calls?|meetings?|kick[- ]?off|agenda|workshops?|interviews?|training|courses?|"
    r"rota|roster|on[- ]call|shifts?|raci|access|permissions?|user list|users|approv\w*|authori[sz]ation\w*|"
    r"payroll|employee list|staff list|headcount list|schulung\w*|bereitschaft\w*|zugriff\w*|berechtigung\w*|formation)(?![a-z0-9])")
# cg239: a column that makes a list of people something else than the management (a course, a shift, a
# system, an approval limit, an interview slot, a RACI letter)
_NEG_COL = re.compile(r"(?<![a-z0-9])(?:course|training|certificat\w*|shift|week|rota|slot|interview\w*|meeting|"
                      r"system|application|access|permission\w*|rights?|limit|threshold|approval\w*|authority|"
                      r"signature|signed|attend\w*|raci|responsible|accountable|consulted|informed|salary|"
                      r"pay|wage|grade|schulung|kurs|schicht|berechtigung\w*)(?![a-z0-9])")
_JOB = re.compile(
    r"(?i)\b(?:chief|ceo|cfo|coo|cto|cio|chro|ciso|managing|director|head|manager|lead|leiter\w*|direktor\w*|"
    r"gesch[aä]ftsf[uü]hrer\w*|vorstand\w*|controller|officer|president|vp|partner|supervisor|responsable|"
    r"directeur\w*|directrice|gerente|jefe|capo|responsabile|engineer|ingenieur\w*|architect|coordinator|"
    r"specialist|analyst|administrator|buyer|planner|foreman|superintendent)\b")
_MANAGERIAL = re.compile(r"(?i)\b(?:manager|managing|head|lead|leiter\w*|director|direktor\w*|directeur\w*|directrice|"
                         r"controller|officer|chief|president|vp|partner|responsable|responsabile|gerente|jefe|capo|"
                         r"gesch[aä]ftsf[uü]hrer\w*|vorstand\w*|prokurist\w*|secretary|treasurer|founder|owner)\b")
_PERSON_PREFIX = re.compile(r"(?i)^(?:dr|prof|mr|mrs|ms|miss|herr|frau|mme|m|mlle|sir|dipl|ing|mag)\.?\s+")
_PARTICLE = frozenset("von van de der den di da du la le zu zur ten ter bin al el dos das del della".split())
_NOT_PERSON = frozenset("gmbh ag plc bv nv llp ltd limited kft inc corp corporation sa srl spa oy llc partners group holding "
                        "advisory consulting services systems technologies solutions bank capital team department office "
                        "management board committee vacant open tbd tba unknown various".split())


def looks_like_person(name: Any) -> bool:
    from . import names as _NM
    if _NM.is_status_word(name):                      # cg294: "Not Started", "Owner" ... are not people
        return False
    t = " ".join(str(name or "").split())
    if not t or len(t) > 60 or re.search(r"\d|@|/", t):
        return False
    t = _PERSON_PREFIX.sub("", t)
    toks = t.replace(",", " ").split()
    if not 2 <= len(toks) <= 5:
        return False
    for w in toks:
        lw = w.casefold().strip(".")
        if lw in _NOT_PERSON:
            return False
        if lw in _PARTICLE:
            continue
        if not re.match(r"^[A-ZÀ-ÖØ-Ý][A-Za-zÀ-ÖØ-öø-ÿ'’.\-]*$", w):
            return False
    return True


def _hwords(label: Any) -> str:
    from .contracts import fold
    return fold(label)


def _classify(columns: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """{name, role, org, reports} column names of a list of people (a person-name column and a title /
    position column), else None."""
    text = [c for c in columns if c.get("type") == "TEXT"]
    heads = {c["name"]: _hwords(c.get("label") or c["name"]) for c in text}
    bad = ("company", "customer", "vendor", "supplier", "client", "site", "plant", "product", "project", "entity",
           "account", "firm", "department", "function", "role", "title", "position")
    name = next((c for c in text if heads[c["name"]] in _NAME_HEAD
                 or (heads[c["name"]].endswith(" name") and not any(b in heads[c["name"]].split() for b in bad))), None)
    if name is None:
        return None
    role = None
    for w in _ROLE_WORDS:                           # job title and position before function
        role = next((c for c in text if c is not name and (heads[c["name"]] == w or heads[c["name"]].endswith(" " + w))), None)
        if role:
            break
    if role is None:
        return None
    org = next((c for c in text if c not in (name, role) and heads[c["name"]] in _ORG_HEAD), None)
    rep = next((c for c in text if c not in (name, role) and heads[c["name"]] in _REPORTS), None)
    return {"name": name["name"], "role": role["name"], "org": org["name"] if org else None,
            "reports": rep["name"] if rep else None, "role_head": heads[role["name"]]}


def table_people(store, older_docs: Iterable[str] = (), excluded_docs: Iterable[str] = (),
                 company: Optional[List[str]] = None, avoid: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """cg238: the people a MANAGEMENT / ORGANISATION / KEY-CONTACT table names, from every document of
    the project (not only the key ones), no call. A table is read when it has a person-name column and a
    title or position column AND is called a team / management / organisation / key-contacts table (its
    sheet, title, caption or the document's name) or has a reports-to column. Not read: a table whose
    sheet, caption or document speaks of customers, vendors, advisers, a working group, signatories,
    attendees, an expert, a bank or the PARENT (`avoid`: the names of the seller and the parent), a
    document set aside or an older version, a name column that is mostly not people's names, a table of
    more than MAX_PEOPLE_TABLE_ROWS rows. A row whose organisation column names another organisation
    than the company's is left out. Each row: {name, role, org, document, doc_id, where, quote}."""
    out: List[Dict[str, Any]] = []
    try:
        from ..tabular import service as TS
        from .contracts import fold
        if not TS.supports_tables(store):
            return out
        skip = {str(d) for d in older_docs or ()} | {str(d) for d in excluded_docs or ()}
        tables = [t for t in TS.list_tables(store) if t["doc_id"] not in skip and not t.get("hidden")]
    except Exception:  # noqa: BLE001
        return out
    mine = set()
    for c in company or []:
        mine |= _name_tokens(c)
    avoid_toks = [x for x in ((_name_tokens(a) - mine) for a in avoid or []) if x]   # a parent that shares the company's name is no signal
    for t in sorted(tables, key=lambda x: (x["doc_id"], str(x.get("sheet") or ""), x["sql_name"])):
        try:
            cl = _classify(t["columns"])
            if cl is None or not 1 < int(t.get("row_count") or 0) <= MAX_PEOPLE_TABLE_ROWS:
                continue
            if any(_NEG_COL.search(_hwords(c.get("label") or c["name"])) for c in t["columns"]):
                continue
            doc = str(t.get("source") or t["doc_id"]).replace("\\", "/").rsplit("/", 1)[-1]
            local = fold(" ".join(str(x or "") for x in (t.get("sheet"), t.get("caption"))))
            ctx = fold(" ".join(str(x or "") for x in (t.get("sheet"), t.get("caption"), doc)))
            if _NEG.search(ctx) or any(a and a <= set(ctx.split()) for a in avoid_toks):
                continue
            if not (_CUE.search(local) or _DOC_CUE.search(fold(doc)) or cl["reports"]):
                continue
            rows = _read_people(store, t, cl, mine)
        except Exception:  # noqa: BLE001
            continue
        out.extend(rows)
        if len(out) >= MAX_TABLE_PEOPLE:
            break
    return out[:MAX_TABLE_PEOPLE]


def _read_people(store, t: Dict[str, Any], cl: Dict[str, Any], mine: set) -> List[Dict[str, Any]]:
    from ..tabular import service as TS
    cand: List[Dict[str, Any]] = []
    offset = 0
    while offset < 200:
        res = TS.read_rows(store, t["sql_name"], limit=200, offset=offset, cite=True)
        cols = res["columns"]
        for r in res["rows"]:
            vals = dict(zip(cols, r["values"]))
            if vals.get("_kind") not in (None, ""):
                continue
            cites = {c["column"]: c for c in r.get("citations") or []}
            cand.append({"vals": vals, "cites": cites})
        offset += len(res["rows"])
        if not res.get("has_more") or not res["rows"]:
            break
    names = [c for c in cand if str(c["vals"].get(cl["name"]) or "").strip()]
    if not names or sum(1 for c in names if looks_like_person(c["vals"].get(cl["name"]))) < 0.7 * len(names):
        return []
    # a title column of job titles: most roles read as a job (a column of departments is not a title)
    roles = [str(c["vals"].get(cl["role"]) or "") for c in names if str(c["vals"].get(cl["role"]) or "").strip()]
    if not roles or (cl["role_head"] in ("function", "funktion", "fonction") and not any(_JOB.search(x) for x in roles)):
        return []
    # cg239: a management list is mostly managers; a list of operators, engineers or RACI letters is the
    # payroll or a work list, never the people section's source
    if sum(1 for x in roles if _MANAGERIAL.search(x) or seniority(x) <= 1) < 0.5 * len(roles):
        return []
    out = []
    for c in names:
        v, ct = c["vals"], c["cites"]
        name = " ".join(str(v.get(cl["name"])).split())
        role = " ".join(str(v.get(cl["role"]) or "").split())
        if not looks_like_person(name) or not role or role.casefold() in ("vacant", "tbd", "tba", "n/a", "-", "open"):
            continue
        org = " ".join(str(v.get(cl["org"]) or "").split()) if cl["org"] else ""
        if org:
            ot = _name_tokens(org)
            if mine and ot and not (ot & mine):
                continue                              # this row's person is with another organisation
        if cl["name"] not in ct:
            continue
        used = [x for x in (cl["name"], cl["role"], cl["org"]) if x and x in ct]
        quote = " | ".join(str(ct[x].get("raw") if ct[x].get("raw") is not None else v.get(x)) for x in used)
        out.append({"name": name, "role": role, "org": org or None, "document": str(t.get("source") or t["doc_id"]).replace("\\", "/").rsplit("/", 1)[-1],
                    "doc_id": t["doc_id"], "where": ct[cl["name"]].get("cell"), "quote": quote})
    return out
