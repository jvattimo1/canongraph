"""cg228 item 4 - a study that compares several companies is not the company's own document.

A benchmark, peer comparison, market study or league table presents OTHER companies side by side (the
subject may be one column among them, or absent). It is classed as a COMPARISON document on strong
evidence only, one of:

  tables   at least half of the document's tables (and at least one) put three or more distinct
           company names side by side, none or one of them the subject: as the column heads of a
           table whose rows are measures (revenue, margin, headcount ...), or as the first column of a
           table headed company / peer / competitor / operator ... that has a numeric column;
  title    its file name or title says benchmark / peer group / comparison / market study / league
           table (German, French words too) AND at least two other companies are each named at least
           three times in its opening text.

cg232: a table counts only where its headers, sheet or caption, or the document's title, say comparison
(peer, competitor, benchmark ...), and never where they say the names are the subject's own customers,
vendors, shareholders, subsidiaries, a consolidation or advisers, or the document is a teaser.

Never classed: a document that has a key-document role by its name (an information memorandum, a model,
a due diligence report ...), a contract / letter / proposal, a document the person decided about, or a
report ABOUT the subject that mentions competitors in a paragraph (no table of them, no such title).

A document so classed is set aside like one about another company (`subject.Context.about`, `compares`
true): never a key document, its tables never feed the P&L, the sites, the vendors or the measures, and
the person has the same way back ("this is about <subject>").
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from . import subject as SJ

MIN_NAMES = 3
TABLE_SHARE = 0.5
TITLE_MIN = 3                     # each of two other companies, this often in the opening text

_TITLE = re.compile(
    r"(?i)(?<![^\W_])(?:benchmark\w*|peer[- ]?(?:group|set|comparison|review|analysis|study)?|peers|comparison|comparative|"
    r"compared|league tables?|market (?:study|survey|overview|landscape)|competitor (?:landscape|analysis|comparison)|"
    r"vergleich\w*|marktstudie|marktuebersicht|marktubersicht|branchenvergleich|etalonnage|comparatif|etude de marche|"
    r"panorama du marche)(?![^\W_])")
_PEER_HEAD = {"company", "companies", "peer", "peers", "competitor", "competitors", "player", "players", "operator",
              "operators", "firm", "firms", "group", "benchmark", "unternehmen", "wettbewerber", "anbieter",
              "gesellschaft", "societe", "entreprise", "concurrent", "concurrents", "acteur"}
# cg232: a table of company names is the subject's own list (customers, vendors, subsidiaries, a
# consolidation, advisers) far more often than a comparison. Only a word that says COMPARISON - in the
# table's headers, its sheet or caption, or the document's title - lets a table count, and a word that
# says the names are the subject's own counterparties or subsidiaries stops it.
_CMP_WORD = re.compile(
    r"(?i)(?<![^\W_])(?:peers?|peer[- ]?(?:group|set|median|average|mean)|competitors?|competition|competitive|"
    r"benchmark\w*|comparables?|comps|comparison|league|wettbewerb\w*|vergleich\w*|concurren\w*|comparatif\w*|"
    r"etalonnage|pairs)(?![^\W_])")
_OWN_WORD = re.compile(
    r"(?i)(?<![^\W_])(?:customers?|clients?|accounts?|vendors?|suppliers?|contractors?|subcontractors?|contracts?|"
    r"spend|purchases?|shareholders?|shareholding|ownership|owned|stake|equity|investors?|entit(?:y|ies)|"
    r"subsidiar\w*|legal|consolidat\w*|eliminations?|intercompany|segments?|divisions?|business units?|"
    r"advis[eo]rs?|counsel|role|contact|lessors?|landlords?|tenants?|partners?|resellers?|distributors?|"
    r"kunden?|lieferant\w*|beteiligung\w*|tochter\w*|gesellschafter|konsolid\w*|fournisseurs?|filiales?|"
    r"teaser|factsheet|fact sheet|one[- ]pager|investment summary|executive summary)(?![^\W_])")
_LEGAL = re.compile(r"(?i)\b(?:gmbh|ag|plc|b\.?v\.?|n\.?v\.?|inc\.?|ltd\.?|limited|llc|s\.?a\.?|sarl|s\.?p\.?a\.?|oy|a/s|ab|"
                    r"kg|se|corp\.?|corporation|holdings?|group|co\.)$")
_LEGAL_NAME = re.compile(
    r"\b([A-Z][\w&'-]+(?:\s+[A-Z][\w&'-]+){0,3}\s+(?:GmbH|AG|plc|PLC|B\.?V\.?|N\.?V\.?|Inc\.?|Ltd\.?|Limited|LLC|S\.?A\.?|"
    r"SARL|S\.?p\.?A\.?|Oy|A/S|AB|KG|SE|Corp\.?|Corporation|Holdings?))\b")
_METRIC = frozenset("""revenue revenues sales turnover ebitda ebit margin margins growth employees headcount fte profit
income cost costs capex assets debt leverage multiple multiples ratio ratios share market cagr return roce roe
umsatz ergebnis marge wachstum mitarbeiter kosten gewinn chiffre affaires resultat croissance effectifs
net gross operating total average mean median""".split())
_STOP = frozenset("""total average mean median peer peers group metric metrics measure measures item items unit units year years
period periods note notes source sources comparison benchmark overview summary subject target company companies
ratio ratios delta change vs versus rank ranking rest other others all n/a na tbd q1 q2 q3 q4 h1 h2 fy ltm yoy
revenue sales ebitda margin growth employees headcount profit income cost costs capex assets debt""".split())
_ORD = SJ._ORDINARY


def _toks(s: Any) -> List[str]:
    return re.findall(r"[^\W_]+", SJ.fold(s))


def company_like(v: Any) -> bool:
    """A cell that reads as a company's name: up to 6 words, capitalised, not a measure, period or
    number; a legal form makes it one, else two capitalised words or one distinctive capitalised word."""
    t = " ".join(str(v if v is not None else "").split())
    if not t or len(t) > 60 or len(t.split()) > 6 or sum(c.isdigit() for c in t) * 3 > len(t):
        return False
    ws = t.split()
    low = _toks(t)
    if not low or any(w in _STOP or w in _METRIC for w in low) and len(low) == 1:
        return False
    if re.match(r"^(?:fy|q[1-4]|h[12]|ltm|cy)?\s*'?\d", SJ.fold(t)) or not ws[0][:1].isupper():
        return False
    if _LEGAL.search(t):
        return True
    caps = [w for w in ws if w[:1].isupper()]
    if len(ws) >= 2 and len(caps) == len(ws) and not any(w in _METRIC or w in _STOP for w in low):
        return True
    return len(ws) == 1 and len(t) >= 4 and low[0] not in _ORD and not t.isupper() and t.isalpha()


def _is_subject(name: str, rx) -> bool:
    return rx is not None and SJ.count(SJ.fold(name), rx) > 0


def _numeric(vals: Iterable[Any]) -> bool:
    v = [x for x in vals if x not in (None, "")]
    return bool(v) and sum(1 for x in v if re.search(r"\d", str(x))) * 2 >= len(v)


def table_names(conn, t: Dict[str, Any], TS, TP, titled: bool = False, doc_name: str = "") -> Tuple[Set[str], str]:
    """(company names side by side in the table, 'heads' | 'rows' | ''). `titled`: the document's
    title says comparison (`title_hit`). cg232: without a comparison word in the table's headers,
    sheet or caption, or in the title, no table counts; with a word naming the subject's own
    counterparties or subsidiaries (customer, vendor, subsidiary, consolidation ...), none does."""
    cols = t.get("columns") or []
    if len(cols) < 3 or int(t.get("row_count") or 0) < 2:
        return set(), ""
    first = cols[0]
    lab = lambda c: str(c.get("label") or c["name"])             # noqa: E731
    heads_txt = [lab(first)] + [lab(c) for c in cols[1:] if not company_like(lab(c))]   # a company's own name says nothing
    around = " \n ".join(SJ.fold(x) for x in heads_txt + [t.get("sheet"), t.get("title"), t.get("caption"),
                                                           SJ._stem(doc_name)] if x)
    if _OWN_WORD.search(around) or not (titled or _CMP_WORD.search(around)):
        return set(), ""
    try:
        has_kind = TS._has_kind(conn, t["sql_name"])
        w = f' WHERE "{TP.KIND_COLUMN}" IS NULL' if has_kind else ""
        rows = conn.execute(f'SELECT "{first["name"]}" FROM "{t["sql_name"]}"{w} LIMIT 80').fetchall()
    except Exception:  # noqa: BLE001 - a table that cannot be read gives no evidence
        return set(), ""
    labels = [str(r[0]) for r in rows if r[0] not in (None, "")]
    # rows of companies: the first column is headed as a list of companies and the rest holds figures
    numeric_cols = [c for c in cols[1:] if str(c.get("type") or "").upper() in ("REAL", "INTEGER")]
    if set(_toks(lab(first))) & _PEER_HEAD and numeric_cols:
        names = {SJ.fold(x): x for x in labels if company_like(x)}
        if len(names) >= MIN_NAMES and len(names) * 2 >= len(set(labels)):
            return set(names.values()), "rows"
    # companies as heads: the row labels are measures
    heads = [lab(c) for c in cols[1:]]
    named = [h for h in heads if company_like(h)]
    measures = sum(1 for x in labels if set(_toks(x)) & _METRIC)
    if len(named) >= MIN_NAMES and len(named) * 2 >= len(heads) and measures >= 1:
        return set(named), "heads"
    return set(), ""


def title_hit(doc: Dict[str, Any]) -> bool:
    head = str(doc.get("head") or "")[:SJ.HEAD_CHARS]
    return bool(_TITLE.search(SJ._stem(doc.get("name") or doc.get("doc_id")) + " \n " + SJ._title(head)))


def other_names_in(head: str, known: Iterable[str], subj_rx) -> Dict[str, int]:
    """{company name: times written} for the legal-form names and the known other companies."""
    counts: Dict[str, int] = {}
    for m in _LEGAL_NAME.finditer(head):
        n = " ".join(m.group(1).split())
        if _is_subject(n, subj_rx):
            continue
        core = " ".join(n.split()[:-1]) or n
        counts[core] = counts.get(core, 0) + len(re.findall(r"(?<![^\W_])" + re.escape(core) + r"(?![^\W_])", head))
    for k in known:
        if _is_subject(k, subj_rx):
            continue
        c = len(re.findall(r"(?<![^\W_])" + re.escape(k) + r"(?![^\W_])", head, re.I))
        if c:
            counts[k] = max(counts.get(k, 0), c)
    return counts


def find(store, reg: List[Dict[str, Any]], subj: Optional[Dict[str, Any]], known_others: Iterable[str] = (),
         skip: Iterable[str] = (), project: Any = "") -> Dict[str, Dict[str, Any]]:
    """{doc_id: {"how": "tables" | "title", "names": [...]}} of the documents that compare several
    companies. `skip`: documents the person decided about. Never raises."""
    from . import keydocs as K
    from ..tabular import project as TP, service as TS
    skip = set(skip)
    rx = SJ.matcher(subj["names"]) if subj else None
    out: Dict[str, Dict[str, Any]] = {}
    tables: Dict[str, List[Dict[str, Any]]] = {}
    conn_ctx = None
    try:
        if TS.supports_tables(store):
            TS._schema_once(store)
            conn_ctx = TS.read_conn(store)
    except Exception:  # noqa: BLE001
        conn_ctx = None
    cats: Dict[str, List[Dict[str, Any]]] = {}
    conn = None
    try:
        if conn_ctx is not None:
            conn = conn_ctx.__enter__()
            for t in TP.catalog(conn):
                if not t.get("hidden"):
                    cats.setdefault(t["doc_id"], []).append(t)
        for d in reg:
            did = d["doc_id"]
            if did in skip or SJ.counterparty_document(d):
                continue
            role, _s = K.role_of(d.get("name") or "", d.get("head") or "")
            if role:
                continue
            tabs = [t for t in cats.get(did, []) if int(t.get("row_count") or 0) >= 2]
            titled = title_hit(d)
            good: List[Set[str]] = []
            if conn is not None:
                for t in tabs:
                    names, how = table_names(conn, t, TS, TP, titled, d.get("name") or "")
                    if names and sum(1 for n in names if _is_subject(n, rx)) <= 1 and len(names) >= MIN_NAMES:
                        good.append(names)
            if good and len(good) * 2 >= len(tabs):
                out[did] = {"how": "tables", "names": sorted(set().union(*good))[:12]}
                continue
            if titled and not _OWN_WORD.search(SJ.fold(SJ._stem(d.get("name") or ""))):
                head = str(d.get("head") or "")[:SJ.HEAD_CHARS]
                cnt = other_names_in(head, known_others, rx)
                big = sorted(n for n, c in cnt.items() if c >= TITLE_MIN)
                if len(big) >= 2:
                    out[did] = {"how": "title", "names": big[:12]}
    except Exception:  # noqa: BLE001 - a store that cannot be read gives no comparison documents
        return out
    finally:
        if conn_ctx is not None:
            try:
                conn_ctx.__exit__(None, None, None)
            except Exception:  # noqa: BLE001
                pass
    return out
