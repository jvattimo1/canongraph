"""cg167 — which documents the Overview reads: the KEY DOCUMENTS (at most six).

Order of choice (docs: "Overview — design", 1 Dec 2026):

  1. BY ROLE. A role is the kind of document a deal team opens first: information memorandum /
     CIM, management presentation, financial model, process letter, engagement letter or
     statement of work, request list. `doctypes` already knows some of these as wider types
     (`investor_deck` covers a CIM, a teaser and a management presentation; `financial_model`;
     `contract` covers an engagement letter and an SOW, but also a lease) and none of a process
     letter or a request list, so the role is read here from the file name (strong), the opening
     text (weaker), and the doctypes type only where it maps to one role (investor deck, model).
     Within a role the stronger signal wins, then size. Deterministic: no model.
  2. Within a role, and for the documents without one: size (characters of text) and how often
     other documents REFER to it (its name's words found in their text), largest first.
  3. A person's pins: a pinned document is always in (it may push the list past six), an unpinned
     one is never in. Storing pins is a later step; here they are an input.

LAYOUT. `deal` when a CIM, a management presentation or a process letter is among the key
documents; otherwise `general` (the largest, most referred-to documents).

Each choice carries `covers` (a line built from the document's own headings, never written by a
model) and `why` (the role and its signal, the size, the references).
"""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

MAX_KEY = 6
MAX_KEY_DEAL = 13          # cg201: a deal's primary reports (due diligence) make room for more; cg242: and up to three answered request lists
HEAD_CHARS = 4000
REF_CANDIDATES = 24        # documents whose references are counted (the rest are not key anyway)
COVERS_MAX = 140
MIN_CHARS = 400           # shorter than this is a note, not a key document
EXTRA_CHARS = 20_000      # a deal's extra (role-less) key document: this long, or named by others

# role -> (label, priority for merging answers: lower wins, name patterns, text patterns)
_W = r"(?<![a-z0-9])"
_E = r"(?![a-z])"


def _rx(*alts: str) -> "re.Pattern[str]":
    return re.compile(_W + "(?:" + "|".join(alts) + ")" + _E, re.IGNORECASE)


