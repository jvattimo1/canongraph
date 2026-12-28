"""cg242 item 4 - a reader for QUESTION-AND-ANSWER documents: an answered request list, a questions log,
a questionnaire (a sheet or a Word / PDF table of requests and the company's written responses).

A table is question-and-answer when it has a REQUEST column (request, question, information requested,
item ...) AND a RESPONSE column (response, answer, comment, management response ...), the closed header lists
below (English, German, French), plus evidence that it is a request list rather than any two-column table:
a reference number, a status, a date or a category column, or a name, sheet or title that says request list,
due diligence, questionnaire, Q&A or questions log. Each ANSWERED row is one pair, cited to its response cell;
a row whose response is blank or only says not applicable / see attached / to follow / pending / provided
separately is skipped and counted.

The ordinary tables it must NOT fire on (tested one by one): a contract register (counterparty + term), a risk
register (likelihood, impact, mitigation), an issues or actions log (action + owner + status, a comment column
only), a test-case list (steps, expected result), the FAQ of a vendor's product brochure (question + answer and
nothing that makes it a request list), a customer survey (a numeric response column), any table whose response
column is mostly numbers.

The pairs are what the fact-sheet questions are asked OVER: the request is the question as context, the
response is the company's own statement (the prompt says so), and an answer's quote must be found in the
RESPONSE cell it cites - a request that names a system is no evidence that the company uses it.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

MIN_ANSWERED = 5            # fewer answered pairs than this: not a request list worth reading as one
MIN_REQUEST_CHARS = 12      # the median request is at least this long (a request is a sentence, not a code)
RESPONSE_TEXT_SHARE = 0.6   # at least this share of the filled response cells are words
POINTER_MAX = 70            # a response of at most this many characters that only points elsewhere is skipped
ROW_LIMIT = 2000            # a request list is not a ledger
LABEL = "RESPONSE:"
REQ_LABEL = "REQUEST:"


def _fold(s: Any) -> str:
    t = unicodedata.normalize("NFKD", str(s or "").casefold())
    return "".join(c for c in t if not unicodedata.combining(c))


def _words(s: Any) -> List[str]:
    return re.findall(r"[a-z0-9#]+", _fold(s))


# ── the closed header lists ─────────────────────────────────────────────────────────────────

_REQ_STRONG = ("request", "requests", "requested", "question", "questions", "query", "queries", "information requested",
               "information request", "requested information", "request description", "description of request",
               "anfrage", "anforderung", "anforderungen", "angeforderte information", "angeforderte informationen",
               "frage", "fragen", "informationsanfrage", "demande", "demandes", "information demandee",
               "informations demandees", "question posee")
_REQ_WEAK = ("item", "items", "description", "point", "points", "topic description", "dd item", "gegenstand", "objet")
_RESP_STRONG = ("response", "responses", "answer", "answers", "reply", "replies", "management response",
                "company response", "management responses", "management answer", "seller response", "target response",
                "vendor response", "antwort", "antworten", "rueckmeldung", "ruckmeldung", "stellungnahme",
                "antwort des managements", "reponse", "reponses", "reponse de la direction", "reponse de la societe")
_RESP_WEAK = ("comment", "comments", "remarks", "remark", "management comment", "management comments", "kommentar",
              "kommentare", "bemerkung", "bemerkungen", "commentaire", "commentaires", "notes", "note")
# a header that names a property OF the request or response, not the text itself
_META = {"id", "no", "nr", "num", "number", "ref", "reference", "date", "by", "owner", "status", "priority", "type",
         "category", "section", "topic", "area", "sent", "received", "due", "count", "answered", "raised", "time",
         "datum", "von", "bearbeiter", "kategorie", "numero", "par", "#"}
_REF_HEADS = ("ref", "reference", "no", "nr", "number", "id", "#", "request no", "request id", "question no", "item no",
              "nummer", "numero", "req id")
_STATUS_HEADS = ("status", "state", "answered", "open closed", "zustand", "statut", "priority", "prioritat", "priorite",
                 "date", "datum", "answered on", "response date", "date requested", "date received")
_CAT_HEADS = ("category", "topic", "section", "area", "workstream", "theme", "kategorie", "bereich", "categorie",
              "domain", "sheet")
# a table with any of these is another kind of list, whatever else it has
_BLOCK_HARD = ("expected result", "expected results", "test case", "test cases", "test step", "steps", "likelihood",
               "mitigation", "counterparty", "contract term", "termination", "expiry date", "severity", "pass fail",
               "schweregrad", "eintrittswahrscheinlichkeit")
_BLOCK_NAME = re.compile(r"(?i)(?<![^\W_])(?:faq|faqs|frequently asked|brochure|data ?sheet|product sheet|customer survey|"
                         r"satisfaction survey|survey results?|nps|poll|feedback form|quiz|risk register|issue log|"
                         r"issues log|action log|actions log|test cases?|raid log)(?![^\W_])")
_CUE_NAME = re.compile(r"(?i)(?<![^\W_])(?:request list|information request|data request|document request|requests?|due diligence|"
                       r"\bdd\b|questionnaire|q ?& ?a|questions? log|question list|irl|drl|anfrageliste|fragenkatalog|"
                       r"fragebogen|liste de demandes|questionnaire)(?![^\W_])")

_NA = re.compile(r"(?i)^\W*(?:n/?a|na|not applicable|not relevant|tbd|tbc|to be determined|to be confirmed|-+|\.+|"
                 r"nicht zutreffend|entfaellt|entfällt|keine angabe|non applicable|sans objet|n\.a\.)\W*$")
# only a response that does nothing but point elsewhere or promise one is skipped; "Pending migration of the ERP" and
# "Open source stack: Linux" are answers
_PENDING = re.compile(r"(?i)^\W*(?:pending(?: response| answer| input| confirmation)?|to follow|will follow|to be followed|"
                      r"provided separately|will be provided(?: separately| later)?|to be provided(?: separately| later)?|"
                      r"to be supplied|being prepared|in preparation|awaiting(?: response| input| confirmation)?|"
                      r"ausstehend|folgt|wird nachgereicht|en attente|a suivre|à suivre|sera fourni)\W*(?:\([^)]{0,40}\))?\W*$")
_SEE = re.compile(r"(?i)^\W*(?:see|refer to|please see|as per|cf\.?|siehe|voir|cf)\b[^.\n:;,]{0,40}"
                  r"(?:attach\w*|appendix|annex\w*|enclos\w*|anlage|piece jointe|pièce jointe|data ?room|folder|"
                  r"separate(?:ly)?|file|document|tab|sheet|above|below)\b[^.\n:;,]{0,40}$")


# cg245: a response that only points to a data-room index ("see folder 4.2.1", "Refer to VDR 3.1.4", "Uploaded") is a
# pointer too; the dots of an index number kept it out of `_SEE`, and a list answered only so took a key document's
# place and its calls. A pointer followed by words of its own ("See 2.1: hosted at ...") stays an answer.
_IDX = r"(?:#\s*)?\d+(?:\.\d+)*[a-z]?"
_PLACE = (r"(?:the\s+)?(?:vdr|virtual data ?room|data ?room|dataroom|folder|ordner|dossier|index|section|abschnitt|document|"
          r"dokument|doc|file|datei|fichier|tab|sheet|appendix|annex|anlage|annexe|item|ref\.?|reference|q&a|qa)")
_POINTER = re.compile(
    r"(?i)^\W*(?:(?:please\s+)?(?:see|refer\s+to|as\s+per|cf\.?|siehe|voir|vgl\.?)\s+(?:" + _PLACE + r"\s*)?" + _IDX +
    r"(?:\s*(?:and|,|&|/|und|et)\s*" + _IDX + r")*"
    r"|(?:please\s+)?(?:see|refer\s+to|siehe|voir)\s+" + _PLACE +
    r"|(?:provided|uploaded|available|filed|saved|placed|posted)(?:\s+(?:in|to|on|into)\s+" + _PLACE + r"(?:\s+" + _IDX + r")?)?"
    r"|(?:vdr|data ?room|folder|ordner|dossier)\s+" + _IDX + r")\W*$")


def _norm_head(h: Any) -> str:
    return " ".join(_words(re.sub(r"[/&()\[\]:,;|]+", " ", str(h or ""))))


def _alts(h: Any) -> List[str]:
    """The header read as its alternatives ("Request / Question" is two)."""
    s = _fold(h)
    parts = [p for p in re.split(r"[/&|]|\bor\b|\bund\b|\bet\b|\bou\b", s) if p.strip()]
    return [_norm_head(p) for p in (parts or [s])]


def _is(h: Any, strong: Tuple[str, ...], weak: Tuple[str, ...] = ()) -> Optional[str]:
    """'strong' | 'weak' | None: does a header name the text column of this kind (not a property of it)?"""
    for a in _alts(h):
        ws = a.split()
        if not ws or (len(ws) > 1 and set(ws) & _META and a not in strong and a not in weak):
            continue
        if a in strong or (len(ws) <= 4 and any(a == s or a.endswith(" " + s) or a.startswith(s + " ") for s in strong)
                           and not (set(ws) & _META)):
            return "strong"
        if a in weak or (len(ws) <= 3 and any(a == s or a.endswith(" " + s) or a.startswith(s + " ") for s in weak)
                         and not (set(ws) & _META)):
            return "weak"
    return None


def _has(heads: List[str], vocab: Tuple[str, ...]) -> bool:
    for h in heads:
        for a in _alts(h):
            if a in vocab or any(a.endswith(" " + v) or a.startswith(v + " ") for v in vocab):
                return True
    return False


# ── one table ────────────────────────────────────────────────────────────────────────────────

def classify(t: Dict[str, Any], doc_name: str = "") -> Optional[Dict[str, Any]]:
    """{request, response, ref?, category?, status?} (column names) when the catalog table's headers read as a
    request list with responses, else None. Only the headers and the names are looked at here."""
    cols = [c for c in (t.get("columns") or []) if c.get("name") not in ("_row", "_kind")]
    if len(cols) < 2:
        return None
    labels = [str(c.get("label") or c["name"]) for c in cols]
    req = [(i, _is(l, _REQ_STRONG, _REQ_WEAK)) for i, l in enumerate(labels)]
    resp = [(i, _is(l, _RESP_STRONG, _RESP_WEAK)) for i, l in enumerate(labels)]
    around = " ".join(str(x or "") for x in (doc_name, t.get("sheet"), t.get("title"), t.get("caption")))
    if _BLOCK_NAME.search(around) or _has(labels, _BLOCK_HARD):
        return None
    rs = next((i for i, k in req if k == "strong"), None)
    rw = next((i for i, k in req if k == "weak"), None)
    ps = next((i for i, k in resp if k == "strong" and i != rs), None)
    pw = next((i for i, k in resp if k == "weak" and i != rs), None)
    action = _has(labels, ("action", "actions", "action required", "next step", "next steps", "massnahme", "action a mener"))
    if rs is not None and ps is not None:
        ri, pi = rs, ps
    elif rs is not None and pw is not None and not action:
        ri, pi = rs, pw
    elif rw is not None and ps is not None and not action and rw != ps:
        ri, pi = rw, ps
    else:
        return None
    cue = bool(_CUE_NAME.search(around))
    ref = next((cols[i]["name"] for i, l in enumerate(labels) if i not in (ri, pi) and _has([l], _REF_HEADS)), None)
    status = next((cols[i]["name"] for i, l in enumerate(labels) if i not in (ri, pi) and _has([l], _STATUS_HEADS)), None)
    cat = next((cols[i]["name"] for i, l in enumerate(labels) if i not in (ri, pi) and _has([l], _CAT_HEADS)), None)
    if not (ref or status or cat or cue):
        return None                      # two text columns with nothing of a request list about them: a FAQ, a glossary
    return {"request": cols[ri]["name"], "response": cols[pi]["name"], "ref": ref, "status": status, "category": cat,
            "labels": {c["name"]: str(c.get("label") or c["name"]) for c in cols}, "cue": cue}


def skip_reason(response: Any) -> Optional[str]:
    """Why a response is not an answer: 'blank' | 'not applicable' | 'see attached' | 'pending' | None (answered)."""
    r = " ".join(str(response if response is not None else "").split())
    if not r:
        return "blank"
    if len(r) > POINTER_MAX:
        return None
    if _NA.match(r):
        return "not applicable"
    if _SEE.match(r) or _POINTER.match(r):
        return "see attached"
    if _PENDING.match(r):
        return "pending"
    return None


def _wordy(v: Any) -> bool:
    s = str(v or "").strip()
    return bool(re.search(r"[^\W\d_]{3,}", s))


# ── topics ───────────────────────────────────────────────────────────────────────────────────

TOPICS = ("infrastructure", "applications", "security", "data", "organisation", "vendors", "costs", "finance", "legal")
_TOPIC_WORDS: Dict[str, Tuple[str, ...]] = {
    "infrastructure": ("hosting", "host", "hosted", "server", "servers", "data cent", "datacent", "cloud", "network", "infrastructure",
                       "backup", "disaster", "virtual", "uptime", "availability", "region", "rechenzentrum", "hebergement", "colocation"),
    "applications": ("application", "applications", "software", "system", "systems", "erp", "crm", "licence", "license", "tool",
                     "tools", "platform", "source code", "language", "languages", "framework", "stack", "development",
                     "developer", "developers", "programm", "release", "architecture", "anwendung", "logiciel"),
    "security": ("security", "cyber", "penetration", "access control", "encryption", "incident", "iso 27001", "sicherheit",
                 "securite", "vulnerab", "firewall", "authentication"),
    "data": ("database", "databases", "analytics", "reporting", "warehouse", "data protection", "privacy", "data model",
             "datenbank", "base de donnees", "backup of data", "data quality"),
    "organisation": ("organisation", "organization", "team", "teams", "staff", "employee", "employees", "headcount", "hr",
                     "personnel", "org chart", "contractor", "contractors", "mitarbeiter", "effectif", "salaries", "recruit",
                     "attrition", "offshore"),
    "vendors": ("vendor", "vendors", "supplier", "suppliers", "third party", "third-party", "outsourc", "lieferant", "fournisseur",
                "reseller", "managed service"),
    "costs": ("cost", "costs", "budget", "spend", "capex", "opex", "price", "pricing", "fee", "fees", "kosten", "cout", "expense"),
    "finance": ("revenue", "ebitda", "profit", "balance sheet", "audit", "tax", "debt", "cash", "accounts", "working capital",
                "turnover", "umsatz", "chiffre d affaires", "margin", "financial statements", "forecast"),
    "legal": ("legal", "litigation", "dispute", "contract", "contracts", "intellectual property", "compliance", "permit",
              "insurance", "lawsuit", "regulat", "vertrag", "juridique", "licence agreement"),
}
DOMAIN = {"infrastructure": "technology", "applications": "technology", "security": "technology", "data": "technology",
          "organisation": "hr", "vendors": "legal", "costs": "finance", "finance": "finance", "legal": "legal"}
# the fact-sheet questions each topic is asked (ids; a topic not listed, or "general", is asked everything)
TOPIC_QUESTIONS: Dict[str, Tuple[str, ...]] = {
    "infrastructure": ("systems", "t_systems", "t_vendors", "t_sites"),
    "applications": ("systems", "t_systems", "t_vendors"),
    "security": ("systems", "t_systems", "t_vendors"),
    "data": ("systems", "t_systems", "t_vendors"),
    "organisation": ("key_people", "employees", "t_team", "t_sites"),
    "vendors": ("parties", "systems", "t_vendors", "t_systems"),
    "costs": ("budget_fee", "key_figures", "t_vendors", "t_financials"),
    "finance": ("revenue", "ebitda", "growth", "key_figures", "t_financials", "key_measures"),
    "legal": ("parties", "owner_seller", "t_vendors", "t_customers"),
}


def topic_of(sheet: Any, requests: Iterable[Any]) -> str:
    """The topic of one sheet or table: from its name (weighted) and the requests' own words. 'general' when
    no word of any topic is found."""
    score: Dict[str, int] = {}
    name = _fold(sheet)
    txt = " " + _fold(" ".join(str(r) for r in requests)) + " "
    for tp, words in _TOPIC_WORDS.items():
        n = 0
        for w in words:
            if w in name:
                n += 3
            n += min(3, txt.count(" " + w) if len(w) > 3 else txt.count(" " + w + " "))
        if n:
            score[tp] = n
    if not score:
        return "general"
    return sorted(score.items(), key=lambda kv: (-kv[1], TOPICS.index(kv[0])))[0][0]


def questions_for(topics: Iterable[str], available: Iterable[str]) -> List[str]:
    """The ids (of `available`, in its order) a set of topics is asked; everything when one is general."""
    topics = set(topics)
    avail = list(available)
    if not topics or "general" in topics:
        return avail
    want: Set[str] = set()
    for tp in topics:
        want |= set(TOPIC_QUESTIONS.get(tp, avail))
    return [q for q in avail if q in want]


# ── reading the pairs ────────────────────────────────────────────────────────────────────────

def _table_rows(store, t: Dict[str, Any], cols: List[str], cite: bool) -> List[Dict[str, Any]]:
    """[{_row, values {col: value}, cites {col: citation}}] of one table (pages of 500, ROW_LIMIT rows)."""
    from ..tabular import service as TS
    out: List[Dict[str, Any]] = []
    offset = 0
    while offset < ROW_LIMIT:
        res = TS.read_rows(store, t["sql_name"], columns=cols, limit=500, offset=offset, cite=cite)
        names = res["columns"]
        for r in res["rows"]:
            vals = dict(zip(names, r["values"]))
            # a total or a section row is skipped by `read_table`, except a response that runs on into the next row
            # (cg245: the tabular layer reads a row with only a response cell as a section row)
            out.append({"row": int(vals["_row"]), "values": vals, "kind": vals.get("_kind"),
                        "cites": {c["column"]: c for c in r.get("citations") or []}})
        offset += len(res["rows"])
        if not res.get("has_more") or not res["rows"]:
            break
    return out


def read_table(store, t: Dict[str, Any], spec: Dict[str, Any], cite: bool = True) -> Dict[str, Any]:
    """{pairs, skipped {reason: n}, total} of one question-and-answer table."""
    cols = [spec["request"], spec["response"]] + [c for c in (spec.get("ref"), spec.get("category")) if c]
    rows = _table_rows(store, t, cols, cite)
    pairs: List[Dict[str, Any]] = []
    skipped: Dict[str, int] = {}
    total = 0
    last: Optional[Dict[str, Any]] = None        # the pair of the row just before (a response may run on into the next row)
    for r in rows:
        v = r["values"]
        req = str(v.get(spec["request"]) or "").strip()
        if not req:
            more = str(v.get(spec["response"]) or "").strip()
            ref_ = str(v.get(spec["ref"]) or "").strip() if spec.get("ref") else ""
            if more and not ref_ and last is not None and r["row"] == last["_last_row"] + 1 and not skip_reason(more):
                cit = r["cites"].get(spec["response"]) or {}
                last["response"] += "\n" + more         # cg245: the response continues on this row: one pair
                last["more"].append({"row": r["row"], "text": more, "cell": cit.get("cell"),
                                     "char_start": cit.get("char_start"), "char_end": cit.get("char_end")})
                last["_last_row"] = r["row"]
            elif not more:
                pass
            else:
                last = None
            continue                             # a vacant row
        if r.get("kind"):
            last = None
            continue                             # a total or a section row
        total += 1
        resp = v.get(spec["response"])
        why = skip_reason(resp)
        if why:
            skipped[why] = skipped.get(why, 0) + 1
            last = None
            continue
        cit = r["cites"].get(spec["response"]) or {}
        pairs.append({"doc_id": t["doc_id"], "table": t["sql_name"], "sheet": t.get("sheet"), "page": cit.get("page") or t.get("page"),
                      "row": r["row"], "ref": str(v.get(spec["ref"]) or "").strip() if spec.get("ref") else "",
                      "category": str(v.get(spec["category"]) or "").strip() if spec.get("category") else "",
                      "request": req, "response": str(resp).strip(), "column": spec["response"],
                      "cell": cit.get("cell"), "char_start": cit.get("char_start"), "char_end": cit.get("char_end"),
                      "raw": cit.get("raw"), "more": [], "_last_row": r["row"]})
        last = pairs[-1]
    for p in pairs:
        p.pop("_last_row", None)
    return {"pairs": pairs, "skipped": skipped, "total": total}


def scan(store, docs: Optional[Iterable[str]] = None, excluded: Iterable[str] = ()) -> Dict[str, Dict[str, Any]]:
    """{doc_id: {tables: [{sql_name, sheet, spec, topic}], total, answered, skipped {reason: n}, topics {topic: answered},
    domains [..]}} for the documents that hold a question-and-answer table (no call). `docs`: only these."""
    from ..tabular import service as TS
    out: Dict[str, Dict[str, Any]] = {}
    if not TS.supports_tables(store):
        return out
    skip = set(excluded)
    want = set(docs) if docs is not None else None
    try:
        tables = TS.list_tables(store)
    except Exception:  # noqa: BLE001
        return out
    for t in tables:
        did = t["doc_id"]
        if did in skip or (want is not None and did not in want) or t.get("hidden") or int(t.get("row_count") or 0) < 3:
            continue
        spec = classify(t, str(t.get("source") or did))
        if spec is None:
            continue
        try:
            got = read_table(store, t, spec, cite=False)
        except Exception:  # noqa: BLE001 - a table that cannot be read gives no evidence
            continue
        if got["total"] < 3:
            continue
        # the response column must be words, the requests sentences: a survey's counts or a code list is neither
        filled = [p["response"] for p in got["pairs"]]
        reqs = sorted(len(p["request"]) for p in got["pairs"]) or [0]
        if filled and sum(1 for x in filled if _wordy(x)) < RESPONSE_TEXT_SHARE * len(filled):
            continue
        if reqs[len(reqs) // 2] < MIN_REQUEST_CHARS:
            continue
        tp = topic_of(t.get("sheet") or t.get("title"), (p["request"] for p in got["pairs"]))
        rec = out.setdefault(did, {"tables": [], "total": 0, "answered": 0, "skipped": {}, "topics": {}})
        rec["tables"].append({"sql_name": t["sql_name"], "sheet": t.get("sheet"), "spec": spec, "topic": tp,
                              "total": got["total"], "answered": len(got["pairs"])})
        rec["total"] += got["total"]
        rec["answered"] += len(got["pairs"])
        for k, n in got["skipped"].items():
            rec["skipped"][k] = rec["skipped"].get(k, 0) + n
        rec["topics"][tp] = rec["topics"].get(tp, 0) + len(got["pairs"])
    for rec in out.values():
        rec["domains"] = sorted({DOMAIN[tp] for tp in rec["topics"] if tp in DOMAIN})
    return out


def worth_reading(rec: Optional[Dict[str, Any]]) -> bool:
    """An answered request list a deal team reads first: enough answers, about technology, finance, HR or legal."""
    return bool(rec) and rec["answered"] >= MIN_ANSWERED and bool(rec.get("domains"))


def pairs_of(store, doc_id: str) -> Dict[str, Any]:
    """{pairs, skipped, total, tables} of one document (with citations), the pairs in table order."""
    from ..tabular import service as TS
    rec = scan(store, [doc_id])
    info = rec.get(doc_id)
    out: Dict[str, Any] = {"pairs": [], "skipped": {}, "total": 0, "tables": []}
    if not info:
        return out
    by_name = {t["sql_name"]: t for t in TS.list_tables(store, doc_id)}
    for tb in info["tables"]:
        t = by_name.get(tb["sql_name"])
        if t is None:
            continue
        got = read_table(store, t, tb["spec"], cite=True)
        topic = tb["topic"]
        for p in got["pairs"]:
            p["topic"] = topic
            p["group"] = p.get("sheet") or t.get("title") or t["sql_name"]
        out["pairs"] += got["pairs"]
        out["total"] += got["total"]
        for k, n in got["skipped"].items():
            out["skipped"][k] = out["skipped"].get(k, 0) + n
        out["tables"].append({"sheet": tb["sheet"], "topic": topic, "total": tb["total"], "answered": tb["answered"]})
    return out


# ── the text the model reads, and the check of what it quotes ─────────────────────────────────

def _one_line(s: str) -> str:
    return " ".join(str(s).split())


def render(group: str, topic: str, pairs: List[Dict[str, Any]]) -> str:
    """One topic's pairs as the model reads them: the request as context, the response as the company's statement."""
    lines = [f"== {group} (topic: {topic}) =="]
    for p in pairs:
        ref = f"{p['ref']} · " if p.get("ref") else ""
        lines.append(f"[{ref}{p['group']}] {REQ_LABEL} {_one_line(p['request'])}")
        lines.append(f"{LABEL} {_one_line(p['response'])}")
        lines.append("")
    return "\n".join(lines)


def make_pieces(pairs: List[Dict[str, Any]], size: int) -> List[Dict[str, Any]]:
    """[{start, text, pairs, topics}] batched by sheet / topic inside `size` characters: a topic is never split
    when it fits, and small topics share one piece, so a 200-row list costs a few calls."""
    groups: List[Tuple[str, str, List[Dict[str, Any]]]] = []
    for p in pairs:
        if groups and groups[-1][0] == p["group"] and groups[-1][1] == p["topic"]:
            groups[-1][2].append(p)
        else:
            groups.append((p["group"], p["topic"], [p]))
    pieces: List[Dict[str, Any]] = []
    cur: Dict[str, Any] = {"text": "", "pairs": [], "topics": []}

    def flush() -> None:
        nonlocal cur
        if cur["pairs"]:
            pieces.append(cur)
        cur = {"text": "", "pairs": [], "topics": []}

    for g, tp, ps in groups:
        text = render(g, tp, ps)
        if len(text) > size:                      # one topic longer than a piece: cut it at a pair
            flush()
            chunk: List[Dict[str, Any]] = []
            for p in ps:
                if chunk and len(render(g, tp, chunk + [p])) > size:
                    pieces.append({"text": render(g, tp, chunk), "pairs": chunk, "topics": [tp]})
                    chunk = []
                chunk.append(p)
            if chunk:
                pieces.append({"text": render(g, tp, chunk), "pairs": chunk, "topics": [tp]})
            continue
        if cur["text"] and len(cur["text"]) + len(text) + 1 > size:
            flush()
        cur["text"] += ("\n" if cur["text"] else "") + text
        cur["pairs"] += ps
        if tp not in cur["topics"]:
            cur["topics"].append(tp)
    flush()
    start = 0
    for pc in pieces:
        pc["start"] = start
        start += len(pc["text"]) + 1
    return pieces


def _squash(s: Any) -> str:
    return " ".join(str(s or "").split()).casefold()


def bind(answer: Dict[str, Any], pairs: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The pair whose RESPONSE holds the answer's quote, or None. The request's words never count: a quote
    found only in a request (or crossing from request to response) binds to nothing."""
    q = _squash(answer.get("quote"))
    if q.startswith(_squash(LABEL)):
        q = q[len(LABEL):].strip()
    if len(q) < 4:
        return None
    hits = [p for p in pairs if q in _squash(p["response"])]
    if not hits:
        return None
    # the same words in several responses: the one that also holds the answer's value (else the first)
    v = _squash(answer.get("value"))
    for p in hits:
        if v and v in _squash(p["response"]):
            return p
    return hits[0]


