"""cg306 - the Customers and products tab is filled from the written documents, not from a call.
Invented data only (Larch Enrollment Systems, "LES"; plants and trees for names)."""
from collections import Counter

import pytest

from canongraph.overview import factsheet as F, keydocs as K, page as PG

WRITTEN = {"doc_id": "im", "name": "Larch Information Memorandum.pdf", "priority": 0}
SHEET = {"doc_id": "irl", "name": "Larch Request List answered.xlsx", "priority": 6}
DEMO = {"doc_id": "demo", "name": "Larch product demo transcript.txt", "priority": 0, "call": True}
DEMO_NOFLAG = {"doc_id": "demo", "name": "Larch product demo transcript.txt", "priority": 0}


def _row(tid, quote="q", **fields):
    return {"id": tid, "fields": fields, "quote": quote, "start": 0}


def _ans(qid, value, quote, start=0):
    return {"id": qid, "value": value, "quote": quote, "start": start}


def test_one_helper_knows_a_call():
    assert K.is_call_document("Larch product demo transcript.txt")
    assert K.is_call_document("notes.txt", doctype="transcript")
    assert K.is_call_document("x", extraction_meta={"call": {"title": "t"}})
    assert K.is_call_document("x", extraction_meta='{"call": {"title": "t"}}')
    assert not K.is_call_document("Larch Information Memorandum.pdf", doctype="investor_deck")
    assert not K.is_call_document("Callaway budget.xlsx")


@pytest.mark.parametrize("demo", [DEMO, DEMO_NOFLAG])
def test_a_written_row_stands_before_a_call_row(demo):
    keys = [demo, SHEET]            # the call's priority (0) would win by the old order
    recs = {"demo": {"answers": [_row("t_products", name="Fern Platform", detail="from the call")]},
            "irl": {"answers": [_row("t_products", name="Fern Platform", detail="from the sheet"),
                                _row("t_products", name="Moss Portal")]}}
    rows = F.merge_tables(keys, recs)["t_products"]
    assert [r["fields"]["name"] for r in rows] == ["Fern Platform", "Moss Portal"]
    assert rows[0]["doc_id"] == "irl" and rows[0]["fields"]["detail"] == "from the sheet"


def test_a_call_row_comes_after_written_rows_in_every_name_table():
    keys = [DEMO, WRITTEN]
    for tid, fld in (("t_products", "name"), ("t_customers", "name"), ("t_systems", "name"),
                     ("t_vendors", "name"), ("t_team", "label")):
        extra = {"count": "5"} if tid == "t_team" else {}
        recs = {"demo": {"answers": [_row(tid, **{fld: "Alder Item"}, **extra)]},
                "im": {"answers": [_row(tid, **{fld: "Birch Item"}, **extra)]}}
        if tid == "t_customers":
            recs["demo"]["answers"][0]["quote"] = "Alder Item signed"
            recs["im"]["answers"][0]["quote"] = "Birch Item signed"
        got = F.merge_tables(keys, recs)[tid]
        assert [r["doc_id"] for r in got] == ["im", "demo"], tid


SENT = "Our portals are the Agent-assisted portal, the Self-service portal and the Broker portal."
LIST_RECS = {
    "im": {"answers": [_ans("customers", "Insurance carriers", "We serve Insurance carriers and Benefits brokers", 10),
                       _ans("customers", "Benefits brokers", "We serve Insurance carriers and Benefits brokers", 10)]},
    "irl": {"answers": [_ans("products", "Agent-assisted portal", SENT, 5), _ans("products", "Self-service portal", SENT, 5),
                        _ans("products", "Broker portal", SENT, 5)]},
    "demo": {"answers": [_row("t_products", "we have ALS, which is really the enrollment platform", name="ALS",
                              detail="Enrollment platform")]},
}


