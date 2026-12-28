"""cg319 — independent review of cg318 ("Wrong" on a row, the one-source mark). Each test here failed before
the fix it names. Invented names only (plants and trees; Sorrel / Brandt / Alder / Orchid from the shared
Overview fixtures). No model: the fixtures' fake answers."""
import copy

import pytest

from canongraph.overview import factsheet as F, view as V, wrong as WR
from tests.test_cg167_overview import S, _on  # noqa: F401
from tests.test_cg170_overview_page import Smart  # noqa: F401
from tests.test_cg174_overview_routes import _built, _client, fake  # noqa: F401  (the fixtures)


def _with_customer(base, name, rid="c_test"):
    """The saved base with one more customer row (named `name`, resting on the memorandum); the fixture's fake
    names no subject, so the page is given the one its documents are about."""
    b = copy.deepcopy(base)
    b["subject"] = b.get("subject") or {"name": "Sorrel Pumps", "by": "documents", "names": ["Sorrel Pumps"]}
    src = next(r for r in b["sec"]["customers"] if r.get("source"))["source"]
    b["sec"]["customers"].append({"id": rid, "name": name, "source": copy.deepcopy(src)})
    return b


# ── check 3: "Not about this company" on the project's own subject, its parent, or a too-short name ──────

@pytest.mark.parametrize("which", ["subject", "short", "suffixed", "two_letters", "common"])
def test_not_about_this_company_refuses_the_subjects_own_name_and_short_or_common_names(S, fake, which):  # noqa: F811
    base = _built(S, fake)
    subj = (base.get("subject") or {}).get("name") or "Sorrel Pumps"
    first = subj.split()[0]
    name = {"subject": subj, "short": first, "suffixed": subj + " GmbH", "two_letters": "SP",
            "common": "Group"}[which]
    b = _with_customer(base, name)
    with pytest.raises(ValueError) as e:
        WR.resolve(S, b, "customers", "c_test", "other_company")
    assert name in str(e.value) or "short" in str(e.value) or "common" in str(e.value)
    # the other reasons stay open on the same row
    WR.resolve(S, b, "customers", "c_test", "duplicate")


def test_not_about_this_company_refuses_the_parent_named_by_the_documents(S, fake):  # noqa: F811
    base = _built(S, fake)
    b = _with_customer(base, "Juniper Holdings")
    b.setdefault("facts", {})["owner_seller"] = {"value": "Juniper Holdings AG"}
    with pytest.raises(ValueError):
        WR.resolve(S, b, "customers", "c_test", "other_company")


def test_not_about_this_company_rest_refusal_is_plain_and_writes_nothing(S, fake, monkeypatch):  # noqa: F811
    base = _built(S, fake)
    b = _with_customer(base, "Sorrel Pumps")
    monkeypatch.setattr(V, "saved", lambda _S: b)
    c = _client(S)
    r = c.post("/v1/overview/wrong", json={"table": "customers", "row_id": "c_test", "reason": "other_company"})
    assert r.status_code == 400 and "this company" in r.text
    assert not F.payloads(S._store(), "row_wrong")


def test_not_about_this_company_preview_warns_that_documents_are_set_aside(S, fake):  # noqa: F811
    base = _built(S, fake)
    vendor = next(v for v in base["sec"]["vendors"] if v["name"] == "Alder Steel")
    _new, pv = WR.resolve(S, base, "vendors", vendor["id"], "other_company")
    assert "Alder Steel" in (pv.get("warning") or "") and "set aside" in pv["warning"]
    _new, pv = WR.resolve(S, base, "vendors", vendor["id"], "duplicate")
    assert not pv.get("warning")


