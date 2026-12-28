"""24 Dec - a client account's page, read from the account's own TRACKERS and plan. No model call.

An account project is kept in lists: the client's companies, the work won, the opportunities, the contacts, and a
yearly plan. Each is recognised by its column headings, never by a client's name, and gives answers in the shape
the fact sheet's own do (`account.ACCOUNT_TABLES`), every one with its cell. So the page is right with Reading off,
and with Reading on the lists still win over what a model quotes from a sentence.

  companies   a name column and two or more of industry / type / description / region / headquarters ...
  wins        an account name, an engagement or project, and fees: who we work with, and what was won
  opps        a company or opportunity with a status, next steps or timing; open ones only
  people      first and last name, or a name with a role, division or goal
  plan        "label | value" lines of the newest account plan: the lead, the target; its goals

WHICH FILE. Many copies of one tracker are kept, one a month. The newest is read: by the latest date in its rows,
else the document's date. Work won in years the newest list does not hold is taken from the next one.
WHOSE. A project also holds its companies' own files: customers, pipelines, payrolls. That a file mentions the
client says nothing ("Birch Health is a Larch company"). A list is the account's when its FILE NAME names the client,
when it stands in the account plan, or when enough of its companies are the client's; never when its file name names
one of the client's companies.
MONEY. A sum is shown only when every fee in it could be read, in one currency and at a known scale; else a count.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date
from typing import Any, Dict, Iterable, List, Optional, Tuple

MAX_ROWS = 3000
MAX_COMPANIES = 600
QUOTE = 220

_NAME = {"company", "company name", "companies", "portfolio company", "portfolio companies", "portco", "simple name",
         "account name", "account", "client", "client name"}
_ABOUT = {"industry", "type", "description", "region", "sector", "hq country", "hq city", "headquarters",
          "investment year", "offerings", "country", "company headquarters (full)", "fund", "ownership"}
_ENGAGED = {"engagement name", "engagement", "project", "project name", "project description"}
_FEES = {"fees", "fee", "revenue", "engagement revenue", "value", "contract value", "amount", "total fees"}
_STATUS = {"status", "stage", "opportunity stage", "progress"}
_NEXT = {"next steps", "next step", "follow up", "follow-up", "action"}
_UPDATE = {"progress update", "update", "notes", "comments", "latest update"}
_OWNER = {"owner", "lead", "responsible", "our lead", "opportunity owner", "account lead"}
_ROLE = {"role", "title", "job title", "position"}
_ORG = {"organisation", "organization", "company", "company name", "firm", "primary division", "division", "team"}
_YEARS = re.compile(r"(?i)\byear\b|\bclose date\b")
_FIRM = {"organisation", "organization", "company", "company name", "firm"}
# What a status says. A word that says nothing here ("", "Parked?") is "unknown": neither won nor open.
_IS_WON = re.compile(r"(?i)\bwon\b(?!['’]t)")
_REFUSED = re.compile(r"(?i)\bwon['’]t\b|\b(?:not|never|n['’]t|no|without)\b[^,;.]{0,20}\b(?:won|awarded|signed|contracted|delivered|completed?|finished)\b|\bwon by (?!us\b|our)|\b(?:rivals?|competitors?|others?) won\b|"
                      r"\bno (?:engagement|award|work|contract)\b|\b(?:another|a rival|rivals?|other|different) (?:firm|company|bidder|party|supplier|vendor|provider)\b")
_NOT_PAID = re.compile(r"(?i)\b(?:not|un)[ -]?(?:yet )?(?:been )?(?:paid|invoiced)\b")
_UNSURE = re.compile(r"(?i)\?|(?<!100)(?<!100 )%|\b(?:verbal\w*|likely|maybe|possibly|probably|hopefully|should|almost|nearly|half|partly|being (?:discussed|considered)|if)\b")
_CLAUSE = re.compile(r"[;,:.()/|]+|\s[-–—]+\s|\bthen\b")
_NOT_YET = re.compile(r"(?i)\b(?:not (?:yet )?(?:signed|closed)|not yet won|unsigned|to be|awaiting|awaits|pending|expect\w+)\b|\bopen\b.*\bnot won\b|\bnot won yet\b")
_LOST = re.compile(r"(?i)\b(?:lost|declined|rejected|abandoned|no[- ]?go|not (?:won|pursu\w+|interested|proceeding|selected|successful)|(?:did not|didn['’]t) win|unsuccessful|"
                   r"no longer|no decision|passed(?! (?:to|on))|dead|withdrawn|cancell?ed|on hold|inactive|dropped|disqualified|parked|paused|dormant|expired|"
                   r"went to|competitor)\b")
_STEP = re.compile(r"(?i)\b(?:proposal|introduction|intro|call|meeting|pitch|nda|rfp|draft)\b")      # a step done is not the work done
_WON = re.compile(r"(?i)\b(?:won|awarded|signed|contracted|delivered|in delivery|completed?|finished|paid|invoiced)\b")
_DECIDED = re.compile(r"(?i)\b(?:lost|declined|rejected|not (?:won|selected|successful)|unsuccessful|no[- ]?go|competitor)\b")
_SHUT = re.compile(r"(?i)\b(?:closed|done)\b")
_SALES = re.compile(r"(?i)\b(?:potential|qualif\w+|negotiat\w+|prospect\w*|pipeline|leads?|opportunity|identified|shortlist\w*|verbal\w*|explor\w+|"
                    r"discovery|submitted|quoted?|validat\w+|upcoming|early|conversation|warm|hot|cold)\b")
_UNDER_WAY = re.compile(r"(?i)\b(?:active|live|in progress|ongoing|on[- ]going|under ?way|started)\b")
_OPEN = re.compile(r"(?i)\b(?:open|new|active|live|in progress|ongoing|under ?way|pursuing|following up)\b")
# What a file or sheet name says a list is
_WINS_NAME = re.compile(r"(?i)\b(?:wins?|won|engagements?|bookings|closed deals)\b")
_HOPES_NAME = re.compile(r"(?i)\b(?:pipeline|forecasts?|opportunit(?:y|ies)|targets?|prospects?|proposals?|leads?|plan(?:ning|ned)?|budgets?|capex|estimates?|quotes?|quotations?|value creation|savings?|spend(?:ing)?|costs?)\b")
_NOT_THEIRS = re.compile(r"(?i)\b(?:targets?|prospects?|competitors?|competition|peers?|vendors?|suppliers?|add[- ]?ons?|bolt[- ]?ons?|customers?|patients?|"
                         r"payroll|staff|staffing|employees?|census|attendees?|invitees?)\b")
_CONTACTS_NAME = re.compile(r"(?i)\b(?:contacts?|relationships?|stakeholders?|people|org(?:ani[sz]ation)? charts?|plan(?:ning)?)\b")
_CHANCE = re.compile(r"(?i)\b(?:probability|likelihood|weighted|confidence|chance|win %|% win)\b")
_WHEN = re.compile(r"(?i)\byear\b|\bclosed? date\b|\bdate (?:won|closed|signed)\b|\b(?:won|signed|signature|award|start|booking) date\b|\bdate signed\b|^date$|^(?:won|signed|closed|started?)(?: on)?$")
_WON_ON = re.compile(r"(?i)\b(?:won|closed?|signed|signature|award|booking)\b")
_OTHER_YEAR = re.compile(r"(?i)\b(?:invest\w*|found\w*|acqui\w*|exit\w*|vintage|birth|expected|forecast|next|renewal|end)\b")
# words of a file name that are no company's, though a company may be called so
_PLAIN = frozenset("""a account accounts active all analysis and annual by capital client clients companies company contact contacts copy current data deal deals draft engagement
engagements external final for from history in internal list lists management master monthly new of old opportunities opportunity our overview partners people east west north south central pipeline plan planning portfolio
project projects relationship relationships report revenue review sales status summary target targets the to tracker trackers update updated value weekly win wins with work year""".split())
_FIRM_WORDS = frozenset("""capital partners partner group equity private holdings holding management advisors advisers investments investment investors ventures asset assets
fund funds global international growth company corporation corp inc llc lp llp ltd limited plc ag gmbh and &""".split())
_TOTAL = re.compile(r"(?i)^(?:(?:grand |sub-?)?totals?\b|all (?:accounts|companies|clients)$)|\btotal$")
_PORTFOLIO = re.compile(r"(?i)\bportfolio compan(?:y|ies)\b|\bport ?cos?\b")
_CURS = r"(?:[$£€]|usd|eur|gbp|cad|aud|chf)"
_SCALE = re.compile(rf"(?i)\bin {_CURS}? ?(?:thousands?|millions?|000s?|k|mm?)\b|{_CURS} ?(?:thousands?|millions?|['’]?000s?|mm?|mn|k)\b|['’]000s?\b|"
                    rf"\((?:{_CURS} ?)?(?:thousands?|millions?|000s?|k|mm?|mn)(?: ?{_CURS})?\)")
_MILLION = re.compile(r"(?i)million|(?<![a-z])mm?\b|(?<![a-z])mn\b")
_PLAN_NAME = re.compile(r"(?i)\baccount[ _-]*(?:management[ _-]*)?plan(?:ning)?\b")
_LEAD = re.compile(r"(?i)^(?:ad|account (?:director|lead|manager|partner|owner)|relationship (?:partner|lead)|client partner)$")
_GOAL_HEAD = re.compile(r"(?i)\baccount\b.*\b(?:goals?|bhags?|priorities|objectives)\b|\b(?:goals?|priorities|objectives) for the account\b")
_MONEY = re.compile(r"[$£€]\s?\d[\d,.]*\s?(?:[kKmMbB]n?|million|billion|thousand)?\b")
_OWNER_IN = re.compile(r"(?i)\b(?:responsible|owner|lead)(?: contact)?\s*:\s*([^\W\d_][\w'’-]+(?: [^\W\d_](?:\.|[\w'’-]+)){1,2})")


def _low(x: Any) -> str:
    return " ".join(str(x or "").split()).casefold().strip(" *:")


def _txt(x: Any, cap: int = 200) -> str:
    t = " ".join(str(x if x is not None else "").split())
    return t if len(t) <= cap else t[:cap - 1].rstrip() + "…"


def _key(name: Any) -> str:
    from .account import org_key
    return org_key(re.sub(r"\([^)]*\)", " ", str(name or "")).strip() or name)


def _words(name: Any) -> str:
    return " ".join(re.findall(r"[^\W_]+", re.sub(r"\([^)]*\)", " ", str(name or "")).casefold()))


def client_name(project: Any) -> str:
    """"Larch-Account" -> "Larch": the project's name without the words that say what it is."""
    t = re.sub(r"[_\-]+", " ", str(project or ""))
    t = re.sub(r"(?i)\b(?:key|client|strategic|master)?\s*accounts?\b|\baccount plan\b|\bproject\b", " ", t)
    return " ".join(t.split())