def test_product_list_answers_make_the_rows_when_no_written_table_does():
    t = F.merge_tables([WRITTEN, SHEET], {k: LIST_RECS[k] for k in ("im", "irl")})
    rows = t["t_products"]
    assert [r["fields"]["name"] for r in rows] == ["Agent-assisted portal", "Self-service portal", "Broker portal"]
    assert all(r["doc_id"] == "irl" and r["quote"] == SENT and r["fid"] for r in rows)


def test_a_written_products_table_wins_over_the_list_answers():
    recs = {"irl": {"answers": [_ans("products", "Broker portal", SENT),
                                _row("t_products", name="Fern Suite")]}}
    assert [r["fields"]["name"] for r in F.merge_tables([SHEET], recs)["t_products"]] == ["Fern Suite"]


def test_list_answers_pass_the_name_checks_and_dedupe():
    recs = {"irl": {"answers": [_ans("products", "Not Started", "x"), _ans("products", "Broker portal", "a"),
                                _ans("products", "broker portal", "b")]}}
    assert [r["fields"]["name"] for r in F.merge_tables([SHEET], recs)["t_products"]] == ["Broker portal"]


def test_a_call_list_answer_does_not_make_rows():
    recs = {"demo": {"answers": [_ans("products", "Fern Platform", "q")]}}
    assert "t_products" not in F.merge_tables([DEMO], recs)


def test_customer_list_answers_split_into_named_customers_and_types():
    recs = {"im": {"answers": [_ans("customers", "Insurance carriers", "We serve Insurance carriers"),
                               _ans("customers", "Alder Mutual Inc", "Alder Mutual Inc renewed"),
                               _ans("customers", "Benefits brokers", "and Benefits brokers")]}}
    t = F.merge_tables([WRITTEN], recs)
    assert [r["fields"]["name"] for r in t["t_customers"]] == ["Alder Mutual Inc"]
    assert [r["fields"]["name"] for r in t["customer_segments"]] == ["Insurance carriers", "Benefits brokers"]


def test_customer_types_alone_leave_no_customer_row_but_are_segments():
    t = F.merge_tables([WRITTEN], {"im": LIST_RECS["im"]})
    assert "t_customers" not in t
    assert [r["fields"]["name"] for r in t["customer_segments"]] == ["Insurance carriers", "Benefits brokers"]


# ── item 3: a name only heard on a call ─────────────────────────────────────────────────────

WRITTEN_TEXT = {"im": "Larch Enrollment Systems (LES) sells to insurance carriers. Broker portal is its tool.",
                "irl": "Agent-assisted portal, Self-service portal, Broker portal: see the response."}


def _in_written(name):
    import re
    pat = re.compile(r"(?<![^\W_])" + re.escape(name) + r"(?![^\W_])", re.I)
    return any(pat.search(t) for t in WRITTEN_TEXT.values())


def _heard(name, **kw):
    return _row("t_products", "we have %s, which is really the platform" % name, name=name, **kw)


def test_a_call_name_in_no_written_document_is_left_out_when_written_rows_exist():
    drops = Counter()
    recs = {"irl": LIST_RECS["irl"], "demo": {"answers": [_heard("ALS"), _heard("ALS Plus"), _heard("Broker portal")]}}
    t = F.merge_tables([DEMO, SHEET], recs, in_written=_in_written, drops=drops)
    assert [r["fields"]["name"] for r in t["t_products"]] == ["Agent-assisted portal", "Self-service portal", "Broker portal"]
    assert drops["heard_only_name"] == 2
    assert not any(r.get("heard_only") for r in t["t_products"])


def test_a_call_name_found_in_a_written_document_is_an_ordinary_row():
    recs = {"im": {"answers": [_row("t_products", name="Les Fern")]},
            "demo": {"answers": [_heard("LES")]}}
    t = F.merge_tables([DEMO, WRITTEN], recs, in_written=_in_written)
    assert [r["fields"]["name"] for r in t["t_products"]] == ["Les Fern", "LES"]
    assert not any(r.get("heard_only") for r in t["t_products"])