def test_an_ai_apps_not_about_this_company_card_carries_the_same_warning(S, fake):  # noqa: F811
    from canongraph.overview import agent as AG
    base = _built(S, fake)
    vendor = next(v for v in base["sec"]["vendors"] if v["name"] == "Alder Steel")
    AG.propose(S, "an AI app", "x", {"type": "remove_row", "table": "vendors", "row_id": vendor["id"],
                                     "reason": "other_company"})
    card = _client(S).get("/v1/overview").json()["proposals"][0]
    lines = [ln for st in card["steps"] for ln in st.get("lines") or []]
    assert any(ln["k"] == "Warning" and "set aside" in ln["t"] for ln in lines), lines


def test_undo_of_not_about_this_company_takes_the_name_back_out_with_no_model_call(S, fake):  # noqa: F811
    base = _built(S, fake)
    c = _client(S)
    vendor = next(v for v in base["sec"]["vendors"] if v["name"] == "Alder Steel")
    calls0 = fake.calls
    rid = c.post("/v1/overview/wrong", json={"table": "vendors", "row_id": vendor["id"], "reason": "other_company"}).json()["rid"]
    V.join(S)
    assert WR.other_names(S._store()) == ["Alder Steel"]
    assert c.post("/v1/overview/wrong/undo", json={"rid": rid}).status_code == 200
    V.join(S)
    assert WR.other_names(S._store()) == []
    ov = c.get("/v1/overview").json()
    assert any(v["name"] == "Alder Steel" for v in ov["vendors"]) and ov["removed_rows"] == []
    assert fake.calls == calls0                     # neither the rule nor its undo asks a model again


# ── check 4: name matching never swallows a different party with a longer name ────────────────────────

def _r(i, name, doc):
    return {"id": i, "name": name, "source": {"doc_id": doc, "document": doc + ".docx"}}


def _sec4():
    return {"customers": [_r("c1", "Larch Seeds", "d1"), _r("c2", "Larch Seeds Nursery Ltd", "d2"),
                          _r("c3", "LARCH SEEDS GmbH", "d3"), _r("c4", "Larch Seeds (the Supplier)", "d4")],
            "vendors": [_r("v1", "Larch Seeds Nursery Ltd", "d2"), _r("v2", "Larch Seeds, Inc.", "d3")],
            "technology": [_r("s1", "Larch Seeds Nursery", "d2")]}


@pytest.mark.parametrize("reason", ["other_company", "not_kind", "misheard", "duplicate"])
def test_a_rule_on_larch_seeds_keeps_larch_seeds_nursery_ltd_in_every_table(reason):
    sec = _sec4()
    rule = WR.payload("customers", reason, "Larch Seeds", "c1", docs={"d1": "d1.docx"})
    WR.apply(sec, [rule], {}, set(), lambda d: None, None)
    names = {t: [r["name"] for r in sec[t]] for t in ("customers", "vendors", "technology")}
    assert "Larch Seeds Nursery Ltd" in names["customers"] and "Larch Seeds" not in names["customers"]
    assert "LARCH SEEDS GmbH" not in names["customers"]                      # case and legal form folded: the same
    assert names["technology"] == ["Larch Seeds Nursery"]
    assert "Larch Seeds Nursery Ltd" in names["vendors"]
    if reason == "other_company":
        assert names["vendors"] == ["Larch Seeds Nursery Ltd"]               # "Larch Seeds, Inc." is the same company
        assert "Larch Seeds (the Supplier)" not in names["customers"]         # the name with a bracket after it


# ── check 2: two rules on one row undo independently; the effects confirmed are the ones shown ────────

def test_two_rules_that_remove_one_row_undo_independently():
    sec = {"customers": [_r("c1", "Hazel Farms", "d1"), _r("c2", "Hazel Farms", "d2")],
           "vendors": [_r("v1", "Hazel Farms", "d3")]}
    a = WR.payload("customers", "not_kind", "Hazel Farms", "c1", docs={"d1": "x"})
    b = WR.payload("vendors", "other_company", "Hazel Farms", "v1", docs={"d3": "x"})

    def left(rules):
        s = copy.deepcopy(sec)
        WR.apply(s, rules, {}, set(), lambda d: None, None)
        return {t: [r["id"] for r in s[t]] for t in s}
    assert left([a, b]) == {"customers": [], "vendors": []}
    assert left([b]) == {"customers": [], "vendors": []}                       # a undone: b still takes them
    assert left([a]) == {"customers": [], "vendors": ["v1"]}                   # b undone: a still takes its own
    assert left([]) == {"customers": ["c1", "c2"], "vendors": ["v1"]}