# ── what the project is ───────────────────────────────────────────────────────────────────

_PRODUCT = r"(?! +(?:accounts?|software|tools?|platforms?|systems?|services?|apps?|applications?|solutions?|vendors?|records?|teams?)\b)"
_SAYS_ACCOUNT = re.compile(r"(?i)\b(?:key|client|strategic|master|private equity|pe)[ -]+(?:(?!bank|user|current|saving)[\w&-]+ +){0,2}account\b" + _PRODUCT
                           + r"|\baccount (?:plan(?:ning)?|management)\b" + _PRODUCT)
# a piece of work on a company, whatever account it came through
_DEAL = re.compile(r"(?i)\b(?:diligence|carve[- ]?out|sell[- ]?side|buy[- ]?side|take[- ]?out|acquisition of|merger|divestiture)\b")
# "Diligence of a target for our key account Alder" is a piece of work, not the account
_FOR_ACCOUNT = re.compile(r"(?i)\b(?:for|with|at|by|of|to) (?:our|a|an|the|their|its|one of our)\b[^.;,]{0,40}$")
_NAME_ACCOUNT = re.compile(r"(?i)(?:^|[\s_\-])(?<!bank )(?<!user )(?<!trust )(?<!savings )(?<!saving )(?<!current )(?<!escrow )(?<!checking )account$")


def says_account(project: Any, about: Any) -> Optional[str]:
    """Why the person's own words say this project is a client account ("description" | "name"), or None."""
    t = str(about or "")
    for m in _SAYS_ACCOUNT.finditer(t):
        if not _FOR_ACCOUNT.search(t[:m.start()]) and not _DEAL.search(t[:m.start()]):
            return "description"
    return "name" if _NAME_ACCOUNT.search(str(project or "").strip()) else None


# ── the tables ────────────────────────────────────────────────────────────────────────────

def _heads(cols: List[Dict[str, Any]]) -> Dict[str, Tuple[str, Any]]:
    out: Dict[str, Tuple[str, Any]] = {}
    for c in cols:
        low = _low(c.get("label") or c["name"])
        out.setdefault(low, (c["name"], c.get("type")))
        plain = _low(re.sub(r"\([^)]*\)|\bin (?:us)?[$£€]?\s?\w+$|[$£€]\S*", " ", low))      # "Fees ($000)", "Fees in $k"
        if plain:
            out.setdefault(plain, (c["name"], c.get("type")))
    return out


def _pick(heads: Dict[str, Tuple[str, Any]], words: Iterable[str], *, text: bool = False) -> Optional[str]:
    """The column under one of `words` (a list: the first that is there; a set: the longest)."""
    hit = [w for w in words if w in heads and not (text and heads[w][1] in ("DATE", "INTEGER", "REAL"))]
    if not hit:
        return None
    return heads[hit[0] if isinstance(words, (list, tuple)) else max(hit, key=lambda w: (len(w), w))][0]


