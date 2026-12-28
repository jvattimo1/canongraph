"""cg209 - COUNTS ONLY about a project the Overview has read: no value, name, title or quote is ever printed.

    CANONGRAPH_HOME=<a private COPY> CANONGRAPH_PROFILE=<its project> scoreboard.py [> out.txt]

Makes no model call (`build.collect(max_calls=0)` uses only what is stored; a zero-call run record may be
written into the copy). One line per measure, in a stable order, `measure: value`, so two runs can be diffed.
Refuses to run without CANONGRAPH_HOME, so it can never open the default project folder by accident.

`--products <file>` (one well-known product name per line) switches on the "systems proxy" lines. The list of real
product names is NOT kept in the repository: the owner's copy is ~/cg-measure/overview/well-known-products.txt.
Without the option those lines say "not measured (no list given)".
"""
import collections
import json
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, REPO)



def lines(out):
    return "\n".join(f"{k}: {v}" for k, v in out)


def load_products(path):
    with open(path, encoding="utf-8") as fh:
        return [ln.strip() for ln in fh if ln.strip()]


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    software = None
    if "--products" in argv:
        i = argv.index("--products")
        if i + 1 >= len(argv):
            print("--products needs a file", file=sys.stderr)
            return 2
        software = load_products(argv[i + 1])
    if not os.environ.get("CANONGRAPH_HOME"):
        print("refusing: set CANONGRAPH_HOME to a private copy (and CANONGRAPH_PROFILE)", file=sys.stderr)
        return 2
    os.environ.setdefault("CG_EXTRACTION_MODE", "inline")
    import canongraph.server as S
    from canongraph.overview import build as BD, factsheet as F
    s = S._store()
    out = []
    add = lambda k, v: out.append((k, v))
    docs = s.current_documents()
    add("documents", len(docs))
    base = BD.collect(S, None, max_calls=0)
    ov = BD.present(S, base)
    about = base.get("doc_about") or {}
    c = collections.Counter(v.get("about") for v in about.values())
    add("subject known", bool(base.get("subject")))
    add("subject found by", (base.get("subject") or {}).get("by") or "none")
    for cls in ("subject", "other", "unknown"):
        add(f"documents about the subject, class {cls}", c.get(cls, 0))
    add("documents not classed", len(docs) - len(about))
    oc = base.get("other_companies") or []
    add("other companies", len(oc))
    add("documents of other companies", sum(len(g.get("documents") or []) for g in oc))
    sec = base.get("sec") or {}
    kd = sec.get("key_documents") or []
    add("key documents", len(kd))
    for role, n in sorted(collections.Counter(k.get("role") or "none" for k in kd).items()):
        add(f"key documents, role {role}", n)
    add("key documents set aside as another company's", sum(1 for k in kd if (about.get(k.get("doc_id")) or {}).get("about") == "other"))
    cn = base.get("counts") or {}
    add("documents not yet read", cn.get("documents_not_yet_read"))
    add("considered as key", cn.get("considered"))
    add("questions asked", cn.get("asked"))
    add("answers kept (facts and table rows)", cn.get("answered"))
    add("questions blank", cn.get("blank"))
    add("tiles with two values", cn.get("two_values"))
    for reason, n in sorted((cn.get("dropped") or {}).items()):
        add(f"answers dropped, reason {reason}", n)
    add("answers dropped, total", sum((cn.get("dropped") or {}).values()))
    for qid, f in sorted((base.get("facts") or {}).items()):
        add(f"fact {qid}: answers kept", len(f.get("items")) if "items" in f else 1)
    for tid, n in sorted((cn.get("tables") or {}).items()):
        add(f"rows kept, table {tid}", n)
    tiles = sec.get("tiles") or []
    add("tiles shown", len(tiles))
    add("tiles with a fact", sum(1 for t in tiles if t.get("fact")))
    pn = base.get("pnl") or {}
    add("P&L from tables", bool(pn))
    lns = pn.get("lines") or []
    add("P&L lines", len(lns))
    add("P&L periods", len(pn.get("periods") or []))
    cells = [x for ln in lns for x in (ln.get("cells") or {}).values() if x]
    add("P&L cells", len(cells))
    add("P&L cells, computed", sum(1 for x in cells if x.get("computed")))
    add("P&L cells, filled from another table", sum(1 for x in cells if x.get("filled_from_other_table")))
    add("P&L cells, read from the statement", sum(1 for x in cells if not x.get("computed") and not x.get("filled_from_other_table")))
    add("P&L lines of costs by function", len(pn.get("other_costs") or []))
    add("P&L statements found", len(pn.get("statements") or []))
    for k, v in sorted((pn.get("left_out") or {}).items()):
        if isinstance(v, int):
            add(f"P&L left out, {k}", v)
    st = base.get("site_tables") or {}
    locs = ov.get("locations") or []
    add("sites on the page", len(locs))
    add("sites placed on the map", sum(1 for x in locs if x.get("lat") is not None))
    add("sites named, not placed", sum(1 for x in locs if x.get("lat") is None))
    add("sites found in tables", len(st.get("sites") or []))
    add("company-internal site names found in tables", len(st.get("named") or []))
    add("place values not placed", len(st.get("unplaced") or []))
    add("countries found in tables", len(st.get("countries") or []))
    add("countries on the page", len({(x.get("country") or "") for x in locs if x.get("country")} | {c["iso"] for c in (ov.get("location_more") or {}).get("countries") or []}))
    for k in ("people", "headcount", "customers", "vendors", "technology"):
        add(f"{k} rows on the page", len(ov.get(k) or []))
    add("products rows on the page", sum(len(b.get("items") or []) for b in ov.get("products") or []))
    # the systems proxy: well-known products named in the key documents against system rows kept
    rows = (base.get("tables") or {}).get("t_systems") or []
    names = [F._norm((r.get("fields") or {}).get("name", "")).casefold() for r in rows]
    if software is None:
        add("systems proxy", "not measured (no list given)")
        add("systems proxy: system rows kept", len(names))
        add("systems proxy: distinct names kept", len(set(names)))
    else:
        found = set()
        for k in kd:
            d = F.document(S, k["doc_id"])
            if d:
                found |= {n for n in software if re.search(r"(?<![A-Za-z0-9])" + re.escape(n) + r"(?![A-Za-z0-9])", d["full"])}
        hit = {n for n in found if any(n.casefold() in x for x in names)}
        add("systems proxy: well-known products named in key documents", len(found))
        add("systems proxy: of those, covered by a kept system row", len(hit))
        add("systems proxy: system rows kept", len(names))
        add("systems proxy: distinct names kept", len(set(names)))
        add("systems proxy: rows whose name is on the list", sum(1 for x in names if any(n.casefold() in x for n in software)))
    add("date suggestions", len(ov.get("date_suggestions") or []))
    add("dates on the person's timeline", len(sec.get("key_dates") or ov.get("key_dates") or []))
    add("next steps from calls", len(ov.get("next_steps") or []))
    add("calls read", cn.get("calls_read"))
    add("model calls made by this run", cn.get("calls"))
    print(lines(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