_NOT_USED_BEFORE = (r"(?:do|does|did)\s+not\s+(?:use|run|operate|have|employ|rely on)|don'?t\s+(?:use|run|have)|"
                    r"doesn'?t\s+(?:use|run|have)|never\s+(?:used|use|ran|run|had)|no\s+longer\s+(?:use|run|have)|"
                    r"(?:replaced|retired|decommissioned|phased out|switched off|dropped|abandoned)|"
                    r"(?:moved|migrated|switched|transitioned)\s+(?:away\s+)?from|instead\s+of|rather\s+than|"
                    r"nutzen\s+(?:kein\w*|nicht)|n.utilisons\s+pas|abgel.st|remplac\w*")
_NOT_USED_AFTER = (r"(?:is|was|are|were|has\s+been|have\s+been)\s+(?:not(?!\s+only)|never|no\s+longer)\b|"
                   r"(?:is|was|are|were|has\s+been|have\s+been)\s+(?:replaced|retired|decommissioned|phased\s+out|"
                   r"switched\s+off|discontinued|abandoned|migrated)|"
                   r"wurde\s+(?:abgel.st|ersetzt|abgeschaltet)|a\s+[eé]t[eé]\s+remplac\w*")


def not_in_use(name: Any, quote: Any) -> bool:
    """cg245: the response says the system it names is NOT used ("We do not use X", "X was replaced by Y in 2023", "we
    moved away from X"): X is no system in use, whatever the model made of it. Only the words right around the name."""
    n = " ".join(str(name or "").split())
    q = " ".join(str(quote or "").split())
    if len(n) < 2 or not q:
        return False
    nm = re.escape(n)
    before = re.compile(r"(?i)(?:" + _NOT_USED_BEFORE + r")\s+(?:(?:the|our|a|an|any|its|their|das|die|le|la)\s+)?"
                        r"(?:(?!(?:by|with|to|through|into|in|for|and|now|von|durch|par)\b)[\w&.-]+\s+){0,2}?" + nm + r"(?![\w])")
    after = re.compile(r"(?i)(?<![\w])" + nm + r"[\w\s,()-]{0,20}?\s+(?:" + _NOT_USED_AFTER + r")")
    return bool(before.search(q) or after.search(q))


