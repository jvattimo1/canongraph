"""cg213 - vendor and contract lists read from the project's TABLES (no model call), as the P&L
(`pnl.py`) and the sites (`sites.py`) are.

A table is a CONTRACT LIST when its headers say vendor / supplier / contract / agreement (a name
column) and it has an amount column (annual cost, fee, spend, value) and / or an end date column
(renewal, end, expiry, term). Each row gives {vendor, what, annual cost (number, unit), renewal or
end date} with the citation of its cells. A table whose name column says customer / client, or that
has a revenue column, is a CUSTOMER list (not read here as vendors); a table about another company
(`excluded_docs`) or an older version of a document (`older_docs`) is never read. The application
list (a "Vendor" column with no amount and no end date) is not a contract list.

`find(store, ...)` -> {"vendors": [row], "customers": [row], "tables": n}; a row has the shape of a
fact-sheet table row ({fid, fields, quote, doc_id, document, where, unit?, cells}) so the page
treats it as any other. `merge_vendors(prose_rows, rows)`: the same vendor is one row, the table's
figures win.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Sequence

MAX_ROWS = 80
MAX_READ = 400

_VENDOR = {"vendor", "vendors", "supplier", "suppliers", "contractor", "contractors", "provider", "providers",
           "counterparty", "lieferant", "lieferanten", "fournisseur", "fournisseurs", "licensor",
           "proveedor", "proveedores", "fornitore", "fornitori", "contraparte", "controparte"}
_CONTRACT = {"contract", "contracts", "agreement", "agreements", "vertrag", "vertraege", "vertrage",
             "contrat", "contrats", "contrato", "contratos", "contratto", "contratti"}
_CUSTOMER = {"customer", "customers", "client", "clients", "kunde", "kunden", "cliente", "clientes", "clienti", "revenue", "revenues",
             "turnover", "sales", "umsatz"}
_AMOUNT = {"cost", "costs", "amount", "spend", "fee", "fees", "price", "value", "annual", "acv", "tcv",
           "kosten", "betrag", "eur", "usd", "gbp", "chf", "cout", "montant", "coste", "costo", "importe", "importo"}
_END = {"renewal", "renewals", "end", "expiry", "expiration", "expires", "expire", "term", "terminates",
        "termination", "until", "ablauf", "verlaengerung", "echeance", "enddate", "vertragsende", "laufzeitende", "vencimiento", "renovacion", "scadenza", "rinnovo", "fin"}
# cg214: an amount is an ANNUAL cost only when its header (or the table's title) says so: an invoice
# amount, a total contract value, a monthly fee or a unit price is not a yearly figure
_ANNUAL = re.compile(r"\b(?:annual|annually|yearly|p a|pa|per annum|per year|a year|acv|arr|"
                     r"jahrlich\w*|jaehrlich\w*|pro jahr|annuel\w*|par an)\b")
# cg238: a notice date or deadline, an automatic-renewal flag and a renewal PERIOD are not the end of the term
_NOT_END = {"notice", "kuendigung", "kundigung", "kuendigungsfrist", "preavis", "deadline", "auto", "automatic",
            "automatically", "automatische", "period", "months", "years", "flag", "tacit", "tacite"}
_CUSTOMER_STEMS = ("customer", "client", "kunde", "cliente", "clienti")
# the name column of a CUSTOMER list: exactly a customer / client / account name, never "Customer segment"
_CUST_NAME = re.compile(r"^(?:(?:top|key|major|largest|end|named|main)\s+)?(?:customers?|clients?|kunden?|accounts?|company|companies|"
                        r"kundenname|client name)(?:\s+name)?$|^name(?: of (?:the )?(?:customers?|clients?))?$|^nom du client$|^cliente$|^nombre del cliente$")
# a column that says WHICH SIDE a contract is on, and what its values say
_SIDE_HEAD = {"type", "category", "direction", "kind", "role", "relationship", "side", "class", "art", "typ", "categorie",
              "counterparty", "party", "tipo", "categoria"}
_CUST_VAL = re.compile(r"(?<![a-z0-9])(?:customers?|clients?|sales|sale|revenues?|supply to|supplies to|supplied to|"
                       r"outbound|sell side|sales contract|kunden?|kundenvertrag|vertrieb|verkauf|ventes?|vente|cliente|clientes|"
                       r"venta|vendita|framework agreement with (?:a )?customer|customer framework\w*)(?![a-z0-9])")
_SUP_VAL = re.compile(r"(?<![a-z0-9])(?:suppliers?|vendors?|purchas\w*|procurement|service providers?|licen[cs]\w*|lease|rental|"
                      r"inbound|buy side|cost|lieferanten?|einkauf|fournisseurs?|achats?|proveedor\w*|compra|acquisto|fornitore)(?![a-z0-9])")
_NEUTRAL_NAME = {"counterparty", "counterparties", "party", "parties", "partner", "contract partner", "contracting party",
                 "company", "name", "vertragspartner", "contrepartie", "contraparte", "other party", "entity"}
_SKIP_NAME = re.compile(r"(?i)^(?:total|totals|sum|others?|other customers?|rest|remaining|all customers|various|n/?a|tbd|"
                        r"top \d+|sonstige|gesamt|autres?)$")
_NOT_CUSTOMER_LIST = re.compile(r"(?<![a-z0-9])(?:complaints?|surveys?|satisfaction|prospects?|pipeline|leads?|opportunit\w*|"
                                r"churn\w*|lost|targets?|reference calls?|interviews?|nps|tickets?|stage|score)(?![a-z0-9])")
_WHAT = {"supplies", "supplied", "description", "service", "services", "scope", "what", "purpose",
         "product", "products", "category", "subject", "covers", "for", "type", "beschreibung"}
_LEGAL = frozenset("gmbh ag plc bv nv llp ltd limited se kft ab inc co corp corporation sa srl spa oy as llc "
                   "the".split())
_CURRENCY = re.compile(r"(?i)\b(EUR|USD|GBP|CHF|SEK|NOK|DKK|PLN|JPY|CAD|AUD)\b|([€$£])")
_SYM = {"€": "EUR", "$": "USD", "£": "GBP"}
_SCALE = (("bn", ("bn", "billion", "b", "mrd")), ("m", ("m", "mn", "mm", "million", "mio")),
          ("k", ("k", "tsd", "thousand", "000", "000s")))


def fold(s: Any) -> str:
    t = unicodedata.normalize("NFKD", str(s or ""))
    t = "".join(c for c in t if not unicodedata.combining(c)).casefold()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def _toks(label: Any) -> set:
    return set(fold(label).split())


def namekey(name: Any) -> str:
    return " ".join(w for w in fold(name).split() if w not in _LEGAL)


def same_vendor(a: Any, b: Any) -> bool:
    """The same vendor: equal once legal-form words are dropped, or the shorter name is the leading
    words of the longer ("SAP" / "SAP SE", "Siemens" / "Siemens Digital Industries")."""
    x, y = namekey(a).split(), namekey(b).split()
    if not x or not y:
        return False
    if len(x) > len(y):
        x, y = y, x
    return y[:len(x)] == x


def unit_of(label: Any, title: Any = None) -> Optional[str]:
    """The unit a column header (or the table title) states: "EUR k" from "Annual cost (EUR k)"."""
    for text in (label, title):
        t = str(text or "")
        cur = _CURRENCY.search(t)
        c = (cur.group(1) or _SYM.get(cur.group(2), "")).upper() if cur else ""
        words = set(re.findall(r"[a-z0-9]+", t.casefold()))
        scale = next((k for k, ws in _SCALE if words & set(ws)), "")
        tk = re.search(r"(?i)\b[TK](EUR|CHF|USD|GBP)\b", t)          # cg214: "TEUR", "kEUR" are thousands
        if tk and not c:
            c, scale = tk.group(1).upper(), scale or "k"
        if c or scale:
            return " ".join(x for x in (c, scale) if x)
    return None


def classify(columns: Sequence[Dict[str, Any]], title: Any = None, sheet: Any = None) -> Optional[Dict[str, Any]]:
    """{kind: "vendors"|"customers", name, what, amount, end} column names of a contract list, or
    None. The decision rests on the headers (and the title for the name column's absence)."""
    cols = [{**c, "_t": _toks(c.get("label") or c["name"])} for c in columns]
    head_words = set().union(*[c["_t"] for c in cols]) if cols else set()
    title_t = _toks(f"{title or ''} {sheet or ''}")
    title_customer = bool(title_t & _CUSTOMER) or any(w.startswith(_CUSTOMER_STEMS) for w in title_t)
    name = next((c for c in cols if c["_t"] & _VENDOR and c.get("type") not in ("INTEGER", "REAL", "DATE")), None)
    cname = next((c for c in cols if c["_t"] & (_CUSTOMER - {"revenue", "revenues", "turnover", "sales", "umsatz"})
                  and c.get("type") not in ("INTEGER", "REAL", "DATE")
                  and _CUST_NAME.match(fold(c.get("label") or c["name"]))), None)    # cg238: exactly a customer-name header
    if name is None and cname is None:
        # a name column called "Contract" / "Agreement" counterpart: a text column named so, or the
        # first text column of a table whose title says vendor / supplier / contract
        name = next((c for c in cols if c["_t"] & _CONTRACT and c.get("type") == "TEXT"), None)
        if name is None and title_t & (_VENDOR | _CONTRACT) and not title_t & _CUSTOMER:
            name = next((c for c in cols if c.get("type") == "TEXT"), None)
        if (name is None and any(w.startswith(_CUSTOMER_STEMS) for w in title_t)
                and not title_t & _VENDOR and not _NOT_CUSTOMER_LIST.search(fold(f"{title or ''} {sheet or ''}"))):
            # cg238: a list titled as customers whose name column is a plain "Name" / "Company"
            gen = next((c for c in cols if c.get("type") == "TEXT" and _CUST_NAME.match(fold(c.get("label") or c["name"]))), None)
            if gen is not None:
                return {"kind": "customers", "name": gen["name"]}
    if cname is not None and (name is None or cols.index(cname) < cols.index(name)):
        return {"kind": "customers", "name": cname["name"]}
    if name is None:
        return None
    if title_customer and not name["_t"] & _VENDOR:
        return {"kind": "customers", "name": name["name"]}      # cg214: "Top customer contracts", "Kundenverträge"
    if head_words & {"revenue", "revenues", "turnover", "umsatz"} and not head_words & _AMOUNT - {"value", "annual"}:
        return {"kind": "customers", "name": name["name"]}
    annual_title = bool(_ANNUAL.search(fold(f"{title or ''} {sheet or ''}")))
    amount = next((c for c in cols if c is not name and c["_t"] & _AMOUNT and
                   c.get("type") in ("INTEGER", "REAL") and not c["_t"] & _END), None)
    if amount is not None and not (annual_title or _ANNUAL.search(fold(amount.get("label") or amount["name"]))):
        amount = None                                          # cg214: not stated as a yearly figure
    end = next((c for c in cols if c is not name and c["_t"] & _END and c.get("type") in ("DATE", "TEXT")
                and not c["_t"] & _NOT_END
                and not (c["_t"] & _AMOUNT and c.get("type") != "DATE")), None)
    if amount is None and end is None:
        return None
    _w = lambda c: (c is not name and c is not amount and c is not end and c["_t"] & _WHAT and c.get("type") == "TEXT")  # noqa: E731
    what = (next((c for c in cols if _w(c) and c["_t"] & (_WHAT - {"type", "category"})), None)
            or next((c for c in cols if _w(c)), None))
    side = [c["name"] for c in cols if c is not name and c["_t"] & _SIDE_HEAD and c.get("type") == "TEXT"
            and c is not end]
    neutral = fold(name.get("label") or name["name"]) in _NEUTRAL_NAME and not title_t & (_VENDOR | {"vendor", "supplier"})
    return {"kind": "vendors", "name": name["name"], "what": what["name"] if what else None,
            "amount": amount["name"] if amount else None, "end": end["name"] if end else None,
            "side": side, "neutral": neutral}


def _num(v: Any) -> Optional[str]:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return str(int(v)) if float(v) == int(v) else ("%.6g" % v)
    t = str(v).strip()
    return t or None


def _src(t: Dict[str, Any], cite: Dict[str, Any], raw: Any) -> Dict[str, Any]:
    return {"document": _docname(t), "doc_id": t["doc_id"], "where": cite.get("cell"),
            "quote": str(cite.get("raw") if cite.get("raw") is not None else raw),
            "char_start": cite.get("char_start"), "char_end": cite.get("char_end")}


def _docname(t: Dict[str, Any]) -> str:
    return str(t.get("source") or t["doc_id"]).replace("\\", "/").rsplit("/", 1)[-1]


def find(store, older_docs: Iterable[str] = (), excluded_docs: Iterable[str] = (),
         customer_names: Iterable[str] = (), detail: bool = False) -> Dict[str, Any]:
    """The contract lists of the project's tables. Never raises: a table that cannot be read is
    skipped. cg238: the CUSTOMER lists of every document feed `customers` (first pass); a contract
    register that holds both sides then gives each row to the side it is on (second pass): the rows
    that are a customer's contract go to `customers` with their term and renewal, the others stay
    `vendors`. `customer_names`: customers other sources name (the model's), for the register rule.
    cg255 `detail`: each vendor row also carries `detail`, every filled cell of its register row
    ({column, label, value, cell, quote, char_start, char_end}), for the subject pages; the rows are
    otherwise identical, so the Overview's Vendors section is unchanged."""
    out: Dict[str, Any] = {"vendors": [], "customers": [], "tables": 0}
    try:
        from ..tabular import service as TS
        if not TS.supports_tables(store):
            return out
        skip = {str(d) for d in older_docs or ()} | {str(d) for d in excluded_docs or ()}
        tables = [t for t in TS.list_tables(store) if t["doc_id"] not in skip and not t.get("hidden")]
    except Exception:  # noqa: BLE001
        return out
    tables = sorted(tables, key=lambda x: (x["doc_id"], str(x.get("sheet") or ""), x["sql_name"]))
    classed: List[Any] = []
    for t in tables:
        try:
            cl = classify(t["columns"], t.get("title"), t.get("sheet"))
        except Exception:  # noqa: BLE001
            continue
        if cl is not None:
            classed.append((t, cl))
    names = list(customer_names or ())
    for t, cl in classed:                                    # first pass: the customer lists
        if cl["kind"] != "customers" or _contact_list(t) or _not_a_list(t):
            continue
        try:
            rows = _read_customers(store, t, cl)
        except Exception:  # noqa: BLE001
            continue
        if rows:
            out["tables"] += 1
            out["customers"].extend(rows)
            names.extend(r["fields"]["name"] for r in rows)
    for t, cl in classed:                                    # second pass: the registers
        if cl["kind"] != "vendors":
            continue
        try:
            rows, cust = _read(store, t, cl, names, detail)
        except Exception:  # noqa: BLE001
            continue
        if rows or cust:
            out["tables"] += 1
            out["vendors"].extend(rows)
            out["customers"].extend(cust)
    # cg255: the pages want every register row of a vendor (two registers, two contracts), not the first
    out["vendors"] = out["vendors"][:MAX_ROWS * 5] if detail else _dedupe(out["vendors"])[:MAX_ROWS]
    out["customers"] = _dedupe_customers(out["customers"])[:MAX_ROWS]
    return out


def _not_a_list(t: Dict[str, Any]) -> bool:
    """Complaints, a survey, satisfaction scores, a prospect pipeline: tables ABOUT customers, not a list of them."""
    txt = fold(" ".join([str(t.get("title") or ""), str(t.get("sheet") or ""), str(t.get("caption") or "")]
                        + [str(c.get("label") or c["name"]) for c in t["columns"]]))
    return bool(_NOT_CUSTOMER_LIST.search(txt))


def _contact_list(t: Dict[str, Any]) -> bool:
    """A table of PEOPLE at customers (name, role, customer), not a list of customers."""
    try:
        from . import people as PE
        return PE._classify(t["columns"]) is not None
    except Exception:  # noqa: BLE001
        return False


def _dedupe_customers(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One row per customer: the first row stands (a customer list before a register's row); a later row of
    the same customer lends its contract text when the first has none. "Customer A" and "Customer B" are two."""
    out: List[Dict[str, Any]] = []
    for r in rows:
        nm = r["fields"]["name"]
        hit = next((s for s in out if namekey(s["fields"]["name"]) == namekey(nm)
                    or (same_vendor(nm, s["fields"]["name"]) and not _anonymised(nm) and not _anonymised(s["fields"]["name"]))), None)
        if hit is None:
            out.append(r)
        elif r["fields"].get("contract") and not hit["fields"].get("contract"):
            hit["fields"] = {**hit["fields"], "contract": r["fields"]["contract"]}
            hit["cells"] = {**(hit.get("cells") or {}), **{k: v for k, v in (r.get("cells") or {}).items() if k != "share"}}
    return out


def _anonymised(name: Any) -> bool:
    return bool(re.match(r"(?i)^(?:customer|client|kunde|account)\s+[a-z0-9]{1,3}$", str(name or "").strip()))


def _dedupe(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: List[Dict[str, Any]] = []
    for r in rows:
        if not any(same_vendor(r["fields"]["name"], s["fields"]["name"]) for s in seen):
            seen.append(r)
    return seen


def _col_text(vals: Dict[str, Any], cols: Sequence[str]) -> str:
    return " ".join(str(vals.get(c) or "") for c in cols)


def _side(vals: Dict[str, Any], side_cols: Sequence[str]) -> Optional[str]:
    """"customer" / "supplier" / None: what the register's type, category or direction columns say about
    one row. Both said, or neither: None."""
    t = fold(_col_text(vals, side_cols))
    c, sp = bool(_CUST_VAL.search(t)), bool(_SUP_VAL.search(t))
    if c and not sp:
        return "customer"
    if sp and not c:
        return "supplier"
    return None


def _row_detail(t: Dict[str, Any], label: Dict[str, str], cols: Sequence[str], vals: Dict[str, Any],
                cites: Dict[str, Any]) -> List[Dict[str, Any]]:
    """cg255: every filled, cited cell of one register row, in column order."""
    out = []
    for c in cols:
        if c.startswith("_") or c not in cites:
            continue
        v = vals.get(c)
        text = _num(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else (str(v).strip() if v is not None else "")
        if not text:
            continue
        ci = cites[c]
        out.append({"column": c, "label": label.get(c, c), "value": text, "cell": ci.get("cell"),
                    "quote": str(ci.get("raw") if ci.get("raw") is not None else v),
                    "char_start": ci.get("char_start"), "char_end": ci.get("char_end")})
    return out


def _read(store, t: Dict[str, Any], cl: Dict[str, Any], customer_names: Sequence[str] = (), detail: bool = False):
    """(vendor rows, customer rows) of a contract register."""
    from ..tabular import service as TS
    label = {c["name"]: (c.get("label") or c["name"]) for c in t["columns"]}
    unit = unit_of(label.get(cl.get("amount")), t.get("title")) if cl.get("amount") else None
    out: List[Dict[str, Any]] = []
    cust: List[Dict[str, Any]] = []
    offset = 0
    side_cols = [c for c in cl.get("side") or []]
    while offset < MAX_READ:
        res = TS.read_rows(store, t["sql_name"], limit=200, offset=offset, cite=True)
        cols = res["columns"]
        for r in res["rows"]:
            vals = dict(zip(cols, r["values"]))
            if vals.get("_kind") not in (None, ""):
                continue                            # a total or a section line
            name = " ".join(str(vals.get(cl["name"]) or "").split())
            if not name or not re.search(r"[^\W\d_]", name):
                continue
            cites = {c["column"]: c for c in r.get("citations") or []}
            amount = _num(vals.get(cl["amount"])) if cl.get("amount") else None
            end = vals.get(cl["end"]) if cl.get("end") else None
            end = str(end).strip() if end not in (None, "") else None
            if amount is None and end is None:
                continue
            what = " ".join(str(vals.get(cl["what"]) or "").split()) if cl.get("what") else ""
            used = [c for c in (cl["name"], cl.get("what"), cl.get("amount"), cl.get("end")) if c and c in cites]
            if cl["name"] not in cites:
                continue
            first = cites[cl["name"]]
            starts = [cites[c].get("char_start") for c in used if cites[c].get("char_start") is not None]
            ends = [cites[c].get("char_end") for c in used if cites[c].get("char_end") is not None]
            quote = " | ".join(str(cites[c].get("raw") if cites[c].get("raw") is not None else vals.get(c)) for c in used)
            side = _side(vals, side_cols) if side_cols else None
            if side is None and cl.get("neutral") and _what_not_supplier(what) and any(same_vendor(name, n) for n in customer_names):
                side = "customer"          # in the customer list, and no column says supplier
            if side == "customer":
                kind_txt = " ".join(" ".join(str(vals.get(c) or "").split()) for c in side_cols[:1])
                text = "; ".join(x for x in (what or kind_txt, ("renews " + end) if end else None) if x)
                fields = {"name": name, "contract": text or None}
                row = {"fid": "cu_" + hashlib.sha1(f"{t['doc_id']}|{t['sql_name']}|{vals['_row']}".encode()).hexdigest()[:10],
                       "fields": {k: v for k, v in fields.items() if v is not None},
                       "document": _docname(t), "doc_id": t["doc_id"], "where": first.get("cell"),
                       "quote": quote, "start": min(starts) if starts else None, "end": max(ends) if ends else None,
                       "cells": {}, "from_table": True}
                if end is not None and cl.get("end") in cites:
                    row["cells"]["renewal"] = _src(t, cites[cl["end"]], end)
                cust.append(row)
                continue
            row = {"fid": "ct_" + hashlib.sha1(f"{t['doc_id']}|{t['sql_name']}|{vals['_row']}".encode()).hexdigest()[:10],
                   "fields": {"name": name, "purpose": what or None, "annual_cost": amount, "renewal": end},
                   "document": _docname(t), "doc_id": t["doc_id"], "where": first.get("cell"),
                   "quote": quote, "start": min(starts) if starts else None, "end": max(ends) if ends else None,
                   "cells": {}, "from_table": True}
            if unit and amount is not None:
                row["unit"] = unit
            if amount is not None and cl.get("amount") in cites:
                row["cells"]["annual_cost"] = _src(t, cites[cl["amount"]], amount)
            if end is not None and cl.get("end") in cites:
                row["cells"]["renewal"] = _src(t, cites[cl["end"]], end)
            row["fields"] = {k: v for k, v in row["fields"].items() if v is not None}
            if detail:
                row["detail"] = _row_detail(t, label, cols, vals, cites)
                row["roles"] = {k: cl.get(k) for k in ("name", "what", "amount", "end")}
            out.append(row)
        offset += len(res["rows"])
        if not res.get("has_more") or not res["rows"]:
            break
    return out, cust


def _what_not_supplier(what: str) -> bool:
    return not _SUP_VAL.search(fold(what))


def _read_customers(store, t: Dict[str, Any], cl: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The rows of a customer list: the name as written (an anonymised "Customer A" stays so), the share
    of revenue or contract value when a column gives it (else a revenue figure in `what`), cited to the cell."""
    from ..tabular import service as TS
    cols_meta = [c for c in t["columns"] if c["name"] != cl["name"]]
    toks = {c["name"]: _toks(c.get("label") or c["name"]) for c in cols_meta}
    raw_label = {c["name"]: str(c.get("label") or c["name"]) for c in cols_meta}
    share = next((c for c in cols_meta if c.get("type") in ("INTEGER", "REAL") and
                  (toks[c["name"]] & {"share", "anteil", "part", "pct", "percent", "proportion", "quote"} or "%" in raw_label[c["name"]])), None)
    revenue = None if share else next((c for c in cols_meta if c.get("type") in ("INTEGER", "REAL")
                                       and toks[c["name"]] & {"revenue", "revenues", "turnover", "sales", "umsatz", "ca"}), None)
    basis = None
    if share:
        basis = "contract value" if toks[share["name"]] & {"contract", "value"} and not toks[share["name"]] & {"revenue", "sales", "umsatz", "turnover"} else "revenue"
    what_col = next((c for c in cols_meta if c.get("type") == "TEXT" and toks[c["name"]] & {"segment", "product", "products", "industry",
                     "sector", "buys", "what", "type", "category", "kategorie", "branche"}), None)
    out: List[Dict[str, Any]] = []
    offset = 0
    while offset < MAX_READ:
        res = TS.read_rows(store, t["sql_name"], limit=200, offset=offset, cite=True)
        cols = res["columns"]
        for r in res["rows"]:
            vals = dict(zip(cols, r["values"]))
            if vals.get("_kind") not in (None, ""):
                continue
            name = " ".join(str(vals.get(cl["name"]) or "").split())
            if not name or not re.search(r"[^\W\d_]", name) or _SKIP_NAME.match(name):
                continue
            cites = {c["column"]: c for c in r.get("citations") or []}
            if cl["name"] not in cites:
                continue
            fields: Dict[str, Any] = {"name": name}
            cells: Dict[str, Any] = {}
            used = [cl["name"]]
            if share is not None and _num(vals.get(share["name"])) is not None and share["name"] in cites:
                fields["share"] = _num(vals.get(share["name"]))
                fields["basis"] = basis
                cells["share"] = _src(t, cites[share["name"]], vals.get(share["name"]))
                used.append(share["name"])
            wtxt = " ".join(str(vals.get(what_col["name"]) or "").split()) if what_col else ""
            if revenue is not None and _num(vals.get(revenue["name"])) is not None and revenue["name"] in cites:
                u = unit_of(raw_label[revenue["name"]], t.get("title"))
                fig = f"revenue {u + ' ' if u else ''}{_num(vals.get(revenue['name']))}"
                wtxt = "; ".join(x for x in (wtxt, fig) if x)
                used.append(revenue["name"])
            if wtxt:
                fields["what"] = wtxt
            starts = [cites[c].get("char_start") for c in used if c in cites and cites[c].get("char_start") is not None]
            ends = [cites[c].get("char_end") for c in used if c in cites and cites[c].get("char_end") is not None]
            quote = " | ".join(str(cites[c].get("raw") if cites[c].get("raw") is not None else vals.get(c)) for c in used if c in cites)
            out.append({"fid": "cu_" + hashlib.sha1(f"{t['doc_id']}|{t['sql_name']}|{vals['_row']}".encode()).hexdigest()[:10],
                        "fields": fields, "document": _docname(t), "doc_id": t["doc_id"], "where": cites[cl["name"]].get("cell"),
                        "quote": quote, "start": min(starts) if starts else None, "end": max(ends) if ends else None,
                        "cells": cells, "from_table": True})
        offset += len(res["rows"])
        if not res.get("has_more") or not res["rows"]:
            break
    return out


def merge_customers(prose: List[Dict[str, Any]], rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The Customers rows: the tables' rows first (their share and citation win), each completed by the
    same customer named in a passage (its `what`, a share the table lacks); customers only the passages
    name follow. An anonymised customer is matched only to the same anonymised name."""
    out: List[Dict[str, Any]] = []
    used = set()
    for r in rows:
        merged = dict(r)
        for i, p in enumerate(prose):
            pn, rn = p["fields"]["name"], r["fields"]["name"]
            if i in used or not (namekey(pn) == namekey(rn) or (same_vendor(rn, pn) and not _anonymised(rn) and not _anonymised(pn))):
                continue
            used.add(i)
            merged["fields"] = {**{k: v for k, v in p["fields"].items() if v}, **r["fields"]}
            if "share" not in r["fields"] and p["fields"].get("share"):
                merged["fields"]["basis"] = p["fields"].get("basis") or merged["fields"].get("basis")
                merged["cells"] = {**(merged.get("cells") or {}), "share": {
                    "document": p.get("document") or "", "doc_id": p.get("doc_id") or "", "where": p.get("where"),
                    "quote": p.get("quote") or "", "char_start": p.get("start"), "char_end": p.get("end")}}
        out.append(merged)
    out.extend(p for i, p in enumerate(prose) if i not in used)
    return out


def merge_vendors(prose: List[Dict[str, Any]], rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The Vendors rows: the table's rows first (their figures and citations win), each completed
    by the same vendor named in a passage (its purpose when the table has none); vendors only the
    passages name follow."""
    out: List[Dict[str, Any]] = []
    used = set()
    for r in rows:
        merged = dict(r)
        for i, p in enumerate(prose):
            if i in used or not same_vendor(r["fields"]["name"], p["fields"]["name"]):
                continue
            used.add(i)
            f = {**{k: v for k, v in p["fields"].items() if v}, **r["fields"]}
            merged["fields"] = f
            # cg214: a figure or date the table lacks and the passage gives is cited to the PASSAGE
            cells = dict(merged.get("cells") or {})
            for k in ("annual_cost", "renewal"):
                if k in f and k not in r["fields"]:
                    cells[k] = {"document": p.get("document") or "", "doc_id": p.get("doc_id") or "",
                                "where": p.get("where"), "quote": p.get("quote") or "",
                                "char_start": p.get("start"), "char_end": p.get("end")}
                    if k == "annual_cost":
                        merged.pop("unit", None)
                        if p.get("unit"):
                            merged["unit"] = p["unit"]
            merged["cells"] = cells
        out.append(merged)
    out.extend(p for i, p in enumerate(prose) if i not in used)
    return out