ROLES: Dict[str, Dict[str, Any]] = {
    "cim": {"label": "Information memorandum", "priority": 0,
            "name": _rx(r"cim", r"(?:confidential )?information memorand(?:um|a)", r"info memo",
                        r"\bim\b", r"offering memorandum", r"vendor memorandum"),
            "text": _rx(r"confidential information memorandum", r"information memorandum",
                        r"offering memorandum")},
    "management_presentation": {"label": "Management presentation", "priority": 1,
                                "name": _rx(r"management presentation", r"mgmt presentation",
                                            r"management pres", r"mp deck", r"company presentation"),
                                "text": _rx(r"management presentation")},
    # cg201: a deal's primary reports (due diligence). After the memorandum and the management
    # presentation; found by file name, else by the document's own title.
    "technology_dd": {"label": "Technology due diligence report", "priority": 2,
                      "name": _rx(r"(?:technology|tech|it|information technology|cyber|digital)"
                                  r"(?: [a-z]+){0,2} (?:due diligence|dd)(?: report)?",
                                  r"(?:technology|tech|it) (?:report|assessment|review)",
                                  r"it (?:due diligence|dd)"),
                      "text": _rx(r"(?:technology|it|information technology)(?: [a-z]+){0,2} due diligence",
                                  r"technology (?:report|assessment)", r"it assessment")},
    "financial_dd": {"label": "Financial due diligence report", "priority": 2,
                     "name": _rx(r"(?:financial|finance|fdd|qoe|quality of earnings)"
                                 r"(?: [a-z]+){0,2} (?:due diligence|dd)(?: report)?",
                                 r"fdd", r"quality of earnings(?: report)?"),
                     "text": _rx(r"financial due diligence", r"quality of earnings")},
    "commercial_dd": {"label": "Commercial due diligence report", "priority": 2,
                      "name": _rx(r"(?:commercial|cdd|market)(?: [a-z]+){0,2} (?:due diligence|dd)(?: report)?",
                                  r"cdd"),
                      "text": _rx(r"commercial due diligence")},
    "legal_dd": {"label": "Legal due diligence report", "priority": 2,
                 "name": _rx(r"(?:legal|ldd)(?: [a-z]+){0,2} (?:due diligence|dd)(?: report)?", r"ldd"),
                 "text": _rx(r"legal due diligence")},
    "tax_dd": {"label": "Tax due diligence report", "priority": 2,
               "name": _rx(r"(?:tax|tdd)(?: [a-z]+){0,2} (?:due diligence|dd)(?: report)?", r"tdd"),
               "text": _rx(r"tax due diligence")},
    "esg_dd": {"label": "ESG due diligence report", "priority": 2,
               "name": _rx(r"(?:esg|sustainability)(?: [a-z]+){0,2} (?:due diligence|dd)(?: report)?"),
               "text": _rx(r"esg due diligence")},
    "dd_report": {"label": "Due diligence report", "priority": 2,
                  "name": _rx(r"vdd", r"(?:vendor )?due diligence(?: report)?", r"dd report",
                              r"red ?flag(?: report)?"),
                  "text": _rx(r"due diligence report", r"red flag report", r"vendor due diligence")},
    # cg242: an ANSWERED request list (a request / response workbook about technology, finance, HR or legal) is a
    # primary source about the company: ranked with the due diligence reports. Never found by name: `choose`
    # gives it to a document whose tables `qa.scan` read as requests with responses.
    "qa_answered": {"label": "Answered request list", "priority": 2,
                    "name": re.compile(r"(?!)"), "text": re.compile(r"(?!)")},
    "financial_model": {"label": "Financial model", "priority": 3,
                        "name": _rx(r"financial model", r"(?:operating|business|lbo|deal) model",
                                    r"model", r"business plan", r"bp model", r"databook",
                                    r"data book"),
                        "text": _rx(r"financial model", r"business plan")},
    "process_letter": {"label": "Process letter", "priority": 4,
                       "name": _rx(r"process letter", r"bid (?:letter|instructions?|procedure)",
                                   r"(?:phase|round) (?:1|2|i|ii|one|two) letter",
                                   r"instruction letter", r"invitation to (?:bid|tender)"),
                       "text": _rx(r"process letter", r"indicative (?:offer|bid)s?",
                                   r"non-binding (?:offer|bid)s?", r"binding (?:offer|bid)s? (?:are|is) due",
                                   r"second round", r"final bids?")},
    "engagement": {"label": "Engagement letter / statement of work", "priority": 5,
                   "name": _rx(r"engagement letter", r"letter of engagement", r"statement of works?",
                               r"sow", r"proposal", r"scope of (?:work|services)",
                               r"terms of reference", r"project charter", r"charter"),
                   "text": _rx(r"statement of work", r"engagement letter", r"scope of (?:our )?(?:work|services)",
                               r"project charter", r"terms of reference")},
    "request_list": {"label": "Request list", "priority": 6,
                     "name": _rx(r"(?:information |document |data |dd )?request list", r"irl",
                                 r"drl", r"information request", r"request tracker",
                                 r"q ?& ?a (?:log|tracker)"),
                     "text": _rx(r"information request list", r"request list")},
    # cg238: a note that corrects an earlier document (it is read: its figures win over the old ones)
    "errata": {"label": "Errata / corrigendum", "priority": 6,
               "name": _rx(r"errat(?:a|um)", r"corrigend(?:um|a)", r"correction (?:notice|note|sheet)s?", r"berichtigung"),
               "text": _rx(r"errata", r"erratum", r"corrigendum")},
    # cg170: a project that is not a deal keeps its dates and figures in small files: the plan, the
    # status report, the steering-committee pack and the requirement list. Found by file name, else
    # by the document's own title (its opening text).
    "project_plan": {"label": "Project plan", "priority": 7,
                     "name": _rx(r"(?:project|work|implementation|rollout|roll-out|programme|program|"
                                 r"migration|delivery|integration|transition) (?:plan|schedule|timeline)",
                                 r"workplan", r"gantt", r"roadmap", r"milestone (?:plan|tracker|list)",
                                 r"raid (?:log|list)"),
                     "text": _rx(r"project plan", r"work ?plan", r"implementation plan", r"rollout plan",
                                 r"programme plan", r"project schedule", r"milestone plan")},
    "status_report": {"label": "Status report", "priority": 8,
                      "name": _rx(r"(?:project |weekly |monthly |programme |progress )?status "
                                  r"(?:report|update|deck|pack|summary|dashboard)",
                                  r"progress report", r"highlight report", r"(?:weekly|monthly) "
                                  r"(?:update|report)", r"rag (?:report|status)"),
                      "text": _rx(r"status report", r"status update", r"progress report",
                                  r"highlight report", r"project status")},
    "steering": {"label": "Steering committee pack", "priority": 9,
                 "name": _rx(r"steer ?co(?:mm?)?", r"steering (?:committee|group|pack|meeting|board)",
                             r"sc pack", r"governance pack"),
                 "text": _rx(r"steering committee", r"steerco", r"steering group")},
    "requirements": {"label": "Requirements list", "priority": 10,
                     "name": _rx(r"(?:business |user |functional |system |software )?requirements?"
                                 r"(?: list| specification| spec| document| catalogue| catalog)?",
                                 r"req list", r"prd", r"urs"),
                     "text": _rx(r"requirements? (?:list|specification|document|catalogue)",
                                 r"product requirements", r"statement of requirements")},
}
_ORDER = {r: i for i, r in enumerate(ROLES)}
_STRENGTH = {"file name": 0, "its tables": 1, "opening text": 1, "document type": 2}
ROLE_CAP = {"qa_answered": 3}          # documents a role may give; every other role gives one
# roles a document of answered requests takes over (never a model, a report or a memorandum)
_QA_TAKES_OVER = (None, "request_list", "requirements", "errata", "project_plan", "status_report", "steering")
DEAL_ROLES = ("cim", "management_presentation", "process_letter")
GENERAL_PRIORITY = 11
# a role only some doctypes types can carry (a CIM is never a spreadsheet; a model rarely a PDF)
_SHEET_EXT = (".xlsx", ".xlsm", ".xls", ".xlsb", ".csv", ".tsv", ".ods", ".numbers")
# `contract` is not mapped: a lease or an employment contract is a contract, not an engagement
_DOCTYPE_ROLE = {"investor_deck": ("cim", "management_presentation"),
                 "financial_model": ("financial_model",)}