def test_confirming_after_the_effects_changed_is_refused_and_writes_nothing(S, fake):  # noqa: F811
    base = _built(S, fake)
    c = _client(S)
    vendor = next(v for v in base["sec"]["vendors"] if v["name"] == "Alder Steel")
    body = {"table": "vendors", "row_id": vendor["id"], "reason": "other_company"}
    seen = c.post("/v1/overview/wrong", json={**body, "preview": True}).json()["preview"]
    # what the person saw is sent back; something else would now be removed: refused, in plain words
    stale = {**seen, "removes": seen["removes"] + [{"table": "customers", "kind": "customer", "name": "Hazel Farms", "how": "same name"}]}
    r = c.post("/v1/overview/wrong", json={**body, "expect": stale})
    assert r.status_code == 409 and "changed" in r.text
    assert not F.payloads(S._store(), "row_wrong")
    r = c.post("/v1/overview/wrong", json={**body, "expect": seen})
    assert r.status_code == 200 and F.payloads(S._store(), "row_wrong")


# ── check 1: a new version of the document keeps the rule; a purge takes it and its effects ─────────

def test_a_new_version_of_the_rows_document_keeps_the_rule(S, fake):  # noqa: F811
    from tests.test_cg170_overview_tables import TB
    base = _built(S, fake)
    c = _client(S)
    brandt = next(r for r in base["sec"]["customers"] if r["name"] == "Brandt Motors")
    c.post("/v1/overview/wrong", json={"table": "customers", "row_id": brandt["id"], "reason": "not_kind"})
    S.ingest_document("Sorrel information memorandum.md", TB + "\n\nA later paragraph.\n",
                      source="Sorrel information memorandum.md")
    assert V.schedule(S, now=True)
    V.join(S)
    ov = c.get("/v1/overview").json()
    assert WR.rules(S._store()) and all(r["name"] != "Brandt Motors" for r in ov["customers"])
    assert [r["name"] for r in ov["removed_rows"]] == ["Brandt Motors"]


def test_a_purge_of_the_rows_document_removes_the_rule_its_listing_and_its_effects(S, fake):  # noqa: F811
    from canongraph.overview import events as EV
    base = _built(S, fake)
    c = _client(S)
    brandt = next(r for r in base["sec"]["customers"] if r["name"] == "Brandt Motors")
    c.post("/v1/overview/wrong", json={"table": "customers", "row_id": brandt["id"], "reason": "not_kind"})
    ev = F.payloads(S._store(), "row_wrong")[0]
    assert EV.forget_docs(S._store(), ev["doc_ids"]) >= 1
    assert WR.rules(S._store()) == []
    import json as _json
    assert "Brandt Motors" not in _json.dumps(F.payloads(S._store(), ("row_wrong", "row_wrong_undo")))


# ── check 3: what else reads the other-company names, and no model is asked again ──────────────────────

def test_not_about_this_company_sets_aside_that_companys_document_at_the_rebuild_without_a_model_call(S, fake):  # noqa: F811
    S.ingest_document("Alder Steel price list.md", "# Alder Steel price list\n\nAlder Steel sells steel plate to Sorrel Pumps.",
                      source="Alder Steel price list.md")
    base = _built(S, fake)
    c = _client(S)
    vendor = next(v for v in base["sec"]["vendors"] if v["name"] == "Alder Steel")
    calls0 = fake.calls
    c.post("/v1/overview/wrong", json={"table": "vendors", "row_id": vendor["id"], "reason": "other_company"})
    V.join(S)
    assert V.saved(S) is not base and fake.calls == calls0          # rebuilt, and no model was asked again