def role_of(cols: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """{role, columns ...} of a list of an account, by its headings; None for any other table."""
    heads = _heads(cols)
    low = {k: v[0] for k, v in heads.items()}
    name = _pick(heads, _NAME, text=True)
    eng, fees = _pick(heads, _ENGAGED, text=True), _pick(heads, _FEES)
    if name and eng and fees and name != eng:
        labels = [(c, _low(c.get("label") or c["name"])) for c in cols]
        dated = [(c["name"], lb) for c, lb in labels if (_YEARS.search(lb) or _WHEN.search(lb)) and not _OTHER_YEAR.search(lb)]
        year = next((n for n, lb in dated if _WON_ON.search(lb)), dated[0][0] if dated else None)
        when = _pick(heads, {"timeframe", "timing", "period"})
        return {"role": "wins", "name": name, "what": eng, "fees": fees, "year": year, "when": when, "status": _pick(heads, _STATUS),
                "cur": _pick(heads, {"currency", "ccy", "curr", "cur"}), "chance": any(_CHANCE.search(lb) for _c, lb in labels), "next": _pick(heads, _NEXT), "notes": _pick(heads, _UPDATE), "owner": _pick(heads, _OWNER)}
    status, nxt, upd = _pick(heads, _STATUS), _pick(heads, _NEXT), _pick(heads, _UPDATE)
    opp = _pick(heads, {"opportunity", "opportunity name"}, text=True)
    last = next((c["name"] for c in cols if c.get("type") == "DATE"), None)
    if (name or opp) and status and (nxt or upd or opp):
        return {"role": "opps", "name": opp or name, "company": name, "status": status, "next": nxt, "notes": upd,
                "owner": _pick(heads, _OWNER), "fees": fees, "last": last,
                "kind": _pick(heads, ["program sub-category", "program category", "service", "services", "category"])}
    first, sur = low.get("first name"), low.get("last name") or low.get("surname")
    role = _pick(heads, _ROLE)
    if first and sur:
        return {"role": "people", "first": first, "name": sur, "title": role, "org": _pick(heads, _ORG), "firm": _pick(heads, _FIRM),
                "owner": _pick(heads, _OWNER), "notes": upd, "last": last}
    person = low.get("name") or low.get("contact") or low.get("contact name")
    goal = next((n for lb, n in low.items() if re.search(r"\bgoals?\b", lb)), None)
    both = next((n for lb, n in low.items() if re.fullmatch(r"name\s*[/,&]\s*(?:role|title)", lb)), None)
    if both or (person and role and (goal or low.get("portfolio company coverage") or low.get("responsible")
                                     or _pick(heads, _ORG))):
        return {"role": "people", "name": both or person, "both": bool(both), "title": None if both else role,
                "org": _pick(heads, _ORG), "firm": _pick(heads, _FIRM), "goal": goal, "notes": low.get("portfolio company coverage") or upd,
                "stance": next((n for lb, n in low.items() if "buyer" in lb), None), "last": last}
    about = [low[w] for w in _ABOUT if w in low]
    if name and len(about) >= 2:
        return {"role": "companies", "name": name, "industry": low.get("industry") or low.get("sector"),
                "what": low.get("offerings") or low.get("description"), "exited": next(
                    (n for lb, n in low.items() if lb.startswith("exited")), None)}
    return None


_CUR = r"[$£€]|(?:USD|GBP|EUR|CAD|AUD|CHF|SEK|NOK|DKK)\b"
_SIGN = {"USD": "$", "GBP": "£", "EUR": "€"}


_FEE = re.compile(rf"(?i)\s*({_CUR})?\s*(\d{{1,3}}(?:,\d{{3}})+(?:\.\d+)?|\d+(?:\.\d{{1,2}})?|\d+\.\d+(?=\s*(?:m|b)))\s*(k|mm|mn|m|bn|million|thousand|billion)?\s*({_CUR})?\s*")


def _money(v: Any, raw: Any = None, unit: Any = None) -> Tuple[Optional[float], str]:
    """(amount, currency) of a fee cell; (None, "") when it cannot be read for certain: "1,2M" and "€1.200" mean
    different amounts in different countries. The cell's own currency, else its column's."""
    said = raw if raw is not None else v
    m = _FEE.fullmatch(str(said if said is not None else ""))
    cur = str((m and (m.group(1) or m.group(4))) or (unit if re.fullmatch(_CUR, str(unit or "")) else "")).upper()
    cur = _SIGN.get(cur, cur)
    if isinstance(v, (int, float)) and not isinstance(v, bool) and not isinstance(said, str):
        return float(v), cur
    if m:
        tail = (m.group(3) or " ")[0].lower()
        return float(m.group(2).replace(",", "")) * {"k": 1e3, "t": 1e3, "m": 1e6, "b": 1e9}.get(tail, 1.0), cur
    try:
        return float(str(said)), cur                     # a plain number as the file holds it: 200000.125
    except ValueError:
        return None, ""


def _total(ws: List[Dict[str, Any]]) -> Tuple[str, str]:
    """(the sum of these fees as shown, "") or ("", why there is none)."""
    if any(w["t"].get("scale_unsure") for w in ws):
        return "", "the list says its fees are in thousands or millions"
    if any(w["t"].get("cut") for w in ws):
        return "", "the list is too long to add up here"
    if any(w["unread"] for w in ws):
        return "", "not every fee could be read"
    if any(w["t"].get("undated") for w in ws):
        return "", "some rows have no date"
    paid = [w for w in ws if w["fees"] is not None]
    if len({w["cur"] for w in paid}) > 1:
        return "", "fees in more than one currency"
    total = sum(w["fees"] for w in paid)
    sym = paid[0]["cur"] if paid else ""
    return (short_money(total, sym if len(sym) < 2 else sym + " "), "") if total else ("", "")


def _state(status: str) -> str:
    """"won" | "open" | "lost" | "shut" (closed, no word on how) | "unknown", of a status as written. A refusal and
    a doubt are read before anything that sounds like a win; then clause by clause ("SOW signed, kickoff call booked")."""
    if _NOT_YET.search(status):
        return "open"
    if _LOST.search(status):
        return "lost"
    if _UNSURE.search(status):
        return "open"
    done = False
    for p in _CLAUSE.split(status):                # "Won, no contract yet", but "Completed diligence, no engagement"
        if p and _REFUSED.search(p):
            return "lost"
        # a step done ("Proposal completed", "NDA signed") is not the work done
        if p and _IS_WON.search(p):
            return "won"
        done = done or bool(p and _WON.search(p) and not _NOT_PAID.search(p) and not _STEP.search(p))
    if done:
        return "won"
    if _STEP.search(status) or _SALES.search(status):
        return "open"
    return "shut" if _SHUT.search(status) else "open" if _OPEN.search(status) else "unknown"


def short_money(v: float, sym: str = "") -> str:
    for size, tail in ((1e9, "bn"), (1e6, "M"), (1e3, "K")):
        if abs(v) >= size:
            t = f"{v / size:.1f}".rstrip("0").rstrip(".")
            return f"{sym}{t}{tail}"
    return f"{sym}{v:g}"


def _read(store, t: Dict[str, Any]) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """[(values, citations by column)] of a table's own rows (no totals, no section lines)."""
    from ..tabular import service as TS
    out, offset = [], 0
    while offset < MAX_ROWS:
        res = TS.read_rows(store, t["sql_name"], limit=200, offset=offset, cite=True)
        for r in res["rows"]:
            vals = dict(zip(res["columns"], r["values"]))
            if vals.get("_kind") in (None, ""):
                out.append((vals, {c["column"]: c for c in r.get("citations") or []}))
        if len(res["rows"]) < 200:
            break
        offset += 200
    return out


def _answer(t: Dict[str, Any], tid: str, fields: Dict[str, Any], vals, cites, cols: List[Optional[str]]) -> Dict[str, Any]:
    used = [c for c in cols if c and c in cites]
    ss = [cites[c].get("char_start") for c in used if cites[c].get("char_start") is not None]
    es = [cites[c].get("char_end") for c in used if cites[c].get("char_end") is not None]
    f = {k: v for k, v in fields.items() if v not in (None, "")}
    return {"id": tid, "fields": f, "value": f.get("name"), "doc_id": t["doc_id"], "document": t["document"],
            "where": re.sub(r"(\brow \d+), \w+$", r"\1", str(cites[used[0]].get("cell") or "")) or None if used else None,
            "quote": _txt(" | ".join(str(cites[c].get("raw") if cites[c].get("raw") is not None else vals.get(c)) for c in used), QUOTE),
            "start": min(ss) if ss else None, "end": max(es) if es else None, "from_table": True}


def _cell(v: Any) -> str:
    t = _txt(v)
    return "" if _low(t) in ("n/a", "na", "tbd", "none", "-", "#n/a") else t


# ── reading them ──────────────────────────────────────────────────────────────────────────

class _Companies:
    """The client's companies, and the one a tracker means: "Alder (Fund II)", "ALDER FOODS INC." and
    "Alder" are the listed Alder Foods when only one listed company starts so. A longer name than the listed one is
    the same company only by words that name none ("Alder Foods Holdings"): "Alder Marine" is not Alder."""
    _TAIL = re.compile(r"(?:group|holdings?|company|co|corp|corporation|inc|llc|ltd|limited|plc|lp|parent|the|and|international|global|us|usa|uk| )+")

    def __init__(self, names: Iterable[str]) -> None:
        self.by: Dict[str, str] = {}
        for n in names:
            self.by.setdefault(_key(n), n)

    def of(self, name: Any) -> Optional[str]:
        k = _key(name)
        if not k:
            return None
        if k in self.by:
            return self.by[k]
        w = _words(name)
        near = [n for n in self.by.values() if len(min(w, _words(n), key=len)) >= 5
                and (_words(n).startswith(w + " ") or (w.startswith(_words(n) + " ") and self._TAIL.fullmatch(w[len(_words(n)):])))]
        return near[0] if len(near) == 1 else None


def _iso(v: Any, today: str) -> str:
    t = str(v or "")[:10]
    return t if re.fullmatch(r"\d{4}-\d\d-\d\d", t) and t <= today else ""


def read(store, project: Any = "", today: Optional[date] = None) -> Dict[str, Any]:
    """{answers: {doc_id: [answer]}, facts: {question id: fact}, tiles: [tile], docs: [doc id, most useful first]}. Never raises: an account without trackers gives empty parts."""
    out: Dict[str, Any] = {"answers": {}, "facts": {}, "tiles": [], "docs": [], "order": [], }
    try:
        return _read_all(store, client_name(project), (today or date.today()).isoformat(), out)
    except Exception:  # noqa: BLE001 - the page is drawn without them
        import logging
        logging.getLogger(__name__).warning("account trackers were not read", exc_info=True)
        return out


def _doc_day(store, doc_id: str, today: str) -> str:
    """The day a list is as of. A stamp from the file is not one: every copy of an old list has a recent one."""
    from ..docdates import fold as DF
    d = DF.date_of(store, doc_id) or {}
    if d.get("day"):
        return _iso(d["day"], today) or ""
    m = d.get("to_month")
    if m is None:
        return ""
    iso = f"{int(m) // 12:04d}-{int(m) % 12 + 1:02d}-28"
    return iso if iso <= today else today


def _client_in_plan(store, client: str, body) -> str:
    """The client the account plans name ("Account | Larch") when no plan holds the project's name."""
    names: Dict[str, int] = {}
    for r in store.query("SELECT doc_id, source FROM document ORDER BY doc_id", ()):
        if not _PLAN_NAME.search(str(r["source"] or r["doc_id"]).replace("_", " ")):
            continue
        text = body(r["doc_id"])
        if len(client) >= 3 and client.casefold() in text.casefold():
            return client
        m = re.search(r"(?im)^(?:account|account name|client) \| ([^|\n]{3,60})$", text)
        if m and _cell(m.group(1)):
            names[_cell(m.group(1))] = names.get(_cell(m.group(1)), 0) + 1
    return max(names, key=lambda n: names[n]) if names else client


def _read_all(store, client: str, today: str, out: Dict[str, Any]) -> Dict[str, Any]:
    from ..tabular import service as TS
    tables: Dict[str, List[Dict[str, Any]]] = {"companies": [], "wins": [], "opps": [], "people": []}
    cat = TS.list_tables(store) if TS.supports_tables(store) else []
    text: Dict[str, str] = {}

    def body(doc_id: str) -> str:
        if doc_id not in text:
            text[doc_id] = str((store.get_document(doc_id) or {}).get("text") or "")
        return text[doc_id]
    client = _client_in_plan(store, client, body)
    def saying(name: str):
        return re.compile(r"(?i)(?<![a-z])" + re.escape(name) + r"(?![a-z])") if len(name) >= 3 or (len(name) == 2 and name.isupper()) else None
    says = saying(client)
    names = [w for i, w in enumerate(client.split(" ")) if i or w.casefold() != "the"]
    # the words that are the client's own: "Larch" of Larch Capital Partners, "Blue Larch" of Blue Larch Partners
    word = " ".join(names[:1 + next((i for i, w in enumerate(names[1:]) if w.casefold() in _FIRM_WORDS), len(names) - 1)])
    if says and word != client and (len(word) >= 3 or (len(word) == 2 and word.isupper())) and word.casefold() not in _PLAIN:      # files say "Larch", the project "Larch Capital Partners"
        says = saying(word)
    for t in cat:
        role = role_of(t.get("columns") or [])
        if role and not t.get("truncated"):
            d = str(t.get("source") or t["doc_id"]).replace("\\", "/").rsplit("/", 1)[-1]
            tables[role["role"]].append({**t, "map": role, "document": d, "cut": int(t.get("row_count") or 0) > MAX_ROWS})

    def called(t) -> str:
        """The file's and the sheet's name, as words."""
        return re.sub(r"[_\-.]+", " ", re.sub(r"\.[A-Za-z0-9]{2,5}$", "", t["document"])) + " | " + str(t.get("sheet") or "")

    def in_name(t) -> bool:
        return bool(says and says.search(t["document"].replace("_", " ")))

    def in_plan(t) -> bool:
        return bool(says and _PLAN_NAME.search(t["document"].replace("_", " ")) and says.search(body(t["doc_id"])))

    def portfolio(t) -> bool:
        """A list of the client's companies: the file names the client, or is called a portfolio list and mentions it."""
        if _NOT_THEIRS.search(called(t)):
            return False
        told = " ".join([called(t)] + [str(c.get("label") or "") for c in t["columns"]])
        return in_name(t) or bool(_PORTFOLIO.search(called(t)) and plain_name(t)) or bool(says and _PORTFOLIO.search(told) and says.search(body(t["doc_id"])))

    def plain_name(t) -> bool:
        """"Portfolio companies 2026": a name that names nobody."""
        name = _words(called(t).split(" | ")[0])
        return all(w in _PLAIN or not w.isalpha() for w in name.split())

    def after_dash(t) -> str:
        """The word after the client's name and a dash: "Larch - Birch revenue"."""
        m = re.search(r"(?:\s[-–—]\s+|\()([^\W\d_]{2,})", t["document"])
        w = m.group(1).casefold() if m and says and says.search(t["document"][:m.start()]) else ""
        return "" if w in _PLAIN else w

    def of_a_company(t, companies: Iterable[str], whole_only: bool = False) -> bool:
        """The file name names one of the client's companies, whole or by its first word: the file is that company's."""
        f, mine, dash = f" {_words(called(t))} ", set(_words(client).split()), after_dash(t)
        for w in map(_words, companies):
            first = w.split(" ")[0]
            short = "".join(x[0] for x in w.split(" ") if x)
            if (" " in w and len(w) >= 5 and f" {w} " in f) or (dash and dash in (first, short)) or (
                    not whole_only and len(first) >= 3 and first not in _PLAIN and first not in mine and f" {first} " in f):
                return True
        return False

    def load(t):
        if "rows" not in t:
            t["rows"] = _read(store, t)
            fee = next((c for c in t["columns"] if c["name"] == t["map"].get("fees")), None)
            told = _SCALE.search(str(fee.get("label") or "")) if fee and not fee.get("scale") else None
            if t["map"]["role"] == "wins" and told:
                t["times"] = 1e6 if _MILLION.search(told.group(0)) else 1e3
            elif t["map"]["role"] == "wins" and fee and not fee.get("scale") and t["rows"]:
                at = min((c.get("char_start") for c in t["rows"][0][1].values() if c.get("char_start") is not None), default=None)
                t["scale_unsure"] = at is not None and bool(_SCALE.search(body(t["doc_id"])[max(0, at - 400):at]))
            last = t["map"].get("last")
            t["day"] = max([_iso(v.get(last), today) for v, _c in t["rows"]] or [""]) if last else ""
            t["day"] = t["day"] or _doc_day(store, t["doc_id"], today)
        return t

    def put(a: Dict[str, Any]) -> None:
        out["answers"].setdefault(a["doc_id"], []).append(a)
        if a["doc_id"] not in out["docs"]:
            out["docs"].append(a["doc_id"])

    # 1. the companies: the newest whole list
    lists = [load(t) for t in tables["companies"] if portfolio(t) and int(t.get("row_count") or 0) >= 3]
    seen = {_cell(v.get(t["map"].get("company") or t["map"]["name"])) for t in tables["wins"] + tables["opps"] if in_name(t) for v, _c in load(t)["rows"]} - {""}
    share = {id(t): sum(1 for n in seen if _Companies(_cell(v.get(t["map"]["name"])) for v, _c in t["rows"]).of(n)) for t in lists} if len(lists) > 1 else {}
    if share:                                # the list the trackers' companies are in, not another list of companies
        lists = [t for t in lists if share[id(t)] >= 0.5 * max(share.values())]
    held = {id(t): [_cell(v.get(t["map"]["name"])) for v, _c in t["rows"]] for t in lists}
    lists = [t for t in lists if not of_a_company(t, (n for o in lists if o["doc_id"] != t["doc_id"] for n in held[id(o)]))]
    lists.sort(key=lambda t: (t["day"], len(t["rows"])), reverse=True)
    whole = max((len(t["rows"]) for t in lists), default=0)
    listed = next((t for t in lists if len(t["rows"]) >= 0.5 * whole), None)
    rows = listed["rows"] if listed else []
    m = listed["map"] if listed else {}
    book = _Companies(_cell(v.get(m["name"])) for v, _c in rows if _cell(v.get(m["name"])))

    def ours(t) -> bool:
        if _NOT_THEIRS.search(called(t)) or of_a_company(t, book.by.values(), whole_only=True):
            return False
        ns = [n for n in {_cell(v.get(t["map"].get("company") or t["map"]["name"])) for v, _c in load(t)["rows"]} if n]
        hit = sum(1 for n in ns if book.of(n) or (says and says.search(n)))      # work for the client itself counts
        if hit >= (2 if plain_name(t) and hit == len(ns) else 3) and hit >= 0.3 * len(ns):        # what the list holds says more than one word of its name
            return True
        # by its name alone: not when none of its companies is the client's, or a word of the name is a company's
        return (in_name(t) or in_plan(t)) and (hit > 0 or (not book.by and not after_dash(t))) and not of_a_company(t, book.by.values())

    # 2. the work won: the newest list, then other lists for years it does not hold
    years: Dict[str, List[Dict[str, Any]]] = {}
    more: Dict[str, List[str]] = {}
    won_lists = [(t, _won_rows(t, book, today, called(t))) for t in tables["wins"] if ours(t)]
    # a list that does not say its work was won (a company's own projects, invoices) never counts beside one that does
    if any(w["won"] for _t, ws in won_lists for w in ws):
        won_lists = [(t, [w for w in ws if w["won"]]) for t, ws in won_lists]
    won_lists.sort(key=lambda x: (max((w["year"] for w in x[1]), default=""), x[0]["day"], len(x[1])), reverse=True)
    newest = max((w["year"] for _t, ws in won_lists for w in ws), default="")
    for _t, ws in won_lists:
        for y in {w["year"] for w in ws}:
            mine, have = [w for w in ws if w["year"] == y], years.get(y)
            if not have:
                years[y] = mine
            elif not _copies(mine, have):
                if {_key(w["company"]) for w in have} & {_key(w["company"]) for w in mine}:
                    more.setdefault(y, []).append(_t["document"])      # reworded copy or other work? not added, and said so
                else:
                    years[y] = have + mine                   # two lists of different companies: both count
            elif y < newest and len(mine) >= 2 * len(have):
                years[y] = mine                              # the newer list kept only a few late rows of that year
            elif not all(any(_same_job(w, h) for h in have) for w in mine):
                more.setdefault(y, []).append(_t["document"])
    wins = [w for y in sorted(years, reverse=True) for w in years[y]]
    by: Dict[str, List[Dict[str, Any]]] = {}
    for w in wins:
        by.setdefault(_key(w["company"]), []).append(w)
    recent = {newest, str(int(newest) - 1)} if newest else set()
    size = {k: (max(w["year"] for w in ws), sum(w["fees"] or 0 for w in ws)) for k, ws in by.items()}
    for k in sorted(by, key=lambda k: size[k], reverse=True):
        ws = sorted(by[k], key=lambda w: (w["year"], w["fees"] or 0), reverse=True)
        top, total = ws[0], _total(ws)[0]
        sure = all(w["won"] for w in ws)
        work = (f"{len(ws)} engagement{'s' if len(ws) != 1 else ''}" + (f", {total}" if total else "")
                + f" since {min(w['year'] for w in ws)}. Latest: {top['what'] or 'not named'} ({top['year']})") if sure else f"In a list of work: {top['what'] or 'not named'} ({top['year']})"
        put(_answer(top["t"], "acct_companies", {
            "name": top["company"], **({"working_with": "yes" if top["year"] in recent else "past"} if sure else {}), "work": work},
            top["v"], top["c"], [top["t"]["map"]["name"], top["t"]["map"]["what"], top["t"]["map"]["fees"]]))
    n_listed = 0
    for v, c in rows[:MAX_COMPANIES]:
        n = _cell(v.get(m["name"]))
        if not n or (m.get("exited") and _low(v.get(m["exited"])) in ("yes", "y", "true") and _key(n) not in by):
            continue
        n_listed += 1
        what = ", ".join(x for x in dict.fromkeys([_cell(v.get(m.get("industry"))), _cell(v.get(m.get("what")))]) if x)
        put(_answer(listed, "acct_companies", {"name": n, "what_it_is": what}, v, c, [m["name"], m.get("industry"), m.get("what")]))

    # 3. the plan, then the newest opportunity list
    plan = _plan(store, client, says, body, today)
    n_plan = 0
    if plan:
        for a in _plan_opps(plan, book):
            put(a)
            n_plan += 1
        _plan_facts(plan, client, out)
        if plan["doc_id"] not in out["docs"]:
            out["docs"].insert(0, plan["doc_id"])
    lists = sorted((t for t in tables["opps"] if ours(t)), key=lambda t: (t["day"], len(t["rows"])), reverse=True)[:1]
    # a list of work with a status holds open ones too: they are added to the tracker's, never put in its place
    work = sorted((t for t in tables["wins"] if t["map"].get("status") and ours(t)), key=lambda t: (t["day"], len(t["rows"])), reverse=True)[:1]
    lists += [{**t, "map": {**t["map"], "company": t["map"]["name"], "name": t["map"]["what"]}} for t in work if _sales(t)]
    planned = [(_key(a["fields"].get("company")), _topic(a["fields"]["name"], a["fields"].get("company")))
               for a in out["answers"].get(plan["doc_id"], []) if a["id"] == "acct_opps"] if plan else []
    n_open, n_unsaid, as_of = 0, 0, ""
    for t in lists:
        mp, taken = t["map"], []
        for v, c in t["rows"]:
            n, st = _cell(v.get(mp["name"])), _cell(v.get(mp["status"]))
            if not n or _TOTAL.search(n):
                continue
            state = "won" if t["map"]["role"] == "wins" and _WINS_NAME.search(called(t)) and _under_way(v, mp) else _state(st)
            n_unsaid += state == "unknown"
            if state != "open":
                continue
            co = (book.of(v.get(mp["company"])) if mp.get("company") else None) or _cell(v.get(mp.get("company")))
            steps, kind = _cell(v.get(mp.get("next"))), _cell(v.get(mp.get("kind")))
            own = _cell(v.get(mp.get("owner"))) or next(iter(_OWNER_IN.findall(steps)), "")
            about = _topic(f"{n} {kind}", co)
            if any(k == _key(co) and _same_topic(about, p) for k, p in planned):
                continue                                     # the plan, or the tracker, already lists it
            taken.append((_key(co), about))
            put(_answer(t, "acct_opps", {
                "name": (f"{n}: {kind}" if kind and kind.casefold() not in n.casefold() else n), "company": co,
                "owner": own, "stage": st, "notes": _cell(v.get(mp.get("notes"))), "next_step": steps},
                v, c, [mp["name"], mp["status"], mp.get("next")]))
            n_open += 1
        planned += taken
        as_of = as_of or t["day"]

    # 4. people: every list that is the account's, newest first
    whose = str((out["facts"].get("account_name") or {}).get("value") or client)
    contacts = [load(t) for t in tables["people"] if (in_name(t) or in_plan(t)) and not _NOT_THEIRS.search(called(t))
                and (t["map"].get("firm") or _CONTACTS_NAME.search(called(t))) and not of_a_company(t, book.by.values())]
    for t in sorted(contacts, key=lambda t: t["day"], reverse=True):
        mp = t["map"]
        for v, c in t["rows"]:
            n = " ".join(x for x in (_cell(v.get(mp.get("first"))), _cell(v.get(mp["name"]))) if x)
            role = _cell(v.get(mp.get("title")))
            if mp.get("both"):
                n, _s, role = (x.strip() for x in n.partition(","))
            if not re.fullmatch(r"[^\W\d_][\w.'’\- ]{2,60}", n) or len(n.split()) < 2:
                continue
            known = "; ".join(x for x in (_cell(v.get(mp.get("stance"))) and "Buyer: " + _cell(v.get(mp.get("stance"))),
                                          _cell(v.get(mp.get("goal"))) and "Goal: " + _cell(v.get(mp.get("goal"))),
                                          _cell(v.get(mp.get("notes")))) if x)
            org = _cell(v.get(mp.get("org"))) if mp.get("org") != mp.get("firm") else ""      # the firm has its own cell
            old = f"{t['day'][:4]} list" if t["day"] and int(t["day"][:4]) < int(today[:4]) - 1 else ""
            put(_answer(t, "acct_people", {"name": n, "role": ", ".join(x for x in (role, org) if x) + (f" ({old})" if old else ""), "known": known,
                                           "organisation": _cell(v.get(mp.get("firm"))) or whose, "our_contact": _cell(v.get(mp.get("owner")))},
                        v, c, [mp.get("first"), mp["name"], mp.get("title"), mp.get("goal")]))

    # 5. the headline numbers
    tiles = out["tiles"]
    if newest:
        ws = [w for w in wins if w["year"] == newest]
        (total, why), top = _total(ws), ws[0]
        a = _answer(top["t"], "won", {}, top["v"], top["c"], [top["t"]["map"]["fees"]])
        n_co = len({_key(w["company"]) for w in ws})
        sure = all(w["won"] for w in ws)
        many = f"{len(ws)} {'engagement' if sure else 'line'}{'s' if len(ws) != 1 else ''}"
        cos = f"{n_co} compan{'ies' if n_co != 1 else 'y'}"
        docs = " and ".join(dict.fromkeys(w["t"]["document"] for w in ws))
        tiles.append(_tile("won", (f"Won in {newest}" if sure else f"Work listed for {newest}"), total or many, a, (f"{many}, {cos}" if total else cos + (f"; {why}" if why else "")) + (
                               f"; {more[newest][0]} lists others, not added" if more.get(newest) else ""),
                           quote=f"The sum of {len(ws)} rows for {newest} in {docs}, column Fees." if total else f"{len(ws)} rows for {newest} in {docs}."))
    if n_plan or n_open:
        tiles.append({"key": "opps", "label": "Open opportunities", "fact": None, "value": str(n_plan + n_open), "goto": "opportunities",
                      "detail": ", ".join(x for x in (f"{n_plan} in the plan" if n_plan else "", f"{n_open} in the tracker" + _aged(as_of, today) if n_open else "",
                                                 f"{n_unsaid} more with no clear status" if n_unsaid else "") if x)})
    if n_listed or by:
        did = [k for k in by if all(w["won"] for w in by[k])]
        n_now = sum(1 for k in did if size[k][0] in recent)
        tiles.append({"key": "companies", "label": "Portfolio companies" if n_listed else "Companies we worked with" if did else "Companies in the lists", "fact": None, "value": str(n_listed or len(by)),
                      "goto": "companies", "detail": f"{n_now} worked with since {min(recent)}" if did else ""})
    return out


def _aged(day: str, today: str) -> str:
    """" (last updated May 2025)" for a list nobody has touched for half a year."""
    if not day or (date.fromisoformat(today) - date.fromisoformat(day)).days < 183:
        return ""
    return f" (last updated {date.fromisoformat(day):%b %Y})"


_YEAR = re.compile(r"(?i)(?:\b|(?<=fy)|(?<=fy ))((?:19|20)\d\d)\b|\bfy\s?['’]?(\d\d)\b")


def _year(v: Dict[str, Any], mp: Dict[str, Any], day: str = "") -> str:
    """The year a row states itself; the file's own date says nothing of its rows."""
    t = str(v.get(mp["year"]) or "").strip() if mp.get("year") else ""
    y = _YEAR.search(t)
    if y:
        return y.group(1) or "20" + y.group(2)
    m = re.fullmatch(r"\d{1,2}[/.\-]\d{1,2}[/.\-](\d\d)", t)
    return "20" + m.group(1) if m else ""


def _sales(t: Dict[str, Any]) -> bool:
    """Is this list of work one of deals (won, lost, proposal), rather than of work under way?"""
    st = t["map"].get("status")
    words = [_cell(v.get(st)) for v, _c in t["rows"]] if st else []
    return any(_IS_WON.search(w) or _REFUSED.search(w) or _NOT_YET.search(w) or _STEP.search(w) or _SALES.search(w) or _DECIDED.search(w) for w in words)


def _under_way(v: Dict[str, Any], mp: Dict[str, Any]) -> bool:
    """Work that has begun, by its status: in a list of engagements that is work won, never an opportunity."""
    st = _cell(v.get(mp.get("status")))
    return _state(st) == "open" and bool(_UNDER_WAY.search(st)) and not any(r.search(st) for r in (_NOT_YET, _STEP, _SALES, _UNSURE))


def _won_rows(t: Dict[str, Any], book: _Companies, today: str, called: str) -> List[Dict[str, Any]]:
    """The rows of a list that are work won, up to today. Won is what a row's status says, or, where rows have
    none, what the list is called ("win tracker", "engagements"); a chance of winning is not a win."""
    mp, out = t["map"], []
    wins_list = not _HOPES_NAME.search(called) and not mp.get("chance")
    sure = bool(_WINS_NAME.search(called))
    if not mp.get("year") or not (wins_list or mp.get("status")):
        return out
    sales = _sales(t)
    fee_col = next((c for c in t["columns"] if c["name"] == mp["fees"]), {})
    for v, c in t["rows"]:
        n, cell = _cell(v.get(mp["name"])), v.get(mp["fees"])
        if not n or _TOTAL.search(n):
            continue
        state = _state(_cell(v.get(mp["status"]))) if mp.get("status") else "won"
        if not (state == "won" or (wins_list and not sales and state != "lost") or (sure and wins_list and _under_way(v, mp))):
            continue
        y, day = _year(v, mp), str(v.get(mp["year"]) or "")[:10]
        if not y:
            t["undated"] = t.get("undated", 0) + 1
            continue
        if y > today[:4] or (re.fullmatch(r"\d{4}-\d\d-\d\d", day) and day > today):
            continue
        fee, cur = _money(cell, None if fee_col.get("scale") else (c.get(mp["fees"]) or {}).get("raw"),
                          _cell(v.get(mp["cur"])) if mp.get("cur") else fee_col.get("unit"))
        out.append({"company": book.of(n) or n, "what": _cell(v.get(mp["what"])), "year": y,
                    "fees": fee * t.get("times", 1.0) if fee is not None else None, "cur": cur,
                    "unread": fee is None and bool(_cell(cell)), "won": sure or (sales and state == "won"), "t": t, "v": v, "c": c})
    return out


def _same_job(a: Dict[str, Any], b: Dict[str, Any], renamed: bool = True) -> bool:
    """One piece of work in two copies of a list: two of company, work and fee are the same."""
    work = bool(a["what"]) and _words(a["what"]) == _words(b["what"])
    fee = a["fees"] is not None and a["fees"] == b["fees"]
    same = _key(a["company"]) == _key(b["company"])
    return (same and (work or fee)) or (renamed and work and fee)


def _copies(mine, have) -> bool:
    """Is one list a copy of the other? A job they share says so; one that only looks alike at another company
    (a renamed one) says so when every job does."""
    return any(_same_job(w, h, renamed=False) for w in mine for h in have) or all(any(_same_job(w, h) for h in have) for w in mine)


def _same_topic(a: frozenset, b: frozenset) -> bool:
    """The same words, or all of a shorter name's two or more."""
    small, big = sorted((a, b), key=len)
    return bool(small) and (a == b or (len(small) >= 2 and small <= big))


def _topic(name: Any, company: Any) -> frozenset:
    """The words an opportunity is about, without its company's."""
    own = set(_words(company).split())
    return frozenset(w for w in _words(name).split() if len(w) >= 3 and w not in own and w not in ("and", "the", "for"))


def _tile(key: str, label: str, value: str, a: Dict[str, Any], detail: str = "", quote: str = "") -> Dict[str, Any]:
    fid = "f_" + hashlib.sha1(f"{a['doc_id']}|{key}|{value}".encode()).hexdigest()[:10]
    return {"key": key, "label": label, "pending": False, "detail": detail, "fact": {
        "id": fid, "slot": f"acct_tile|{key}", "value": value,
        "source": {"document": a["document"], "doc_id": a["doc_id"], "where": a.get("where"),
                   "quote": quote or a.get("quote") or "", "char_start": a.get("start"), "char_end": a.get("end")}}}


# ── the account plan ──────────────────────────────────────────────────────────────────────

def _plan(store, client: str, says, body, today: str) -> Optional[Dict[str, Any]]:
    """The newest account plan that names the client (the year in its name first, then its date)."""
    best = None
    for r in store.query("SELECT doc_id, source FROM document ORDER BY doc_id", ()):
        name = str(r["source"] or r["doc_id"]).replace("\\", "/").rsplit("/", 1)[-1]
        if not _PLAN_NAME.search(name.replace("_", " ")):
            continue
        text = body(r["doc_id"])
        if says and not says.search(name.replace("_", " ")) and not says.search(text):
            continue
        years = [y for y in re.findall(r"(?<!\d)20\d\d(?!\d)", name)]
        got = (max(years, default=""), _doc_day(store, r["doc_id"], today), r["doc_id"])
        if best is None or got > best[0]:
            best = (got, {"doc_id": r["doc_id"], "document": name, "text": text, "year": max(years, default="")})
    return best[1] if best else None


def _lines(text: str) -> List[Tuple[int, str]]:
    out, at = [], 0
    for ln in text.split("\n"):
        out.append((at, ln))
        at += len(ln) + 1
    return out


def _from_line(plan: Dict[str, Any], tid: str, at: int, ln: str, fields=None, value: Any = None) -> Dict[str, Any]:
    return {"id": tid, "fields": fields or {}, "value": value, "doc_id": plan["doc_id"], "document": plan["document"], "where": None,
            "quote": _txt(ln, QUOTE), "start": at, "end": at + len(ln), "from_table": bool(fields)}


def _plan_opps(plan: Dict[str, Any], book: _Companies) -> List[Dict[str, Any]]:
    """The rows under a heading line "Opportunity | Services | ... | Timing" of the plan."""
    out: List[Dict[str, Any]] = []
    head: List[str] = []
    for at, ln in _lines(plan["text"]):
        cells = [c.strip() for c in ln.split(" | ")] if " | " in ln else []
        if not cells:
            head = []
            continue
        low = [_low(c) for c in cells]
        if low[0] in ("opportunity", "opportunities", "pursuit") and len(cells) >= 3:
            head = low
            continue
        if not head or len(cells) < 2 or low[0].startswith("total") or not cells[0]:
            continue
        row = dict(zip(head, cells))
        what = _cell(next((row[h] for h in head[1:] if h.startswith(("service", "description", "scope", "work"))), ""))
        amount = next((row[h] for h in head if h in row and _MONEY.search(row[h])), "")
        when = _cell(next((row[h] for h in head if h in ("timing", "when", "quarter", "date") and h in row), ""))
        buyer = _cell(next((row[h] for h in head if h.startswith(("buying", "buyer", "sponsor")) and h in row), ""))
        first = cells[0]
        generic = bool(re.search(r"(?i)\btbd\b", first))
        out.append(_from_line(plan, "acct_opps", at, ln, {
            "name": what or first, "company": "" if generic else (book.of(first) or first),
            "stage": "In the plan" + (f", {when}" if when else ""),
            "notes": "; ".join(x for x in (_txt(amount, 60), f"buyer: {buyer}" if buyer else "", first if generic else "") if x)}))
    return [{**a, "fields": {k: v for k, v in a["fields"].items() if v}} for a in out]


def _fact(a: Dict[str, Any], value: str) -> Dict[str, Any]:
    from .factsheet import fid
    a = {**a, "value": value, "fields": {}}
    return {**a, "fid": fid(a["doc_id"], a)}


def _plan_facts(plan: Dict[str, Any], client: str, out: Dict[str, Any]) -> None:
    facts, goals, leads = out["facts"], [], []
    lines = _lines(plan["text"])
    for i, (at, ln) in enumerate(lines):
        cells = [c.strip() for c in ln.split(" | ")] if " | " in ln else []
        if len(cells) == 2 and _cell(cells[1]):
            k, v = _low(cells[0]), _cell(cells[1])
            if k in ("account", "account name", "client") and "account_name" not in facts:
                facts["account_name"] = _fact(_from_line(plan, "account_name", at, ln), v)
            elif k in ("segment", "industry", "sector", "type") and "account_what" not in facts:
                facts["account_what"] = _fact(_from_line(plan, "account_what", at, ln), v)
            elif _LEAD.match(k):
                leads.append({**_fact(_from_line(plan, "our_leads", at, ln), v), "name": v, "role": cells[0]})
            elif "target" in k and _MONEY.search(v) and not any(t["key"] == "target" for t in out["tiles"]):
                amount = _MONEY.search(v).group(0)
                rest = v.replace(amount, "", 1).strip(" ()")
                out["tiles"].insert(0, _tile("target", cells[0], amount, _from_line(plan, "target", at, ln), rest))
        elif not goals and len(ln) <= 90 and _GOAL_HEAD.search(ln):
            run = []
            for at2, l2 in lines[i + 1:i + 9]:
                if len(l2.strip()) < 50 or " | " in l2 or l2.rstrip().endswith("?"):
                    break
                run.append(_fact(_from_line(plan, "goals", at2, l2), _txt(l2, 260)))
            goals = run if len(run) >= 2 else []
    if "account_name" not in facts and client and (facts or goals or leads or plan["year"] or out["docs"]):
        at = plan["text"].casefold().find(client.casefold())
        if at >= 0:
            named = plan["text"][at:at + len(client)]
            facts["account_name"] = {**_fact(_from_line(plan, "account_name", at, named), named), "guess": True}
    if plan["year"]:
        facts["plan_period"] = _fact(_from_line(plan, "plan_period", 0, plan["document"]), plan["year"])
    if goals:
        facts["goals"] = {"items": goals}
    if leads:
        facts["our_leads"] = {"items": leads}