def _qa_worth(rec) -> bool:
    from . import qa as QA
    return QA.worth_reading(rec)


def _ext(name: str) -> str:
    n = str(name or "").lower()
    return "." + n.rsplit(".", 1)[-1] if "." in n else ""


def _stem(name: str) -> str:
    from ..doctypes import classify as C
    return C.stem(name)


def role_of(name: str, head: str, doctype: Optional[str] = None) -> Tuple[Optional[str], str]:
    """(role, signal) of one document: by its file name, else its opening text, else its doctypes
    type when that type maps to exactly one role here. (None, "") when it has no role."""
    st = _stem(name)
    ext = _ext(name)
    hits = []
    for role, r in ROLES.items():
        if role in ("cim", "management_presentation", "process_letter", "engagement") and \
                ext in _SHEET_EXT:
            continue
        if role == "financial_model" and ext not in _SHEET_EXT:
            continue
        if role == "financial_model" and re.search(r"(?i)\bplan\b", st) and \
                ROLES["project_plan"]["name"].search(st):
            continue                      # "rollout plan.xlsx" is a plan, not a model
        if r["name"].search(st):
            hits.append((r["priority"], _ORDER[role], role, "file name"))
    if hits:
        hits.sort()
        return hits[0][2], hits[0][3]
    for role, r in ROLES.items():
        if role == "financial_model" and ext not in _SHEET_EXT:
            continue
        if role in ("cim", "management_presentation", "process_letter", "engagement") and \
                ext in _SHEET_EXT:
            continue
        if r["text"].search(head or ""):
            return role, "opening text"
    roles = _DOCTYPE_ROLE.get(doctype or "")
    if roles and len(roles) == 1 and not (roles[0] == "financial_model" and ext not in _SHEET_EXT):
        return roles[0], "document type"
    return None, ""


# cg374: a client account's own documents (an account plan, a contact or stakeholder list, an opportunity
# list). Not a role of ROLES (a file called "contact list" in another project must rank as it always did):
# the account layout hands these to `choose(named=...)`, the existing hook that puts a document first among
# its equals.
_ACCOUNT_NAME = _rx(r"account (?:plan|review|strategy|summary|map)", r"key account(?: plan)?",
                    r"(?:key |client |customer |stakeholder )?contacts?(?: list| map| sheet)?",
                    r"stakeholder(?: map| list| register)?", r"org(?:ani[sz]ation)? chart",
                    r"opportunit(?:y|ies)(?: list| tracker| register| pipeline)?", r"pipeline",
                    r"relationship map")


