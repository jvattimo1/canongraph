"""cg203 — review of cg201 (the Overview is about the project's subject). Each test failed before its
fix. Invented names only (Larch, Alder, Birch, Oak)."""
from starlette.testclient import TestClient

from canongraph.overview import ask as AK, build as BD, personal as PS, subject as SJ, view as V
from tests.test_cg167_overview import S, Fake, _ans, _on  # noqa: F401
from tests.test_cg201_subject import AT, IM, LT, _asked, _fake, _project


def _rec(c):
    return {"answers": [{"id": "company_name", "value": c}]}


IM_DOC = {"doc_id": "im", "name": "Larch Parking information memorandum.pdf",
          "head": "# Larch Parking information memorandum\nLarch Parking operates car parks."}
IM_META = {"doc_id": "im", "name": IM_DOC["name"], "role": "cim", "priority": 0}


def _about(docs, answers, metas=(), project="P1"):
    recs = {"im": _rec("Larch Parking")}
    recs.update({k: _rec(v) for k, v in answers.items()})
    ctx = SJ.analyse([IM_DOC] + list(docs), recs, None, {}, project, [IM_META] + list(metas))
    return {d["doc_id"]: ctx.kind(d["doc_id"]) for d in docs}, ctx


def _key(doc_id, name, role="management_presentation", priority=1):
    return {"doc_id": doc_id, "name": name, "role": role, "priority": priority}


# ── 1. a key document's answer that is the subject's code name or its own group is never "other" ──

def test_a_code_name_answer_never_sets_the_subjects_documents_aside():
    docs = [{"doc_id": "mp", "name": "Management presentation.pdf", "head": "# Project Lime\nManagement presentation"},
            {"doc_id": "fm", "name": "Project Lime financial model.xlsx", "head": "Project Lime model"}]
    got, ctx = _about(docs, {"mp": "Project Lime"}, [_key("mp", "Management presentation.pdf")])
    assert got == {"mp": "unknown", "fm": "unknown"}
    assert ctx.subject["name"] == "Larch Parking" and ctx.others == {}


def test_the_subjects_group_or_short_name_is_not_another_company():
    for ans in ("Larch Group", "Larch Holdings", "Larch"):
        docs = [{"doc_id": "mp", "name": "Management presentation.pdf", "head": "# Larch\nLarch Group overview"},
                {"doc_id": "fm", "name": "Larch budget.xlsx", "head": "Larch budget"},
                {"doc_id": "tn", "name": "Tech notes.pdf",
                 "head": "# Tech notes\n" + "Larch runs Birch Ledger. " * 6 + "Larch Parking IT."}]
        got, _ctx = _about(docs, {"mp": ans}, [_key("mp", "Management presentation.pdf")])
        assert "other" not in got.values(), (ans, got)


# ── 2. the subject's own mentions never count as another company's; a title naming the subject ──

def test_another_company_sharing_a_word_with_the_subject_is_not_counted_in_the_subjects_name():
    docs = [{"doc_id": "o", "name": "Peer.pdf", "head": "x"},
            {"doc_id": "n", "name": "Ops note.pdf", "head": "# Operations\nLarch Parking grew. " + "Parking demand rose. " * 4}]
    got, _ctx = _about(docs, {"o": "Parking Holdings"}, [_key("o", "Peer.pdf", "dd_report", 2)])
    assert got["o"] == "other" and got["n"] == "subject"


def test_a_benchmark_naming_the_subject_in_its_title_is_not_set_aside():
    docs = [{"doc_id": "a", "name": "Alder.pdf", "head": "x"},
            {"doc_id": "b", "name": "Benchmark Larch Parking vs Alder Mobility.pdf",
             "head": "# Benchmark\n" + "Alder Mobility revenue. " * 10 + "Larch Parking"}]
    got, _ctx = _about(docs, {"a": "Alder Mobility"}, [_key("a", "Alder.pdf", "technology_dd", 2)])
    assert got["a"] == "other" and got["b"] != "other"


