"""cg201 — the project's SUBJECT: the company the project is about, and which company each document
is about. A document about ANOTHER company (a comparison, a competitor, a target's peer) never feeds
the Overview.

The subject is, in order:
  1. the person's own word (event `subject_set` {name, aliases?}; `null` goes back to automatic);
  2. the `company_name` answer of the highest-priority key document that is a deal document
     (information memorandum / CIM, management presentation) or, with none, of the highest-priority
     key document that states one.
The project's code name ("Project Lime") is neither the subject nor an alias.

`about(doc)` is one of "subject" | "other" | "unknown", with the other company's name when known. No
model is called: a key document's own `company_name` answer decides; every other document (and a key
document with no answer) is read by its file name, its title (first heading) and its opening text (the
first 4,000 characters), as `_cheap` says. The person's word per document (`doc_about`) beats all of
it. It is computed once per build (`build.collect`) and stored in the base; a GET never computes it.

Names are matched as WORDS on text folded for case and accents ("Larch Parking B.V." and
"Larch-Parking" are the subject "Larch Parking"); a name of three letters or fewer never matches
inside another word.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Tuple

HEAD_CHARS = 4000
COMPARES = "several companies"      # cg228: the "company" of a document that compares several
MARKET = "the market"               # cg242: the "company" of a published market report
OTHER_MIN = 3            # the other company named at least this often in the opening text ...
LEARN_MIN = 5            # cg217: a name learned from one document is written at least this often
OTHER_RATIO = 5          # ... and at least this many times as often as the subject
NAME_MAX = 120
ALIASES_MAX = 10
OTHERS_MAX = 20
DEAL_COMPANY_ROLES = ("cim", "management_presentation")
_COMMON = frozenset("the new global group north south east west united first general national "
                    "international european central pacific atlantic american royal grand".split())
# cg203: a first word that is an ordinary word, a place, a month, a colour or a Greek letter never
# names another company's documents on its own (only the full name does)
_ORDINARY = _COMMON | frozenset((
    "city park parking car cars auto data tech digital smart care home health food energy power "
    "capital partners services solutions systems group mobility transport logistics finance "
    "financial invest investment holdings industries global world euro metro urban green blue red "
    "black white gold golden silver grey gray orange star sun sky ocean river lake mountain bridge "
    "alpha beta gamma delta epsilon sigma omega prime premier best smart true one first second "
    "europe asia africa america americas nordic baltic iberia benelux dutch german french british "
    "english netherlands holland belgium germany france spain italy portugal austria switzerland "
    "sweden norway denmark finland poland ireland scotland wales england britain london paris berlin "
    "amsterdam utrecht brussels madrid milan vienna january february march april june july "
    "august september october november december monday friday spring summer autumn winter "
    "national regional local central metropolitan coastal").split())
LEGAL = frozenset("ltd limited gmbh bv nv sa inc plc group holding holdings ag llc corp co ab".split())


# ── names ─────────────────────────────────────────────────────────────────────────────────

def fold(text: Any) -> str:
    """Case and accents folded (the text is otherwise as written)."""
    t = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(c for c in t if not unicodedata.combining(c)).casefold()


def tokens(name: Any) -> List[str]:
    """The name's words without trailing legal suffixes ("Larch Parking B.V." -> larch, parking).
    A name that is only a suffix keeps it."""
    t = re.sub(r"(?<=\w)\.(?=\w)|\.(?=\s|$)", "", fold(name))
    toks = re.findall(r"[^\W_]+", t)
    core = list(toks)
    while len(core) > 1 and core[-1] in LEGAL:
        core.pop()
    return core


def key_of(name: Any) -> str:
    return " ".join(tokens(name))


def _pattern(name: Any) -> Optional[str]:
    toks = tokens(name)
    if not toks or sum(len(t) for t in toks) < 2:
        return None
    return r"(?<![^\W_])" + r"[\s\-_‐-―]*".join(re.escape(t) for t in toks) + r"(?![^\W_])"


def matcher(names: Iterable[Any]) -> Optional["re.Pattern[str]"]:
    pats = []
    for n in names:
        p = _pattern(n)
        if p and p not in pats:
            pats.append(p)
    return re.compile("|".join(pats)) if pats else None


def count(text_folded: str, rx: Optional["re.Pattern[str]"]) -> int:
    return len(rx.findall(text_folded)) if rx and text_folded else 0


def clean_name(v: Any) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()[:NAME_MAX]


_CODE_NAME = re.compile(r"(?i)^\s*project[\s_-]+\w")


def is_code_name(name: Any, project: Any = "") -> bool:
    """cg203: a deal's code name ("Project Lime") is never a company: whatever the project folder is
    called, an answer that reads "Project <word>" names the deal, not another company."""
    return bool(_CODE_NAME.match(str(name or ""))) or key_of(name) in code_names(project)


def family(name: Any, subj: Optional[Dict[str, Any]]) -> bool:
    """cg203: the subject's own group or short name ("Larch", "Larch Group", "Larch Holdings" for
    "Larch Parking"): every word of the name is a word of the subject's name, its first word among
    them ("Parking Holdings" is not Larch's). Never another company."""
    if not subj:
        return False
    toks = set(tokens(name))
    names = subj.get("names") or [subj["name"]]
    for n in names:
        st = tokens(n)
        if toks and st and st[0] in toks and toks <= set(st):
            return True
    # cg295: the subject's short name with a region or country ("LES North", "LES UK Ltd") is its own group company,
    # as "Larch Enrollment Solutions UK Ltd" is; "LES Logistics" stays somebody else
    tl = tokens(name)
    if len(tl) >= 2 and tl[1:] and all(t in _REGION_WORDS or t in LEGAL for t in tl[1:]):
        shorts = {key_of(n) for n in names if len(tokens(n)) == 1}
        if tl[0] in shorts:
            return True
    return False


_REGION_WORDS = frozenset("""north south east west northern southern eastern western central northeast northwest southeast
    southwest midwest uk us usa eu emea apac americas america asia europe european international global nordic nordics
    dach benelux iberia latam canada mexico germany deutschland france spain italy netherlands ireland india australia
    de fr es it nl be at ch se no dk fi pl""".split())


def code_names(project: Any) -> set:
    """The project's own name as people point at it: never the subject."""
    p = str(project or "").strip()
    short = re.sub(r"^project[\s_-]*", "", p, flags=re.I).strip()
    return {key_of(x) for x in (p, f"Project {short}", short) if x and len(key_of(x)) >= 1}


# ── the subject ───────────────────────────────────────────────────────────────────────────

def company_of(rec: Optional[Dict[str, Any]]) -> Optional[str]:
    """The `company_name` a stored `answers` record gives, or None."""
    for a in (rec or {}).get("answers") or []:
        if a.get("id") == "company_name":
            v = clean_name(a.get("value"))
            if v:
                return v
    return None


def subject_of(metas: List[Dict[str, Any]], person: Optional[Dict[str, Any]],
               project: Any = "") -> Optional[Dict[str, Any]]:
    """{name, by: "you"|"documents", source?, names: [name and its other forms]} or None.
    `metas`: [{doc_id, name, role, priority, company}] in the order of the key documents."""
    if person and person.get("name"):
        extra = [clean_name(a) for a in person.get("aliases") or [] if clean_name(a)]
        return {"name": person["name"], "by": "you", "names": _forms(person["name"], extra)}
    codes = code_names(project)
    ok = [m for m in metas if m.get("company") and key_of(m["company"]) not in codes
          and not _CODE_NAME.match(m["company"])]
    deal = [m for m in ok if m.get("role") in DEAL_COMPANY_ROLES]

    def votes(m: Dict[str, Any]) -> int:
        # cg203: two memoranda of equal priority: the company more answered documents are about wins
        # (was the file name's alphabetical order)
        return sum(1 for x in ok if same_company(x["company"], [m["company"]]))

    def order(m: Dict[str, Any]):
        return (m.get("priority", 9), -votes(m), m["doc_id"])
    pick = (sorted(deal, key=order) or sorted(ok, key=order) or [None])[0]
    if pick is None:
        return None
    return {"name": pick["company"], "by": "documents", "source": pick.get("name") or pick["doc_id"],
            "names": _forms(pick["company"], [])}


_PAREN = re.compile(r"^(.*?\S)\s*\(\s*([^()]{2,200}?)\s*\)\s*$")
_PAREN_LEAD = re.compile(r"(?i)^(?:hereinafter\s+|together\s+|collectively\s+|referred\s+to\s+as\s+|known\s+as\s+|d/?b/?a\s+|"
                         r"or\s+|aka\s+|a\.k\.a\.\s+|the\s+|formerly\s+|previously\s+|ehemals\s+|anciennement\s+)+")
# what a memorandum calls its subject in brackets without naming it: never a name of its own
_PAREN_GENERIC = frozenset("""company target business group seller borrower issuer firm partnership corporation
    client customer vendor supplier buyer purchaser acquirer parent subsidiary entity platform opportunity
    transaction us uk usa eu
    owned part member division unit affiliate sister venture portfolio
    filiale tochter tochtergesellschaft tochterunternehmen gesellschaft gruppe konzern unternehmen teil
    groupe societe entreprise filial sociedad empresa grupo parte societa gruppo""".split())
# cg295: initials that are a common business acronym or an ordinary short word: in a document they name a CRM system,
# a net figure or the CEO far more often than the company, and every document that wrote them would be "about the
# subject" (never set aside, never a market report). Only the initials WORKED OUT from the name are dropped; a short
# name the document itself gives in brackets is kept.
_INITIALS_COMMON = frozenset("""ceo cfo coo cto cio cmo cro cpo ciso chro crm erp hrm hris hcm scm wms tms mes plm cms lms dms
    kpi okr arr mrr acv tcv ltv cac asp arpu nrr grr ebit ebt gdp cpi roi roe roce irr npv cagr yoy qoq ltm ntm ytd
    mtd fte ftes sla sow nda loi spa apa tsa msa eula api sdk sql etl pmo uat bcp soc iso pci dss sso mfa vpn lan
    wan dns saas iaas iot cpu gpu ram ssd pdf csv xls usd eur gbp chf usa emea apac amer tbd tbc tba esg ipo
    llc ltd plc inc
    and the for net new all any are but can day due end few get has her him his how its key let low man may not now
    off old one our out own per put run say see set she sum tax too top two use via was way who why yes yet age aid
    aim air art ask bad bag bar bed bid big bit box boy bus buy car cut dry ear eat egg eye fan far fat fee fit fix fly
    fun gap gas gun hat hit hot ice ill job joy lab law lay leg lie lot map max mix mod oil pay pen pet pin pop pro raw
    red row sea sir six sky son tea ten tie tip toy try war web win zip asap info data team plan base core care cash
    cost risk sale task test tool unit user work""".split())


def short_forms(name: Any) -> List[str]:
    """cg293: the other ways a company's own name names it, from the name alone:
    "Larch Enrollment Solutions LLC (LES)" -> "Larch Enrollment Solutions LLC", "LES"; and the initials of
    a name of three or more words ("Larch Enrollment Solutions" -> "LES"). A bracket that only says "the
    Company" or "the Target" gives nothing. Without this, documents that call the subject by its short name
    were set aside as another company's, and the page was written from what was left."""
    n = clean_name(name)
    out: List[str] = []
    base = n
    m = _PAREN.match(n)
    if m:
        base = m.group(1).strip(" ,;")
        par = _PAREN_LEAD.sub("", m.group(2).strip(" \"'“”‘’")).strip(" \"'“”‘’")
        out.append(base)
        if par and len(par) <= 40 and not any(t in _PAREN_GENERIC or t.rstrip('s') in _PAREN_GENERIC or t[:-3] + 'y' in _PAREN_GENERIC for t in tokens(par)) and len(tokens(par)) <= 3:
            out.append(par)
    core = [t for t in tokens(base) if t not in LEGAL]
    if len(core) >= 3 and all(t[:1].isalpha() for t in core):
        ini = "".join(t[0] for t in core if t not in ("and", "of", "the", "for", "de", "du", "der", "und", "et"))
        if len(ini) >= 3 and ini.casefold() not in _INITIALS_COMMON:          # cg295
            out.append(ini.upper())
    return [x for x in out if x and key_of(x)]


def _forms(name: str, extra: List[str]) -> List[str]:
    """The name, its form without legal suffixes (a match on tokens already ignores them), its own short
    forms (cg293: a short name in brackets, its initials) and what the person adds. Hyphens, spaces and
    joined forms are the matcher's."""
    out = []
    for n in [name] + short_forms(name) + [f for e in extra for f in [e] + short_forms(e)]:
        if n and key_of(n) not in {key_of(x) for x in out}:
            out.append(n)
    return out


def same_company(a: Any, names: Iterable[Any]) -> bool:
    """Is the company `a` one of `names` (equal after folding and without legal suffixes, or `a`
    starts with one of them: "Larch Parking B.V. (the Company)")?"""
    ka = key_of(a)
    if not ka:
        return False
    nk = [key_of(n) for n in names if key_of(n)]
    if ka in nk:
        return True
    fa = fold(a)
    rx = matcher(names)
    m = rx.match(fa) if rx else None
    if not m:
        return False
    # cg293: a short form of a few letters ("LES") is the same company only as the whole name, before a legal
    # suffix or before a bracket: "LES Logistics" is somebody else
    if len(m.group(0)) <= 4:
        rest = fa[m.end():].lstrip(" ,.")
        if rest and not rest.startswith("(") and any(t not in LEGAL for t in tokens(rest)):
            return False
    return True


# ── which company a document is about ─────────────────────────────────────────────────────

def _title(head: str) -> str:
    for ln in str(head or "").splitlines()[:40]:
        s = ln.strip().lstrip("#").strip()
        if s:
            return s[:200]
    return ""


def _stem(name: str) -> str:
    n = str(name or "").replace("\\", "/").rsplit("/", 1)[-1]
    return re.sub(r"\.[A-Za-z0-9]{1,5}$", "", n)


# cg213: words that end a company name in a document's title ("Birch Logistics Technology Report":
# the name is "Birch Logistics"). A name is taken only up to the first of them.
_DOC_WORDS = frozenset("""report reports presentation deck memorandum memo overview assessment review summary analysis
study letter agenda minutes notes note list model plan paper brief briefing profile benchmark benchmarking
due diligence technology it tech cyber digital financial finance commercial legal tax esg operational
operating business strategy market competitive management information confidential vendor quality
earnings data room request process engagement statement work scope proposal contract agreement
annual quarterly monthly weekly interim half-year final draft version update status progress
transcript call meeting session workshop interview teaser cim ddr dd fdd cdd tdd ldd
product products staffing hiring recruitment organization organisation roadmap architecture integration""".split())
_CAP_WORD = re.compile(r"^[A-Z][A-Za-z0-9&'-]*$")


# cg295: words of a software product's or tool's name, an adviser's, and a working file's title
_TOOL_WORDS = frozenset("""cloud chat sheets sheet docs doc drive mail email meet meetings teams office suite app apps
    platform portal online cost costs billing console studio workspace crm erp hub connect desk scan code repo git
    analytics bi""".split())
_ADVISER_WORDS = frozenset("""llp law legal lawyers attorneys solicitors advisory advisors advisers adviser advisor consulting
    consultants partners bank banking securities capital accountants audit""".split())
_WORKING_FILE_WORDS = frozenset("""notes minutes transcript meeting call calls model export guide instructions submission
    how howto invoice cost costs""".split())

# cg238: a division, segment or business unit named in a title ("Hazel Bakery Division Report")
_DIVISION_WORDS = frozenset("""division divisions divisional segment segments unit units branch arm subsidiary affiliate
bereich sparte geschaeftsbereich geschäftsbereich division filiale branche""".split())

# cg238: ordinary function words that name a department, never a division's company
_FUNCTION_WORDS = frozenset("""sales finance operations operational marketing production procurement purchasing logistics engineering
research service services customer customers support retail wholesale manufacturing quality legal compliance administration
product products corporate regional domestic commercial industrial technical technology it hr people strategy planning
innovation development supply chain after aftermarket spare parts distribution""".split())

# cg217: documents that name a counterparty by nature are never set aside for it
_COUNTERPARTY_DOC = re.compile(
    r"(?i)(?<![^\W_])(?:contracts?|agreements?|orders?|purchase|invoices?|letters?|e-?mails?|mail|proposals?|"
    r"quotations?|quotes?|offers?|sow|statements? of works?|engagement|nda|terms|"
    r"vertrag|vertr\w+ge|rahmenvertrag|bestellung|auftrag|rechnung|angebot|brief|schreiben|"
    r"contrats?|commandes?|factures?|devis|lettre|accord)(?![^\W_])")


def counterparty_document(doc: Dict[str, Any]) -> bool:
    """A contract, agreement, order, invoice, letter, e-mail, proposal or statement of work, by its
    file name or title words."""
    head = str(doc.get("head") or "")[:HEAD_CHARS]
    return bool(_COUNTERPARTY_DOC.search(_stem(doc.get("name") or doc.get("doc_id")) + " \n " + _title(head)))


LEARN_MIN_TITLED = 2     # cg294: a name that STARTS the file name or title is written at least this often in the opening


def title_company(doc: Dict[str, Any], subj: Optional[Dict[str, Any]], project: Any = "", subj_rx=None,
                  titled: bool = False, advisers: Iterable[Any] = ()) -> Optional[str]:
    """cg213/cg217: the company an UNCLASSED document is about, learned from the document alone. All
    of: its title or file name starts with a company name (two or more capitalised words up to the
    first document word, "Birch Logistics Technology Report" -> "Birch Logistics"); the subject (any
    form) is named nowhere in the file name, title or opening text; the name is written at least 5
    times in the opening text; and the document is not a contract, agreement, order, invoice,
    letter, e-mail, proposal or statement of work. None otherwise.
    cg294 `titled`: the document's own title or file name starts with the company name, so the name needs be written
    only `LEARN_MIN_TITLED` times, but it is never the adviser's own name (`advisers`) and its first word is no
    ordinary or function word ("Fiscal Year Budget")."""
    if subj is None:
        return None
    rx = subj_rx if subj_rx is not None else matcher(subj["names"])
    head = str(doc.get("head") or "")[:HEAD_CHARS]
    if counterparty_document(doc) or names_subject(doc, rx) or count(fold(head), rx):
        return None
    for raw in (_title(head), re.sub(r"[_]+", " ", _stem(doc.get("name") or doc.get("doc_id")))):
        words = [w for w in re.split(r"[\s]+", raw.strip()) if w]
        name: List[str] = []
        division = False
        for w in words:
            lw = fold(w).strip(".,:;()")
            if lw in _DIVISION_WORDS:                 # cg238: "Hazel Bakery Division": the division is the name's end
                division = True
                break
            if lw in _DOC_WORDS or not _CAP_WORD.match(w.strip(".,:;()")):
                break
            name.append(w.strip(".,:;()"))
            if len(name) >= 4:
                break
        core = [w for w in name if fold(w) not in LEGAL]
        if division and all(fold(w) in _FUNCTION_WORDS or fold(w) in _ORDINARY for w in core):
            continue                                 # "Sales Division Review", "Finance Division": a department, not a company
        single = division and len(core) == 1 and len(fold(core[0])) >= 4 and fold(core[0]) not in _ORDINARY
        if single and any(fold(core[0]) in tokens(n) for n in subj["names"]):
            continue                                 # cg239: "Pumps Division" of "Birchfield Pumps": the subject's own division
        if (len(core) < 2 and not single) or (fold(core[0]) in _ORDINARY and not (division and len(core) >= 2)):
            continue
        cand = " ".join(name) + (" division" if division and single else "")
        if same_company(cand, subj["names"]) or is_code_name(cand, project) or family(cand, subj):
            continue
        if titled and (division or len(core) < 2 or fold(core[0]) in _FUNCTION_WORDS or any(same_company(cand, [a]) or family(cand, {"names": [a]})
                                                              for a in advisers if clean_name(a))):
            continue
        # cg295: on the weaker evidence of a title alone, a software product or tool ("Cloudberry Cloud Cost Report",
        # "Sorrel Chat Meeting Notes", "Bramble Sheets Model") or an adviser, law firm or bank ("Hornbeam Partners Legal
        # Due Diligence Findings") is never the company a document is about; nor is a working file (notes, a model, an
        # export, a guide) the company's own tool wrote
        if titled and (any(fold(w) in _TOOL_WORDS or fold(w) in _ADVISER_WORDS for w in name)
                       or any(fold(w).strip(".,:;()") in _WORKING_FILE_WORDS for w in words)):
            continue
        n = len(re.findall(r"(?<![^\W_])" + r"[\s\-_]*".join(re.escape(w) for w in core) + r"(?![^\W_])", head))
        if n >= (LEARN_MIN_TITLED if titled else LEARN_MIN):
            return cand
    return None


def group_documents(reg: List[Dict[str, Any]], parent_names: Iterable[Any], subj: Optional[Dict[str, Any]]) -> set:
    """cg238: the documents ABOUT THE PARENT GROUP: the parent's name is in the file name or title and the
    subject's is in neither (and it is no contract, letter, proposal or statement of work). The group's
    annual report is not set aside (it holds true facts about the deal: the seller, advisers, dates), but
    its group-wide and other-division figures never feed the company's tiles, P&L, sites, headcount or
    systems. Never a document naming the subject."""
    names = [n for n in parent_names if clean_name(n)]
    if not names or subj is None:
        return set()
    forms: List[str] = []
    for n in names:
        toks = tokens(n)
        forms.append(n)
        if len(toks) >= 2 and len(toks[0]) >= 4 and toks[0] not in _ORDINARY:
            forms.append(toks[0] + " group")
            forms.append(toks[0] + " holding")
    subj_rx = matcher(subj["names"])
    parent_rx = matcher(forms)
    out = set()
    for d in reg:
        nt = fold(_stem(d.get("name") or d.get("doc_id")) + " \n " + _title(str(d.get("head") or "")[:HEAD_CHARS]))
        if parent_rx is None or not count(nt, parent_rx) or count(nt, subj_rx) or counterparty_document(d):
            continue
        out.add(d["doc_id"])
    return out


def cheap(doc: Dict[str, Any], subj_rx, others: Dict[str, Tuple[str, "re.Pattern[str]"]]
          ) -> Tuple[str, Optional[str]]:
    """(about, other company's name) by file name, title and opening text. Deterministic, no model."""
    if subj_rx is None and not others:
        return "unknown", None
    head = str(doc.get("head") or "")[:HEAD_CHARS]
    nt = fold(_stem(doc.get("name") or doc.get("doc_id")) + " \n " + _title(head))
    op = fold(head)
    if others:
        subj_in_nt = count(nt, subj_rx) > 0
        # cg203: the subject's own mentions are blanked before another company's name is counted, so
        # a name sharing a word with the subject ("Parking Holdings") is never counted inside it; and
        # a document naming the subject in its file name or title (a benchmark) is never set aside
        nt_o = subj_rx.sub(" ", nt) if subj_rx is not None else nt
        op_o = subj_rx.sub(" ", op) if subj_rx is not None else op
        if not subj_in_nt:
            for _k, (disp, rx) in others.items():
                if count(nt_o, rx):
                    return "other", disp
            n_subj = count(op, subj_rx)
            best = max(((count(op_o, rx), disp) for _k, (disp, rx) in others.items()), default=(0, None),
                       key=lambda x: x[0])
            if best[0] >= OTHER_MIN and best[0] >= OTHER_RATIO * n_subj:
                return "other", best[1]
    if subj_rx is not None and (count(nt, subj_rx) or count(op, subj_rx)):
        return "subject", None
    return "unknown", None


def names_subject(doc: Dict[str, Any], subj_rx) -> bool:
    """The subject is named in the document's file name or title."""
    if subj_rx is None:
        return False
    head = str(doc.get("head") or "")[:HEAD_CHARS]
    return count(fold(_stem(doc.get("name") or doc.get("doc_id")) + " \n " + _title(head)), subj_rx) > 0


class Context:
    """What one build knows about the subject: `subject`, `about` {doc_id: {about, company?}},
    `others` {key: display name}, `names_subject` {doc ids naming the subject in file name or title}."""

    def __init__(self, subject, about, others, named):
        self.subject, self.about, self.others, self.named = subject, about, others, named
        self.group: set = set()          # cg238: documents about the parent group (not set aside; their figures never feed the page)

    def kind(self, doc_id: str) -> str:
        return (self.about.get(doc_id) or {}).get("about") or "unknown"

    def mark_comparison(self, found: Dict[str, Dict[str, Any]], decided: Iterable[str] = ()) -> None:
        """cg228: documents that compare several companies are set aside like another company's
        (`compares` true, company "several companies"); the person's word per document stays."""
        for did, v in found.items():
            if (self.about.get(did) or {}).get("by") == "you" or did in set(decided):
                continue
            self.about[did] = {"about": "other", "company": COMPARES, "by": "documents", "compares": True,
                               "how": v.get("how")}

    def mark_market(self, found: Dict[str, Dict[str, Any]], decided: Iterable[str] = ()) -> None:
        """cg242: published market research is set aside like another company's (`market` true, company
        "the market"); the person's word per document stays."""
        for did, v in found.items():
            if (self.about.get(did) or {}).get("by") == "you" or did in set(decided):
                continue
            self.about[did] = {"about": "other", "company": MARKET, "by": "documents", "market": True,
                               "how": v.get("how")}

    def other_ids(self) -> set:
        return {d for d, v in self.about.items() if v.get("about") == "other"}

    def table_excluded(self) -> set:
        """Documents whose TABLES never feed the page: another company's, and the parent group's (cg238)."""
        return self.other_ids() | set(self.group)


def analyse(reg: List[Dict[str, Any]], recs: Dict[str, Dict[str, Any]], person_subject,
            person_docs: Dict[str, Dict[str, Any]], project: Any = "",
            metas: Optional[List[Dict[str, Any]]] = None,
            extra_others: Iterable[Any] = ()) -> Context:
    """`reg`: every current document ({doc_id, name, head}). `recs`: {doc_id: answers record}: the
    `company_name` answers. `metas`: the key documents' {doc_id, name, role, priority} in order (when
    None, every document of `reg` with an answer, by its file name's role). `person_docs`: the
    person's word per document {doc_id: {about, company}}."""
    from . import keydocs as K
    by_id = {d["doc_id"]: d for d in reg}
    if metas is None:
        metas = []
        for d in reg:
            if d["doc_id"] in recs:
                role, _s = K.role_of(d["name"], d.get("head") or "")
                metas.append({"doc_id": d["doc_id"], "name": d["name"], "role": role,
                              "priority": K.ROLES[role]["priority"] if role else K.GENERAL_PRIORITY})
    metas = [{**m, "company": company_of(recs.get(m["doc_id"]))} for m in metas]
    # a document the person says is about another company is not the subject's source
    pd = person_docs or {}
    metas_for_subject = [m for m in metas if (pd.get(m["doc_id"]) or {}).get("about") != "other"]
    subj = subject_of(metas_for_subject, person_subject, project)
    subj_rx = matcher(subj["names"]) if subj else None
    others: Dict[str, Tuple[str, Any]] = {}
    parent = parent_names(recs)                    # cg238: the seller / parent group is not "another company"
    advisers = adviser_names(recs)                 # cg294: nor is the adviser (a document titled with the adviser's own name)
    group_ids: set = set()

    def add_other(name: Any) -> None:
        k = key_of(name)
        if not k or k in others or len(others) >= OTHERS_MAX:
            return
        if parent and same_company(name, parent):
            return
        if subj and same_company(name, subj["names"]):
            return
        if is_code_name(name, project) or family(name, subj):
            return
        forms = [name]
        toks = tokens(name)
        first = toks[0] if toks else ""
        # another company's brand word alone ("Alder" for "Alder Mobility") also names its documents,
        # unless it is the subject's own first word or a common word
        subj_words = {t for n in (subj["names"] if subj else []) for t in tokens(n)}
        if len(toks) >= 2 and len(first) >= 4 and first not in subj_words and first not in _ORDINARY:
            forms.append(first)
        rx = matcher(forms)
        if len(toks) == 1 and toks[0] in _ORDINARY:
            # cg203: "December Holdings" is matched whole, never as the ordinary word "december"
            full = re.findall(r"[^\W_]+", re.sub(r"(?<=\w)\.(?=\w)|\.(?=\s|$)", "", fold(name)))
            rx = re.compile(r"(?<![^\W_])" + r"[\s\-_‐-―]*".join(re.escape(t) for t in full) + r"(?![^\W_])") \
                if len(full) >= 2 else None
        if rx is not None:
            others[k] = (clean_name(name), rx)

    if subj:
        for m in metas:
            if m.get("company") and not same_company(m["company"], subj["names"]) and \
                    (pd.get(m["doc_id"]) or {}).get("about") != "subject":
                add_other(m["company"])
    for v in pd.values():
        if v.get("about") == "other" and v.get("company"):
            add_other(v["company"])
    for n in extra_others or ():          # cg318: a name the person said is not about this company
        add_other(n)
    answered = {m["doc_id"]: m["company"] for m in metas if m.get("company")}
    about: Dict[str, Dict[str, Any]] = {}
    named = set()
    for d in reg:
        did = d["doc_id"]
        if names_subject(d, subj_rx):
            named.add(did)
        w = pd.get(did)
        if w and w.get("about") in ("subject", "other"):
            about[did] = {"about": w["about"], **({"company": w["company"]} if w.get("company") else {}),
                          "by": w.get("by") or "you"}      # cg332: "re-reading" for a value it earned
            continue
        if subj is None:
            continue
        comp = answered.get(did)
        if comp and (is_code_name(comp, project) or family(comp, subj)):
            comp = None                    # cg203: the deal's code name or the subject's own group: read as below
        if comp:
            if same_company(comp, subj["names"]):
                about[did] = {"about": "subject", "by": "documents"}
            elif parent and same_company(comp, parent):
                group_ids.add(did)             # cg238: the parent's own document: kept, but its figures are not the company's
            else:
                about[did] = {"about": "other", "company": comp, "by": "documents"}
            continue
        a, c = cheap(d, subj_rx, others)
        if a == "unknown" and did not in answered:
            # cg217: a name learned from the document alone sets aside THIS document only, and only
            # on strong evidence (never by a first word, never another document)
            learned = title_company(d, subj, project, subj_rx) or \
                title_company(d, subj, project, subj_rx, titled=True, advisers=advisers)   # cg294
            if learned:
                a, c = "other", learned
        if a != "unknown":
            about[did] = {"about": a, **({"company": c} if c else {}), "by": "documents"}
    for k, v in list(about.items()):          # an "other" with no name takes the best known one
        if v["about"] == "other" and not v.get("company"):
            v.pop("company", None)
    ctx = Context(subj, about, {k: disp for k, (disp, _rx) in others.items()}, named)
    ctx.group = (group_ids | group_documents(reg, parent, subj)) - ctx.other_ids()
    return ctx


def parent_names(recs: Dict[str, Dict[str, Any]]) -> List[str]:
    """The seller / parent the key documents name (`owner_seller` answers)."""
    out: List[str] = []
    for rec in (recs or {}).values():
        for a in (rec or {}).get("answers") or []:
            if a.get("id") == "owner_seller":
                v = clean_name(a.get("value"))
                if v and len(v) <= 80 and key_of(v) not in {key_of(x) for x in out}:
                    out.append(v)
    return out


def adviser_names(recs: Dict[str, Dict[str, Any]]) -> List[str]:
    """cg294: the advisers the key documents name (`advisers` answers)."""
    out: List[str] = []
    for rec in (recs or {}).values():
        for a in (rec or {}).get("answers") or []:
            if a.get("id") == "advisers":
                v = clean_name(a.get("name") or a.get("value"))
                if v and len(v) <= 80 and v not in out:
                    out.append(v)
    return out


def other_companies(ctx: Context, names: Dict[str, str]) -> List[Dict[str, Any]]:
    """[{name, documents: [{doc_id, name}]}] the documents set aside, one entry per company."""
    groups: Dict[str, Dict[str, Any]] = {}
    for did, v in sorted(ctx.about.items()):
        if v.get("about") != "other":
            continue
        comp = v.get("company") or "another company"
        g = groups.setdefault(key_of(comp) or comp, {"name": comp, "documents": [],
                                                      **({"compares": True} if v.get("compares") else {}),
                                                      **({"market": True} if v.get("market") else {})})
        g["documents"].append({"doc_id": did, "name": names.get(did) or did,
                               **({"why": f"about another company ({comp})"} if v.get("company") and not v.get("market")
                                  and not v.get("compares") and v.get("by") != "re-reading" else {}),
                               **({"why": f"set aside: re-reading found it is about {comp}", "by": "re-reading"}
                                  if v.get("by") == "re-reading" else {})})
    return sorted(groups.values(), key=lambda g: (-len(g["documents"]), g["name"]))


def stored_about(ctx: Context) -> Dict[str, Dict[str, Any]]:
    """What the base keeps: the documents known to be about the subject or another company."""
    return {d: dict(v) for d, v in ctx.about.items()}