def account_docs(reg: List[Dict[str, Any]]) -> set:
    """Ids of the documents (of `register`) whose file name says account plan, contact list or opportunity list."""
    return {d["doc_id"] for d in reg if _ACCOUNT_NAME.search(_stem(d["name"]))}


def layout_for(chosen: Dict[str, Any], account: bool) -> Dict[str, Any]:
    """cg374: a project whose kind is a client account uses the `account` layout, whatever its key documents
    are; every other project keeps the layout `choose` gave it."""
    return {**chosen, "layout": "account"} if account else chosen


# cg306: ONE answer to "is this document a call or a transcript, not a written document?". Used by the key-document
# choice (the `call` flag on a key entry), the reading plan and the merge of the name tables.
CALL_DOCTYPES = frozenset({"call", "transcript", "expert_call"})
_CALL_NAME = re.compile(r"(?i)(?<![a-z0-9])(?:transcripts?|call recordings?|recorded calls?|call notes)(?![a-z0-9])")


def call_meta(extraction_meta: Any) -> bool:
    """The store's own mark: the extraction record carries a `call` (a recorded call)."""
    em = extraction_meta
    return bool((isinstance(em, str) and '"call"' in em) or (isinstance(em, dict) and isinstance(em.get("call"), dict)))


def is_call_document(name: Any = "", doctype: Optional[str] = None, extraction_meta: Any = None) -> bool:
    """True for a recorded call or a call transcript: the extraction record says call, the document type is
    call / transcript / expert call, or the file name says transcript or recorded call."""
    return (call_meta(extraction_meta) or (doctype or "") in CALL_DOCTYPES
            or bool(_CALL_NAME.search(_stem(str(name or "")))))


def written_name_finder(store) -> Callable[[str], bool]:
    """cg306: found(name): True when the name stands, as a whole token (case folded), in the text of a WRITTEN document
    of the memory (not a recorded call or a transcript, not a session or a note). Used to tell a spelling a document
    confirms from one only heard on a call. One keyed read per name (a LIKE on its first word, then the exact
    check), cached for the build."""
    cache: Dict[str, bool] = {}
    types: Dict[str, Dict[str, str]] = {}

    def found(name: Any) -> bool:
        words = str(name or "").split()
        if not words:
            return False
        key = " ".join(words).casefold()
        if key in cache:
            return cache[key]
        pat = re.compile(r"(?<![^\W_])" + r"\s+".join(re.escape(w) for w in words) + r"(?![^\W_])", re.IGNORECASE)
        like = "%" + words[0].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        try:
            rows = store.query("SELECT doc_id, source, text, extraction_meta FROM document WHERE text LIKE ? ESCAPE '\\'",
                               (like,))
        except Exception:  # noqa: BLE001 - a store without SQL
            rows = [{"doc_id": d["doc_id"], "source": d.get("source"), "text": d.get("text") or "",
                     "extraction_meta": d.get("extraction_meta")} for d in store.current_documents()]
        hit = False
        for r in rows:
            src = str(r.get("source") or r["doc_id"])
            if src.startswith("session:") or str(r["doc_id"]).startswith("notes/") or call_meta(r.get("extraction_meta")):
                continue
            if not pat.search(str(r.get("text") or "")):
                continue
            if "t" not in types:
                types["t"] = _doctypes(store)
            if is_call_document(src, types["t"].get(r["doc_id"])):
                continue
            hit = True
            break
        cache[key] = hit
        return hit
    return found