# ── 3. another company's first word alone: never an ordinary word, a place or the subject's word ──

def test_an_ordinary_or_place_first_word_alone_never_sets_a_document_aside():
    for other in ("City Parking Ltd", "Netherlands Parking BV", "Delta Mobility", "Park Systems",
                  "December Holdings", "Blue Wave", "Alpha Partners"):
        first = other.split()[0]
        docs = [{"doc_id": "o", "name": "Peer.pdf", "head": "x"},
                {"doc_id": "f", "name": f"{first} contracts.xlsx", "head": "contracts"}]
        got, _ctx = _about(docs, {"o": other}, [_key("o", "Peer.pdf", "dd_report", 2)])
        assert got["o"] == "other" and got["f"] == "unknown", (other, got)
    # a distinctive first word still names the other company's documents
    got, _ctx = _about([{"doc_id": "o", "name": "Peer.pdf", "head": "x"},
                        {"doc_id": "f", "name": "Alder technology report.pdf", "head": "x"}],
                       {"o": "Alder Mobility"}, [_key("o", "Peer.pdf", "dd_report", 2)])
    assert got["f"] == "other"


# ── 4. a person's question is never asked of a document about another company ──

def test_a_persons_question_never_reads_a_set_aside_document(S, tmp_path):  # noqa: F811
    _project(S, tmp_path, workbooks=False)
    base = BD.collect(S, _fake())
    assert AT in {d for d, v in base["doc_about"].items() if v["about"] == "other"}
    f2 = Fake(script={})
    AK.ask(S, "Who owns the company?", "value", caller=f2)
    assert _asked(f2, AT) == [], "the Alder report was sent with the person's question"
    assert _asked(f2, IM) or _asked(f2, LT)


# ── 5. the route: no control or bidi characters in a company name ──

def test_the_route_refuses_control_and_bidi_characters(S, tmp_path):  # noqa: F811
    _project(S, tmp_path, workbooks=False)
    V.build_now(S, _fake())
    c = TestClient(S.build_rest_app())
    url = "/v1/overview/about"
    for bad in ("Birch‮Holdings", "Birch\x00Holdings", "Birch⁦Holdings", "Birch\x1bHoldings"):
        for body in ({"doc_id": LT, "about": "other", "company": bad}, {"subject": {"name": bad}},
                     {"subject": {"name": "Birch", "aliases": [bad]}}):
            r = c.post(url, json=body)
            assert r.status_code == 400, (repr(bad), body)
    assert PS.subject_word(S._store()) is None
    assert LT not in PS.doc_about_words(S._store())


# ── 6. two memoranda: the company more of the project's documents are about wins, not the alphabet ──

def test_with_two_memoranda_the_company_most_documents_answer_wins():
    reg = [{"doc_id": "Alder Mobility information memorandum.pdf", "name": "Alder Mobility information memorandum.pdf",
            "head": "# Alder Mobility information memorandum"},
           {"doc_id": "Larch Parking information memorandum.pdf", "name": "Larch Parking information memorandum.pdf",
            "head": "# Larch Parking information memorandum"},
           {"doc_id": "Larch vendor due diligence report.pdf", "name": "Larch vendor due diligence report.pdf",
            "head": "# Vendor due diligence report"},
           {"doc_id": "Larch management presentation.pdf", "name": "Larch management presentation.pdf",
            "head": "# Management presentation"}]
    recs = {reg[0]["doc_id"]: _rec("Alder Mobility"), reg[1]["doc_id"]: _rec("Larch Parking"),
            reg[2]["doc_id"]: _rec("Larch Parking B.V."), reg[3]["doc_id"]: _rec("Larch Parking")}
    ctx = SJ.analyse(reg, recs, None, {}, "P1")            # as build.select calls it (no metas)
    assert ctx.subject["name"] == "Larch Parking", ctx.subject
    assert ctx.kind(reg[0]["doc_id"]) == "other"
