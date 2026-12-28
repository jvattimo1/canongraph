"""cg40: the graph gold scorer (scripts/eval/graph_gold.py) — pure functions and a scored synthetic dump.
No engine run, no model: every name here is invented."""
import os
import sys

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "scripts", "eval"))

import graph_gold as G  # noqa: E402


def test_numbers_scale_units_and_signs():
    assert G.numbers("$47.0m") == [47.0e6]
    assert G.numbers("28.5%") == [0.285]
    assert G.numbers("(1,117)") == [-1117.0]
    assert G.numbers("£3.4bn") == [3.4e9]
    assert G.numbers("1,200 vessels") == [1200.0]
    assert G.numbers(7) == [7.0]


def test_same_number_tolerates_rounding_and_thousands_tables():
    assert G.same_number(47.0e6, 47.004e6)
    assert G.same_number(47_004, 47.004e6)      # a "$'000" table cell
    assert not G.same_number(46e6, 47e6)


def test_fold_drops_legal_form_and_punctuation():
    assert G.fold("Kestrel Maritime Ltd.") == G.fold("kestrel maritime")
    assert G.fold("Harbor’s Gazette") == G.fold("Harbor's Gazette")


def test_relation_vocabulary_direction_and_symmetry():
    assert G._rel_match("customer_of", "customer_of", "a", "b", "a", "b")
    assert G._rel_match("customer_of", "supplier_of", "a", "b", "b", "a")      # reversed form
    assert not G._rel_match("customer_of", "customer_of", "a", "b", "b", "a")  # wrong direction
    assert G._rel_match("competitor_of", "competitor_of", "a", "b", "b", "a")  # symmetric
    assert G._rel_match(("works_at", "member_of"), "member_of", "p", "o", "p", "o")


def _gold(tmp_path):
    g = {"id": "g1", "file": "deck.pdf", "scope": "full", "subject": "Kestrel Maritime",
         "entities": [{"name": "Kestrel Maritime", "type": "organization", "aliases": ["Kestrel"]},
                      {"name": "Ada Brook", "type": "person"},
                      {"name": "Northwind Shipping", "type": "organization"}],
         "acceptable": ["Oslo"], "not_nodes": ["Total"],
         "relations": [{"from": "Ada Brook", "rel": "works_at", "to": "Kestrel Maritime"},
                       {"from": "Northwind Shipping", "rel": "customer_of", "to": "Kestrel Maritime"}],
         "metrics": [{"subject": "Kestrel Maritime", "measure": "ARR", "period": "2026-05", "value": 12.4e6}]}
    (tmp_path / "g1.yaml").write_text(yaml.safe_dump(g))
    return G.load_gold(str(tmp_path))


def _dump():
    E = lambda i, t, n, docs, props=None: {"id": i, "type": t, "name": n, "props": {"name": n, **(props or {})},  # noqa
                                          "demoted": False, "docs": docs, "via": ["evidence"]}
    ents = [E("o1", "organization", "Kestrel", ["deck.pdf"]),
            E("p1", "person", "Ada Brook", ["deck.pdf"]),
            E("o2", "organization", "Northwind Shipping", ["deck.pdf"]),
            E("j1", "metric", "Total", ["deck.pdf"]),
            E("m1", "metric", "ARR", ["deck.pdf"], {"value": "$12.4m", "period": "May 2026"}),
            E("x1", "organization", "Bogus Corp", ["deck.pdf"])]
    rels = [{"rel": "works_at", "from": "p1", "to": "o1", "demoted": False, "docs": ["deck.pdf"]},
            {"rel": "supplier_of", "from": "o2", "to": "o1", "demoted": False, "docs": ["deck.pdf"]},
            {"rel": "measures", "from": "m1", "to": "o1", "demoted": False, "docs": ["deck.pdf"]}]
    return {"documents": {"deck.pdf": "deck.pdf"}, "entities": ents, "relationships": rels,
            "findings": [{"kind": "entity", "status": "pending", "docs": ["deck.pdf"], "extractor": "gliner2"}]}


def test_score_judges_every_fact_kind(tmp_path):
    res = G.score(_dump(), _gold(tmp_path))
    f = res["per_file"]["g1"]
    assert f["entity_recall"] == 1.0
    assert f["entity"]["wrong"] == 1 and f["entity"]["metric_nodes"] == 2   # "Bogus Corp"; ARR + Total
    assert f["relation"]["right"] == 1                                      # works_at
    assert f["relation"]["wrong"] >= 1                                      # supplier_of, reversed wrong way
    assert f["relation_recall"] == 0.5
    assert f["metric_recall_loose"] == 1.0 and f["metric_recall_strict"] == 1.0
    assert f["findings"] == {"pending": 1}
    s = res["summary"]
    assert s["entity"]["recall"] == 1.0 and s["relation"]["recall"] == 0.5


def test_wow_and_dataroom_golds_load():
    wow = G.load_gold(os.path.join(REPO, "tests", "eval", "graph_gold", "wow"))
    assert wow["files"]["wow"]["file"] == "*" and len(wow["files"]["wow"]["entities"]) >= 50
    sys.path.insert(0, REPO)
    from tests.eval.graph_gold import dataroom_gold as DG
    from tests.eval import dataroom as D
    truth = {"files": D.FILES, "arr_may26_total": 1.0, "arr_may26_by_product": {"A": 1.0},
             "arr_may26_by_bu": {"B": 1.0}, "headcount_total": 3, "headcount_by_department": {"X": 3}}
    g = DG.golds(truth)
    assert set(g) == {"board", "cube", "census"} and g["board"]["metrics"][0]["value"] == 1.0


def test_same_number_treats_a_fraction_and_its_percent_form_as_equal():
    assert G.same_number(12.0, 0.12)            # engine "12" vs gold 12% (= 0.12)
    assert G.same_number(0.12, 12.0)            # and the other way round
    assert G.same_number(12.5, G.numbers("12.5%")[0])
    assert G.same_number(G.numbers("12%")[0], 12.0)
    assert not G.same_number(13.0, 0.12)
    assert not G.same_number(1200.0, 12.0 * 0.5)    # no blanket x100 for big numbers


def test_table_values_read_workbooks_with_malformed_print_titles(tmp_path):
    """The eval scorer reads workbooks the way the engine does: a file whose print-title defined
    name breaks plain openpyxl still yields its record names."""
    import io
    import zipfile

    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Customers"
    ws.append(["Customer", "ARR"])
    ws.append(["Zephyr Foods", 1])
    ws.append(["Quill Labs", 2])
    buf = io.BytesIO()
    wb.save(buf)
    zin = zipfile.ZipFile(io.BytesIO(buf.getvalue()))
    out = io.BytesIO()
    bad = (b'<definedNames><definedName name="_xlnm.Print_Titles" localSheetId="0">#N/A'
           b'</definedName></definedNames>')
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for it in zin.infolist():
            body = zin.read(it.filename)
            if it.filename == "xl/workbook.xml":
                body = body.replace(b"<definedNames/>", b"").replace(b"</sheets>", b"</sheets>" + bad)
            z.writestr(it, body)
    (tmp_path / "book.xlsx").write_bytes(out.getvalue())
    with __import__("pytest").raises(Exception):
        openpyxl.load_workbook(str(tmp_path / "book.xlsx"), read_only=True, data_only=True)
    g = {"file": "book.xlsx", "table_records": [{"sheet": "Customers", "header_row": 1,
                                                 "column": "Customer", "type": "Company"}]}
    vals = G._table_values(str(tmp_path), g)
    assert G.fold("Zephyr Foods") in vals and G.fold("Quill Labs") in vals