def name_docs_finder(store) -> Callable[[str], set]:
    """cg318: docs(name): the ids of the documents (written or a call; not a session or a note) whose text holds the
    name as a whole token, case folded. One keyed read per name (a LIKE on its first word, then the exact check),
    cached for the build. A store without SQL answers from its current documents."""
    cache: Dict[str, set] = {}

    def docs(name: Any) -> set:
        words = str(name or "").split()
        if not words:
            return set()
        key = " ".join(words).casefold()
        if key in cache:
            return cache[key]
        pat = re.compile(r"(?<![^\W_])" + r"\s+".join(re.escape(w) for w in words) + r"(?![^\W_])", re.IGNORECASE)
        like = "%" + words[0].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        try:
            rows = store.query("SELECT doc_id, source, text FROM document WHERE text LIKE ? ESCAPE '\\'", (like,))
        except Exception:  # noqa: BLE001 - a store without SQL
            rows = [{"doc_id": d["doc_id"], "source": d.get("source"), "text": d.get("text") or ""} for d in store.current_documents()]
        hit = set()
        for r in rows:
            src = str(r.get("source") or r["doc_id"])
            if src.startswith("session:") or str(r["doc_id"]).startswith("notes/"):
                continue
            if pat.search(str(r.get("text") or "")):
                hit.add(r["doc_id"])
        cache[key] = hit
        return hit

    def prefetch(names: Any) -> None:
        """cg319: answer many names in ONE pass over the documents' texts (each text read once, its words put in a
        set; the exact check only where every word of a name is there). The per-name read above scanned every
        text once per name: 400 names on a 600 MB project read 240 GB. A failure leaves the per-name read."""
        todo: Dict[str, Any] = {}
        for n in names or ():
            words = str(n or "").split()
            k = " ".join(words).casefold()
            if words and k not in cache and k not in todo:
                todo[k] = (re.compile(r"(?<![^\W_])" + r"\s+".join(re.escape(w) for w in words) + r"(?![^\W_])", re.IGNORECASE),
                           set(re.findall(r"[^\W_]+", " ".join(words).lower())))
        if not todo:
            return
        try:
            skip = {r["doc_id"] for r in store.query("SELECT doc_id, source FROM document")
                    if str(r.get("source") or r["doc_id"]).startswith("session:") or str(r["doc_id"]).startswith("notes/")}
            texts = store.iter_document_texts()
        except Exception:  # noqa: BLE001 - a store without SQL: the per-name read answers
            return
        hits: Dict[str, set] = {k: set() for k in todo}
        try:
            for did, text in texts:
                if did in skip or not text:
                    continue
                toks = set(re.findall(r"[^\W_]+", text.lower()))
                for k, (pat, need) in todo.items():
                    if need <= toks and pat.search(text):
                        hits[k].add(did)
        except Exception:  # noqa: BLE001
            return
        cache.update(hits)

    docs.prefetch = prefetch            # type: ignore[attr-defined]
    return docs


# ── what the store gives ─────────────────────────────────────────────────────────────────────

def _register(store) -> List[Dict[str, Any]]:
    """Every current document without its whole text: id, name, size, opening, pages."""
    try:
        rows = store.query(
            "SELECT doc_id, source, LENGTH(text) AS chars, substr(text, 1, ?) AS head, "
            "extraction_meta FROM document ORDER BY doc_id", (HEAD_CHARS,))
    except Exception:  # noqa: BLE001 — a store without SQL
        rows = [{"doc_id": d["doc_id"], "source": d.get("source"), "chars": len(d.get("text") or ""),
                 "head": (d.get("text") or "")[:HEAD_CHARS], "extraction_meta": d.get("extraction_meta")}
                for d in store.current_documents()]
    out = []
    for r in rows:
        src = str(r.get("source") or r["doc_id"])
        if src.startswith("session:") or str(r["doc_id"]).startswith("notes/"):
            continue
        if call_meta(r.get("extraction_meta")):
            continue                       # a call is a source of people and next steps, not a key doc
        out.append({"doc_id": r["doc_id"], "name": src, "chars": int(r.get("chars") or 0),
                    "head": str(r.get("head") or "")})
    return out


def _doctypes(store) -> Dict[str, str]:
    try:
        from ..doctypes import fold
        return {k: v.get("type") for k, v in fold.types(store, stale_ok=True).items()}
    except Exception:  # noqa: BLE001
        return {}


def _phrase(name: str) -> Optional[str]:
    """The words a document is referred to by: its file name stem, when it is distinctive."""
    st = _stem(name)
    st = re.sub(r"\b(?:v\d+|final|draft|copy|\d{4}[-_.]?\d{0,2}[-_.]?\d{0,2})\b", " ", st)
    st = " ".join(st.split())
    if len(st) < 6 or len(st.split()) < 2:
        return None
    return st