def cite(answer: Dict[str, Any], pair: Dict[str, Any], doc_text: str = "") -> Dict[str, Any]:
    """The answer's place in the document: the response cell (`where`, `cell`) and, when the stored text holds that
    cell, the character span of the QUOTE inside it (never a span of the request)."""
    q = _squash(answer.get("quote"))
    if q.startswith(_squash(LABEL)):
        answer["quote"] = _one_line(answer["quote"])[len(LABEL):].strip()
    qq = _one_line(answer.get("quote") or "")
    for m in pair.get("more") or []:          # cg245: a quote of the row the response ran on into is cited to that cell
        if qq and _squash(qq) in _squash(m["text"]) and _squash(qq) not in _squash(pair.get("raw") or ""):
            pair = {**pair, "response": m["text"], "cell": m.get("cell"), "row": m["row"],
                    "char_start": m.get("char_start"), "char_end": m.get("char_end")}
            break
    resp = str(pair["response"])
    out: Dict[str, Any] = {}
    cs, ce = pair.get("char_start"), pair.get("char_end")
    if cs is not None and ce is not None and doc_text and doc_text[cs:ce].strip() == resp.strip():
        at = doc_text[cs:ce].find(qq)
        if at >= 0:
            out["start"], out["end"] = cs + at, cs + at + len(qq)
        else:
            out["start"], out["end"] = cs, ce
    if pair.get("cell"):
        out["where"] = pair["cell"]
        out["cell"] = {"table": pair["table"], "row": pair["row"], "column": pair["column"]}
    elif pair.get("page"):
        out["where"] = f"p.{pair['page']}"
    elif pair.get("sheet"):
        out["where"] = str(pair["sheet"])
    return out