def test_the_build_sets_aside_documents_about_the_name_and_never_the_subjects_own():
    from canongraph.overview import subject as SJ
    reg = [{"doc_id": "im", "name": "Sorrel information memorandum.md", "head": "# Sorrel Pumps information memorandum"},
           {"doc_id": "al", "name": "supplier sheet.md",
            "head": "# Supplier sheet\n\nAlder Steel plate. Alder Steel delivers weekly. Alder Steel prices hold."}]
    recs = {"im": {"answers": [{"id": "company_name", "value": "Sorrel Pumps"}]}}
    ctx = SJ.analyse(reg, recs, None, {}, "", extra_others=["Alder Steel"])
    assert ctx.about.get("al", {}).get("about") == "other" and ctx.about["im"]["about"] == "subject"
    ctx = SJ.analyse(reg, recs, None, {}, "")
    assert (ctx.about.get("al") or {}).get("about") != "other"
    for own in ("Sorrel Pumps", "Sorrel", "Sorrel Pumps GmbH"):          # the build's own guard (add_other)
        ctx = SJ.analyse(reg, recs, None, {}, "", extra_others=[own])
        assert ctx.about["im"]["about"] == "subject" and not ctx.others


# ── check 6: the count in the header is the rows the page marks ───────────────────────────────────

def test_the_one_source_count_counts_only_rows_the_page_shows_the_mark_on(S, fake):  # noqa: F811
    from canongraph.overview import build as BD
    base = _built(S, fake)
    b = copy.deepcopy(base)
    src = next(r for r in b["sec"]["customers"] if r.get("source"))["source"]
    b["sec"]["locations"] = [{"id": "loc1", "name": "Graz", "source": copy.deepcopy(src)}]
    b["sec"]["technology_closed"] = [{"id": "tc1", "name": "Old Ledger", "source": copy.deepcopy(src)}]
    cust = b["sec"]["customers"][0]["id"]
    b["one_source"] = {i: {"document": "x.md", "doc_id": "x.md"} for i in ("loc1", "tc1", cust)}
    ov = BD.present(S, b)
    shown = [r["id"] for k in ("customers", "customer_segments", "technology", "vendors", "people", "headcount")
             for r in ov.get(k) or [] if (ov["row_marks"].get(r["id"]) or {}).get("one_source")]
    shown += [i["id"] for g in ov.get("products") or [] for i in g["items"] if (ov["row_marks"].get(i["id"]) or {}).get("one_source")]
    assert ov["one_source_count"] == len(shown) == 1


# ── check 6: the one-source check reads the texts once per build, not once per row ──────────────────────

def test_the_one_source_check_reads_each_text_once_and_answers_as_the_per_name_read(S, monkeypatch):  # noqa: F811
    from canongraph.overview import keydocs as K
    S.ingest_document("a.md", "Cedar Retail buys from us. Birch, Services.", source="a.md")
    S.ingest_document("b.md", "Nothing about it. Birch Services only.", source="b.md")
    S.ingest_document("c.md", "Cedar Retail again. Birch Services. CEDAR  retail.", source="c.md")
    store = S._store()
    names = ["Cedar Retail", "Birch Services", "Cedar", "Cedar Re", "Elm Grocers", "birch services"]
    plain = K.name_docs_finder(store)
    expected = {n: plain(n) for n in names}
    seen = []
    real = store.query
    monkeypatch.setattr(store, "query", lambda sql, *a, **k: (seen.append(sql), real(sql, *a, **k))[1])
    f = K.name_docs_finder(store)
    rows = [{"id": f"c{i}", "name": n, "source": {"doc_id": "zz.md", "document": "zz.md"}} for i, n in enumerate(names)]
    from canongraph.overview import wrong as WR2
    WR2.one_source({"customers": rows}, {}, set(), [], f)
    assert {n: f(n) for n in names} == expected
    assert not [q for q in seen if "LIKE" in q]                     # no scan of every text per name