def _references(store, docs: List[Dict[str, Any]]) -> Dict[str, int]:
    """{doc_id: number of OTHER documents whose text names it}, for the given candidates only."""
    out: Dict[str, int] = {}
    for d in docs:
        ph = _phrase(d["name"])
        if not ph:
            out[d["doc_id"]] = 0
            continue
        try:
            rows = store.query("SELECT COUNT(*) AS n FROM document WHERE doc_id != ? AND "
                               "instr(lower(text), ?) > 0", (d["doc_id"], ph.casefold()))
            out[d["doc_id"]] = int(rows[0]["n"]) if rows else 0
        except Exception:  # noqa: BLE001
            out[d["doc_id"]] = 0
    return out


_SCENARIO = re.compile(
    r"(?i)^(?:base|upside|downside|best|worst|case|scenario|scenarios|budget|forecast|plan|actual|actuals|"
    r"management|sensitivity|stress|q[1-4]|h[12]|jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|"
    r"szenario|basisfall|plan\w*|prevision|previsionnel|scenario\w*)$")


def scenario_apart(a: str, b: str) -> bool:
    """cg217: two file names that differ by a scenario or basis word (base, upside, downside, best,
    worst, case, scenario, budget, forecast, plan, actuals, a quarter or a month) are two documents,
    not two versions of one."""
    ta = set(re.findall(r"[a-z0-9]+", _stem(a).casefold()))
    tb = set(re.findall(r"[a-z0-9]+", _stem(b).casefold()))
    return any(_SCENARIO.match(w) for w in ta ^ tb)


def _families(store):
    try:
        from ..families import fold as FF
        fam = FF.families(store) or {}
        latest = {f["family_id"]: f.get("latest") for f in fam.get("families") or []}
        return [(d, latest[fid]) for d, fid in (fam.get("of") or {}).items() if latest.get(fid) and latest[fid] != d]
    except Exception:  # noqa: BLE001
        return []


def older_documents(store) -> List[str]:
    """cg213: documents the engine's families know as an OLDER version of another current document.
    cg217: not when the two differ by a scenario or basis word. [] when families cannot be told."""
    return sorted(d for d, latest in _families(store) if not scenario_apart(d, latest))


def older_among(fam: Dict[str, Any], ids: Iterable[str]) -> set:
    """cg341: the members of `ids` that `older_documents` would name, read from a families answer the
    caller already holds (no fold here): the same rule, asked for only the documents that matter."""
    latest = {f["family_id"]: f.get("latest") for f in (fam or {}).get("families") or []}
    of = (fam or {}).get("of") or {}
    out = set()
    for d in ids:
        late = latest.get(of.get(d))
        if late and late != d and not scenario_apart(d, late):
            out.add(d)
    return out


_FIGURE = re.compile(r"(?<![\d.,])\d{1,3}(?:[,. \u00a0]\d{3})+(?:[.,]\d+)?|(?<![\d.,])\d{3,}(?:[.,]\d+)?")


def _figures(text: str) -> set:
    return {re.sub(r"[,. \u00a0]", "", m.group(0)) for m in _FIGURE.finditer(text or "")}


def older_version_only(store, excluded: Iterable[str] = ()) -> List[Dict[str, Any]]:
    """cg217: [{document, latest, facts, doc_id, latest_id}]: for each older version, how many figures
    (numbers of three digits or more) it holds that its newest version does not. A count, the two
    names and the two ids (cg225: so the page can open either), never a value."""
    out = []
    skip = {str(x) for x in excluded or ()}
    for old, latest in _families(store):
        if scenario_apart(old, latest) or old in skip or latest in skip:
            continue                  # a document about another company is never named on the page
        try:
            rows = {r["doc_id"]: r for r in store.query(
                "SELECT doc_id, source, text FROM document WHERE doc_id IN (?, ?)", (old, latest))}
            n = len(_figures(rows[old]["text"]) - _figures(rows[latest]["text"]))
            if n:
                out.append({"document": str(rows[old].get("source") or old), "latest": str(rows[latest].get("source") or latest),
                            "facts": n, "doc_id": str(old), "latest_id": str(latest)})
        except Exception:  # noqa: BLE001
            continue
    return sorted(out, key=lambda x: (x["document"], x["latest"]))


def _pages(store, doc_id: str) -> Optional[int]:
    try:
        rows = store.query("SELECT MAX(page) AS p FROM document_chunk "
                           "WHERE doc_id = ?", (doc_id,))
        p = rows[0]["p"] if rows else None
        return int(p) if p else None
    except Exception:  # noqa: BLE001
        return None