def test_a_whole_token_is_needed_and_case_is_folded():
    WRITTEN_TEXT["x"] = "The portals are false alarms"      # "als" inside "portals" and "false" is no match
    try:
        assert not _in_written("ALS")
        WRITTEN_TEXT["x"] = "the als platform"
        assert _in_written("ALS")
    finally:
        WRITTEN_TEXT.pop("x")


def test_a_call_only_table_is_shown_with_the_mark():
    drops = Counter()
    recs = {"demo": {"answers": [_heard("ALS", detail="Enrollment platform"), _heard("LES")]}}
    t = F.merge_tables([DEMO], recs, in_written=_in_written, drops=drops)
    by = {r["fields"]["name"]: r for r in t["t_products"]}
    assert by["ALS"].get("heard_only") is True and not by["LES"].get("heard_only")
    assert not drops


def test_no_checker_changes_nothing():
    recs = {"irl": LIST_RECS["irl"], "demo": {"answers": [_heard("ALS")]}}
    t = F.merge_tables([DEMO, SHEET], recs)
    assert [r["fields"]["name"] for r in t["t_products"]][-1] == "ALS"


def test_the_finder_reads_written_documents_only(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY", "CG_TOKENS",
              "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_EXTRACTION_MODE"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    import canongraph.server as Srv
    P.create_profile("larch", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("larch")
    Srv._reset_backend()
    try:
        Srv.ingest_document("Larch memo.md", "# Larch\n\nLarch Enrollment Systems (LES) runs the Broker portal.",
                            source="Larch memo.md")
        Srv.ingest_document("Larch demo transcript.md", "# Demo\n\nSpeaker: we have ALS, the enrollment platform. ALS Plus too.",
                            source="Larch demo transcript.md")
        find = K.written_name_finder(Srv._store())
        assert find("les") and find("Broker portal") and find("Enrollment Systems")
        assert not find("ALS") and not find("ALS Plus") and not find("Broke")
    finally:
        Srv._reset_backend()


def test_the_page_rows_carry_the_mark():
    recs = {"demo": {"answers": [_heard("ALS", detail="Enrollment platform"),
                                 _row("t_customers", "Alder Mutual Inc signed", name="Alder Mutual Inc"),
                                 _row("t_vendors", "Reedmace Hosting", name="Reedmace Hosting"),
                                 _row("t_systems", "Quillwort", name="Quillwort", category="erp"),
                                 _row("t_team", "x", label="Platform team", count="4")]}}
    t = F.merge_tables([DEMO], recs, in_written=_in_written)
    assert PG.products(t["t_products"])[0]["items"][0]["heard_only"] is True
    assert PG.customers(t["t_customers"])[0]["heard_only"] is True
    assert PG.vendors(t["t_vendors"])[0]["heard_only"] is True
    assert PG.technology(t["t_systems"])[0]["heard_only"] is True
    assert PG.headcount(t["t_team"])[0]["heard_only"] is True
    plain = F.merge_tables([WRITTEN], {"im": {"answers": [_row("t_products", name="Fern Suite")]}}, in_written=_in_written)
    assert "heard_only" not in PG.products(plain["t_products"])[0]["items"][0]


def test_the_build_counts_the_names_it_left_out(tmp_path, monkeypatch):
    from canongraph.overview import build as B
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY", "CG_TOKENS",
              "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_EXTRACTION_MODE"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    import canongraph.server as Srv
    P.create_profile("larch", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("larch")
    Srv._reset_backend()
    try:
        Srv.ingest_document("Larch memo.md", "# Larch\n\nThe Broker portal of Larch Enrollment Systems (LES).", source="Larch memo.md")
        Srv.ingest_document("Larch demo transcript.md", "# Demo\n\nSpeaker: we have ALS, the platform.", source="Larch demo transcript.md")
        drops = Counter()
        recs = {"Larch memo.md": {"answers": [_ans("products", "Broker portal", "The Broker portal")]},
                "Larch demo transcript.md": {"answers": [_heard("ALS")]}}
        keys = [{"doc_id": "Larch demo transcript.md", "name": "Larch demo transcript.md", "priority": 0, "call": True},
                {"doc_id": "Larch memo.md", "name": "Larch memo.md", "priority": 0}]
        t = B.merged_tables(Srv._store(), keys, recs, drops)
        assert [r["fields"]["name"] for r in t["t_products"]] == ["Broker portal"]
        assert drops["heard_only_name"] == 1
    finally:
        Srv._reset_backend()


# ── item 4: customer types are drawn; item 6: the case, stored answers to page blocks ──────

def _page_for(recs, keys, in_written=_in_written):
    from canongraph.overview import build as B
    tables = F.merge_tables(keys, recs, in_written=in_written)
    sec = B.table_sections({}, tables, True)
    return tables, PG.default_tabs({"key_documents": [], "key_dates": [], "people": [], "key_measures": None, **sec})


def _blocks(tabs, tab="customers"):
    return [(b["key"], b["title"]) for t in tabs if t["id"] == tab for b in t["blocks"]]


def test_customer_types_get_their_own_block_above_the_products():
    recs = {"im": LIST_RECS["im"], "irl": LIST_RECS["irl"]}
    _, tabs = _page_for(recs, [WRITTEN, SHEET])
    assert _blocks(tabs) == [("customer_types", "Customer types"), ("products", "Products and services")]
    blk = next(b for t in tabs for b in t["blocks"] if b["key"] == "customer_types")
    assert [x["name"] for x in blk["data"]] == ["Insurance carriers", "Benefits brokers"]
    assert all(x["source"]["document"] == "Larch Information Memorandum.pdf" and x["source"]["quote"] for x in blk["data"])


def test_named_customers_come_first_then_types_then_products():
    recs = {"im": {"answers": [_ans("customers", "Insurance carriers", "We serve Insurance carriers"),
                               _row("t_customers", "Alder Mutual Inc signed", name="Alder Mutual Inc")]},
            "irl": LIST_RECS["irl"]}
    _, tabs = _page_for(recs, [WRITTEN, SHEET])
    assert [k for k, _ in _blocks(tabs)] == ["customers", "customer_types", "products"]


def test_no_types_no_block():
    _, tabs = _page_for({"irl": LIST_RECS["irl"]}, [SHEET])
    assert [k for k, _ in _blocks(tabs)] == ["products"]


def test_the_larch_case_end_to_end():
    """The stored answers of the three documents -> the blocks of the Customers and products tab."""
    keys = [DEMO, WRITTEN, SHEET]                    # the call has the best priority number: it must not lead
    tables, tabs = _page_for(LIST_RECS, keys)
    assert [k for k, _ in _blocks(tabs)] == ["customer_types", "products"]
    prod = next(b for t in tabs for b in t["blocks"] if b["key"] == "products")
    names = [i["name"] for i in prod["data"][0]["items"]]
    assert names == ["Agent-assisted portal", "Self-service portal", "Broker portal"]    # no ALS, no ALS Plus
    assert all(i["source"]["document"] == "Larch Request List answered.xlsx" and i["source"]["quote"] == SENT
               for i in prod["data"][0]["items"])
    assert "t_customers" not in tables and len(tables["customer_segments"]) == 2


def test_a_call_only_project_still_shows_the_call_rows_with_the_mark():
    tables, tabs = _page_for({"demo": LIST_RECS["demo"]}, [DEMO])
    prod = next(b for t in tabs for b in t["blocks"] if b["key"] == "products")
    assert [(i["name"], i.get("heard_only")) for i in prod["data"][0]["items"]] == [("ALS", True)]


def test_a_saved_base_is_rebuilt_not_asked_again():
    """No prompt change: the merge is the only change, so a stored base of the old version is rebuilt from the stored
    answers at the next read (BASE_VERSION moved), and the questions asked of the model are the same."""
    from canongraph.overview import build as B
    assert B.BASE_VERSION >= 8 and F.PROMPT_VERSION == 7