_HEADLINE = re.compile(r"^\s{0,3}(?:#{1,6}\s+)?([A-Z0-9][^\n]{2,70})$")


def covers(store, doc_id: str, head: str) -> str:
    """One line of what the document covers: its own section headings (the chunks' heading paths,
    else heading-like lines of its opening), never written by a model."""
    seen: List[str] = []
    try:
        rows = store.query("SELECT heading_path FROM document_chunk WHERE doc_id = ? AND "
                           "heading_path IS NOT NULL AND heading_path != '' ORDER BY chunk_index",
                           (doc_id,))
    except Exception:  # noqa: BLE001
        rows = []
    for r in rows:
        top = str(r["heading_path"]).split(" > ")[-1].strip()
        top = re.sub(r"\s+", " ", top)
        if 3 <= len(top) <= 70 and top.casefold() not in {s.casefold() for s in seen} and \
                not re.fullmatch(r"[A-Z]{1,3}\d+(?::[A-Z]{1,3}\d+)?|slide \d+|p\.?\s?\d+", top, re.I):
            seen.append(top)
        if len(seen) >= 8:
            break
    if len(seen) < 2:
        for ln in head.splitlines()[:80]:
            s = ln.strip().lstrip("#").strip()
            if (ln.lstrip().startswith("#") or (s.istitle() and len(s.split()) <= 7)) and \
                    3 <= len(s) <= 70 and s.casefold() not in {x.casefold() for x in seen}:
                seen.append(s)
            if len(seen) >= 8:
                break
    line = "; ".join(seen)
    if len(line) > COVERS_MAX:
        line = line[:COVERS_MAX - 1].rsplit(";", 1)[0] + " …"
    return line


def register(store) -> List[Dict[str, Any]]:
    """Every current document without its whole text (id, name, size, opening): cg201 reads which
    company each is about from it."""
    return _register(store)


# ── the choice ──────────────────────────────────────────────────────────────────────────────

_GROUND_STOP = {"draft", "final", "template", "copy", "version", "rev", "revised", "new", "old", "latest", "v"}


def _ground(name: Any) -> frozenset:
    """cg332: the words of a file name that say what it is about, without version and status words."""
    return frozenset(w for w in re.findall(r"[a-z]+", _stem(str(name or "")).casefold())
                     if w not in _GROUND_STOP and len(w) > 1)


def covered_apart(reg: List[Dict[str, Any]], apart: Dict[str, str]) -> set:
    """cg332: of the documents re-reading has found to be a template or a draft (`apart`), those that another
    document, not itself set apart, covers the same ground for (the same role, or the same file name without its
    version and status words). The others stay candidates: nothing else would fill their place."""
    free = [d for d in reg if d["doc_id"] not in apart]
    roles = {d.get("role") for d in free if d.get("role")}
    grounds = {_ground(d["name"]) for d in free}
    out = set()
    for d in reg:
        if d["doc_id"] not in apart:
            continue
        g = _ground(d["name"])
        if (d.get("role") and d["role"] in roles) or (g and g in grounds):
            out.add(d["doc_id"])
    return out


def choose(store, pins: Optional[Dict[str, Iterable[str]]] = None,
           max_key: Optional[int] = None, exclude: Optional[Iterable[str]] = None,
           named: Optional[Iterable[str]] = None, qa: Optional[Dict[str, Dict[str, Any]]] = None,
           apart: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """{layout, key: [{doc_id, name, role, role_label, priority, chars, pages, refs, covers,
    why, pinned}], considered}. `max_key`: None is six, and ten for a deal (cg201). `exclude`:
    documents about another company (never key, not even pinned). `named`: documents that name the
    project's subject in their file name or title: among the candidates for a role they win."""
    pins = pins or {}
    add = [str(x) for x in pins.get("add") or []]
    drop = {str(x) for x in pins.get("remove") or []}
    skip = {str(x) for x in exclude or []}
    prefer = {str(x) for x in named or []}
    reg_all = [d for d in _register(store) if d["doc_id"] not in drop]
    # cg213: an older version of a document is never chosen; the newest member takes its role
    # (a person's pin on the older one is still honoured)
    older = set(older_documents(store))
    reg = [d for d in reg_all if d["doc_id"] not in skip and d["doc_id"] not in older]
    add = [a for a in add if a not in skip]
    limit = max_key if max_key is not None else MAX_KEY_DEAL
    types = _doctypes(store)
    for d in reg:
        d["role"], d["signal"] = role_of(d["name"], d["head"], types.get(d["doc_id"]))
        if qa and d["role"] in _QA_TAKES_OVER and _qa_worth(qa.get(d["doc_id"])):
            d["role"], d["signal"] = "qa_answered", "its tables"
    if apart:                                  # cg332: an earned template or draft yields to the final it stands beside
        gone = covered_apart(reg, apart)
        reg = [d for d in reg if d["doc_id"] not in gone]
    # one document per role, except a model and a presentation may have a companion
    by_size = sorted(reg, key=lambda d: (-d["chars"], d["doc_id"]))
    cands = [d for d in by_size if d["role"]][:REF_CANDIDATES]
    cands += [d for d in by_size if not d["role"]][:REF_CANDIDATES // 2]
    refs = _references(store, cands)
    for d in reg:
        d["refs"] = refs.get(d["doc_id"], 0)

    def rank(d):
        return (-d["refs"], -d["chars"], d["doc_id"])

    chosen: List[Dict[str, Any]] = []
    roles_taken: Dict[str, int] = {}
    with_role = sorted([d for d in cands if d["role"]],
                       key=lambda d: (ROLES[d["role"]]["priority"], 0 if d["doc_id"] in prefer else 1,
                                      _STRENGTH.get(d["signal"], 9),
                                      -d["chars"], -d["refs"], d["doc_id"]))
    for d in with_role:
        if roles_taken.get(d["role"], 0) >= ROLE_CAP.get(d["role"], 1):
            continue
        roles_taken[d["role"]] = roles_taken.get(d["role"], 0) + 1
        chosen.append(d)
        if len(chosen) >= limit:
            break
    layout = "deal" if any(d["role"] in DEAL_ROLES for d in chosen) else "general"
    max_key = max_key if max_key is not None else (MAX_KEY_DEAL if layout == "deal" else MAX_KEY)
    chosen = chosen[:max_key]
    if len(chosen) < max_key:
        # the largest, most referred-to of the rest (a general project: all of them)
        rest = [d for d in cands if d not in chosen and (layout == "general" or not d["role"])
                and d["chars"] >= MIN_CHARS and (layout == "general" or d["refs"] or d["chars"] >= EXTRA_CHARS)]
        rest.sort(key=lambda d: (0 if d["doc_id"] in prefer else 1, -(d["refs"] * 50_000 + d["chars"]), d["doc_id"]))
        room = max_key - len(chosen) if layout == "general" else min(2, max_key - len(chosen))
        chosen += rest[:room]
    by_id = {d["doc_id"]: d for d in reg_all if d["doc_id"] not in skip}
    for d in reg_all:
        if d["doc_id"] in by_id and "role" not in d:
            d["role"], d["signal"] = role_of(d["name"], d["head"], types.get(d["doc_id"]))
            if qa and d["role"] in _QA_TAKES_OVER and _qa_worth(qa.get(d["doc_id"])):
                d["role"], d["signal"] = "qa_answered", "its tables"
            d.setdefault("refs", 0)
    for pid in add:
        if pid in by_id and by_id[pid] not in chosen:
            chosen.append(by_id[pid])
    out = []
    for d in chosen:
        role = d["role"]
        pages = _pages(store, d["doc_id"])
        why = []
        if role:
            why.append(f"{ROLES[role]['label'].lower()} ({d['signal']})")
        if d["doc_id"] in add:
            why.append("pinned")
        why.append(f"{pages} pages" if pages else f"{d['chars']:,} characters")
        if d["refs"]:
            why.append(f"named in {d['refs']} other document{'s' if d['refs'] != 1 else ''}")
        out.append({"doc_id": d["doc_id"], "name": d["name"], "role": role,
                    "role_label": ROLES[role]["label"] if role else None,
                    "priority": ROLES[role]["priority"] if role else GENERAL_PRIORITY,
                    "chars": d["chars"], "pages": pages, "refs": d["refs"],
                    "covers": covers(store, d["doc_id"], d["head"]), "why": "; ".join(why),
                    "pinned": d["doc_id"] in add,
                    "call": is_call_document(d["name"], types.get(d["doc_id"]))})
    out.sort(key=lambda x: (x["priority"], -x["chars"], x["doc_id"]))
    return {"layout": layout, "key": out, "considered": len(reg_all)}
