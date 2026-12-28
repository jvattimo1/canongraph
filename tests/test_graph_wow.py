"""CG 2.5 — "wow" graph quality: tables inside Word and PowerPoint, one node per real thing, the
right type for a country, the memory's SUBJECT as the hub, and the labelled eval that measures it.

DELIBERATE-BREAK checks (each applied, seen to fail, reverted):
  * `extract_pptx` not recursing into group shapes -> test_pptx_tables_and_groups_are_read fails.
  * `_raw_from_rows` returning None -> test_docx_table_is_a_table fails (and the pipeline test that
    reads a Word table's rows).
  * `identity.split_legal` ignoring legal forms -> test_fold_keys fails (Acme Shipping Limited no
    longer folds).
  * `identity.compatible` accepting two different legal forms -> test_fold_keys fails.
  * `_identity_pass` not retyping gazetteer names -> test_a_country_is_a_place_not_an_organization.
  * `subject.references` returning [] -> test_the_subject_becomes_the_hub fails (no competitor_of
    / works_at / measures to the subject).
  * `subject.infer` ignoring the margin -> test_no_subject_without_a_clear_lead fails.
"""
import io
import json
import os

import pytest

from canongraph import gazetteer, identity, subject
from canongraph import server as S
from canongraph import spotter as SP
from canongraph.extract import from_bytes
from canongraph.relpatterns import Mention


# ── DOCX / PPTX tables ──────────────────────────────────────────────────────────────────────

def _docx(paragraphs, table):
    import docx
    d = docx.Document()
    for p in paragraphs:
        d.add_paragraph(p)
    t = d.add_table(rows=len(table), cols=len(table[0]))
    for i, r in enumerate(table):
        for j, v in enumerate(r):
            t.cell(i, j).text = v
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def test_docx_table_is_a_table():
    data = _docx(["Our competitors."], [("Competitor", "HQ Country"), ("Seaquell Systems", "Norway"),
                                        ("OrbitMarine", "Greece")])
    doc = from_bytes(data, "c.docx")
    # the text is exactly what it always was: ` | `-joined rows
    assert "Seaquell Systems | Norway\n" in doc.text
    assert len(doc.tables) == 1
    t = doc.tables[0]
    assert t["header"] == ["Competitor", "HQ Country"]
    assert t["rows"] == [["Seaquell Systems", "Norway"], ["OrbitMarine", "Greece"]]
    a, b = t["spans"][0][0]
    assert doc.text[a:b] == "Seaquell Systems"
    a, b = t["spans"][1][1]
    assert doc.text[a:b] == "Greece"


def test_docx_key_value_grid_stays_text():
    data = _docx([], [("Founded", "2014"), ("Employees", "210")])
    doc = from_bytes(data, "kv.docx")
    assert doc.tables == [] and "Founded | 2014" in doc.text


def test_pptx_tables_and_groups_are_read():
    pptx = pytest.importorskip("pptx")
    from pptx import Presentation
    from pptx.util import Inches
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[5])
    s.shapes.title.text = "Top customers"
    tbl = s.shapes.add_table(3, 2, Inches(1), Inches(2), Inches(6), Inches(2)).table
    for i, r in enumerate([("Customer", "Country"), ("Harrowgate Shipping", "United Kingdom"),
                           ("Atlantic Reefer Lines", "Denmark")]):
        for j, v in enumerate(r):
            tbl.cell(i, j).text = v
    s2 = prs.slides.add_slide(prs.slide_layouts[5])
    s2.shapes.title.text = "Decisions"
    grp = s2.shapes.add_group_shape()
    tb = grp.shapes.add_textbox(Inches(1), Inches(2), Inches(6), Inches(1))
    tb.text_frame.text = "The Board approved the FY27 budget."
    buf = io.BytesIO()
    prs.save(buf)
    assert pptx is not None
    doc = from_bytes(buf.getvalue(), "deck.pptx")
    assert "Harrowgate Shipping | United Kingdom" in doc.text
    assert "The Board approved the FY27 budget." in doc.text
    assert len(doc.tables) == 1 and doc.tables[0]["page"] == 1
    a, b = doc.tables[0]["spans"][1][0]
    assert doc.text[a:b] == "Atlantic Reefer Lines"
    assert [sec.page for sec in doc.sections] == [1, 2]


# ── identity ────────────────────────────────────────────────────────────────────────────────

def test_fold_keys():
    fk = identity.fold_key
    same = [("Kestrel Point", "Kestrelpoint"), ("KESTREL POINT", "Kestrel Point Ltd"),
            ("Acme Shipping", "Acme Shipping Limited"), ("Mistral Tankers AS", "Mistral Tankers"),
            ("Sundaland Bunkering Pte Ltd", "Sundaland Bunkering"), ("Harbor's", "Harbor")]
    for a, b in same:
        assert identity.compatible(fk("organization", a), fk("organization", b)), (a, b)
    differ = [("Acme Ltd", "Acme Inc"), ("Acme", "Acme Holdings"), ("Fund II", "Fund III"),
              ("Acme", "Acme Group")]
    for a, b in differ:
        ka, kb = fk("organization", a), fk("organization", b)
        assert not (ka and kb and identity.compatible(ka, kb)), (a, b)
    # "as" is a legal form only in capitals; a topic is never folded; two letters are too short
    assert fk("organization", "Known as")[0] == "knownas"
    assert fk("topic", "Kestrel Point") is None and fk("organization", "AB") is None


def test_canonical_names_prefer_the_graph_then_the_batch():
    idx, exact = identity.graph_index([{"entity_type": "organization", "name": "Kestrelpoint",
                                         "properties": {"legal_name": "Kestrelpoint Analytics Ltd"}}])
    m = identity.canonical_names(
        {("organization", "Kestrel Point"): 2, ("organization", "Kestrelpoint Analytics Ltd"): 1,
         ("organization", "Acme Ltd"): 1, ("organization", "Acme Inc"): 1,
         ("organization", "Tern Ocean Analytics Limited"): 1, ("organization", "Tern Ocean"): 3},
        idx, exact, same=[("organization", "Tern Ocean Analytics Limited", "Tern Ocean")])
    assert m[("organization", "Kestrel Point")] == "Kestrelpoint"
    assert m[("organization", "Kestrelpoint Analytics Ltd")] == "Kestrelpoint"
    assert m[("organization", "Tern Ocean Analytics Limited")] == "Tern Ocean"
    assert ("organization", "Acme Ltd") not in m and ("organization", "Acme Inc") not in m


def test_defined_terms():
    text = ("between Tern Ocean Analytics Limited (“Tern Ocean” or the “Supplier”)"
            " and Harrowgate Shipping Limited (the “Customer”).")
    ms = []
    for n in ("Tern Ocean Analytics Limited", "Harrowgate Shipping Limited"):
        i = text.index(n)
        ms.append((i, i + len(n), n, "organization"))
    aliases, roles = identity.defined_terms(text, ms)
    assert [(a["name"], a["alias"]) for a in aliases] == [("Tern Ocean Analytics Limited",
                                                           "Tern Ocean")]
    assert {(r["name"], r["role"]) for r in roles} == {
        ("Tern Ocean Analytics Limited", "supplier"), ("Harrowgate Shipping Limited", "customer")}
    a, b = aliases[0]["span"]
    assert text[a:b].startswith("Tern Ocean Analytics Limited (") and text[a:b].endswith(")")


def test_gazetteer():
    assert gazetteer.is_place("Singapore") and gazetteer.is_place("the United Kingdom")
    assert gazetteer.place_kind("EMEA") == "region"
    assert not gazetteer.is_place("Kestrel Point") and not gazetteer.is_place("Singapore Airlines")


# ── the subject (pure) ──────────────────────────────────────────────────────────────────────

def _ms(text, pairs):
    out = []
    for n, t in pairs:
        i = text.index(n)
        out.append(Mention(i, i + len(n), n, t))
    return out


def test_infer_needs_titles_and_a_margin():
    docs = [{"doc_id": f"d{i}", "source": src, "text": body} for i, (src, body) in enumerate([
        ("KESTREL POINT - Board Meeting.pdf", "Board pack"),
        ("Kestrelpoint_Pipeline.xlsx", "Pipeline"),
        ("Tech strategy.docx", "Kestrel Point Technology Strategy"),
        ("Competitors.xlsx", "Seaquell and Brightwake")])]
    orgs = {"e1": ["Kestrel Point"], "e2": ["Seaquell"], "e3": ["Brightwake"]}
    got = subject.infer(docs, orgs, {"d3": {"e2": 1, "e3": 1}})
    assert got["entity_id"] == "e1" and got["titled_documents"] == 3


def test_no_subject_without_a_clear_lead():
    docs = [{"doc_id": "a", "source": "Acme review.docx", "text": "x"},
            {"doc_id": "b", "source": "Birch review.docx", "text": "y"},
            {"doc_id": "c", "source": "Acme and Birch.docx", "text": "z"}]
    assert subject.infer(docs, {"a": ["Acme"], "b": ["Birch"]}) is None


def test_references_and_constructions():
    t = ("Our main competitors are Seaquell, OrbitMarine and Tidecrest Data. Technologies we use: "
         "Python, Go and React. Key customers include Harrowgate Shipping and Atlantic Reefer "
         "Lines. Acme's customers include Birch Ltd.")
    ms = _ms(t, [("Seaquell", "organization"), ("OrbitMarine", "organization"),
                 ("Tidecrest Data", "organization"), ("Python", "technology"),
                 ("Go", "technology"), ("React", "technology"),
                 ("Harrowgate Shipping", "organization"), ("Atlantic Reefer Lines", "organization"),
                 ("Acme", "organization"), ("Birch Ltd", "organization")])
    refs = subject.references(t, "Tern Ocean")
    assert [t[r.start:r.end] for r in refs] == ["Our", "we"]
    rels = {"competitor_of": ("organization", "organization"),
            "uses": ("organization", "technology"),
            "customer_of": ("organization", "organization")}
    from canongraph import relpatterns
    allms = sorted(ms + refs, key=lambda m: (m.start, -m.end))
    got = {(r["rel_key"], r["from_key"], r["to_key"])
           for r in relpatterns.find_relations(t, allms, rels)}
    got |= {(r["rel_key"], r["from_key"], r["to_key"])
            for r in subject.construction_findings(t, "Tern Ocean", allms, rels,
                                                   frozenset({"technology"}))}
    assert ("competitor_of", "Tern Ocean", "Tidecrest Data") in got
    assert ("uses", "Tern Ocean", "Go") in got
    assert ("customer_of", "Atlantic Reefer Lines", "Tern Ocean") in got
    # another organization's customers are not the subject's
    assert ("customer_of", "Birch Ltd", "Tern Ocean") not in got


def test_role_findings_skip_people_placed_elsewhere():
    t = "Present: Dana Whitfield (CEO), Priya Raman (Harbourline Capital), Henrik Lund (Chair)."
    persons = []
    from canongraph import relpatterns
    ms = _ms(t, [("Dana Whitfield", "person"), ("Priya Raman", "person"),
                 ("Harbourline Capital", "organization"), ("Henrik Lund", "person")])
    for p in relpatterns.find_properties(t, ms):
        if p["prop"] == "role":
            persons.append({"name": p["mention"].name, "role": p["value"], "span": p["span"],
                            "sentence": p["sentence"]})
    rels = {"works_at": ("person", "organization"), "member_of": ("person", "organization")}
    got = {(r["rel_key"], r["from_key"]) for r in subject.role_findings(
        t, "Tern Ocean", persons, {"Priya Raman"}, [m for m in ms if m.type == "organization"],
        rels)}
    assert got == {("works_at", "Dana Whitfield"), ("member_of", "Henrik Lund")}


def test_role_findings_skip_a_possessive_owner():
    """ "Its CEO" belongs to whatever was named before — here a competitor, not the subject.
    DELIBERATE-BREAK (applied, failed, restored): without the possessive guard Owen Pratt was
    placed at the subject (the anaphora corpus's one new wrong edge)."""
    t = "Meditrack competes with Tern Ocean on price. Its CEO, Owen Pratt, visited in June."
    from canongraph import relpatterns
    ms = _ms(t, [("Meditrack", "organization"), ("Tern Ocean", "organization"),
                 ("Owen Pratt", "person")])
    persons = [{"name": p["mention"].name, "role": p["value"], "span": p["span"],
                "sentence": p["sentence"]}
               for p in relpatterns.find_properties(t, ms) if p["prop"] == "role"]
    assert persons, "the role property itself is still read"
    rels = {"works_at": ("person", "organization")}
    assert subject.role_findings(t, "Tern Ocean", persons, set(),
                                 [m for m in ms if m.type == "organization"], rels) == []


# ── the pipeline, with a fake extractor ─────────────────────────────────────────────────────

PEOPLE = ["Dana Whitfield", "Elif Sandoval", "Priya Raman"]
ORGS = ["Tern Ocean Analytics Limited", "Tern Ocean", "TernOcean", "Seaquell", "Tidecrest Data",
        "Harbourline Capital", "Singapore", "Harrowgate Shipping Limited", "Harrowgate Shipping"]
METRICS = ["ARR", "Gross margin"]


def _span(text, s, conf=0.99):
    import re
    out = []
    for m in re.finditer(r"(?<!\w)" + re.escape(s) + r"(?!\w)", text):
        out.append({"text": s, "start": m.start(), "end": m.end(), "confidence": conf})
    return out


class Fake:
    def create_schema(self):
        return self

    def __getattr__(self, name):
        return lambda *a, **k: self

    def extract(self, text, schema, **kw):
        ents = {"person": [x for p in PEOPLE for x in _span(text, p)],
                "organization": [x for o in ORGS for x in _span(text, o)],
                "metric": [x for m in METRICS for x in _span(text, m)]}
        # longest-first: drop an org span inside a longer org span
        orgs = sorted(ents["organization"], key=lambda e: -(e["end"] - e["start"]))
        kept = []
        for e in orgs:
            if not any(k["start"] <= e["start"] and e["end"] <= k["end"] for k in kept):
                kept.append(e)
        ents["organization"] = kept
        return {"entities": ents, "relation_extraction": {}}


@pytest.fixture()
def uni(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_AUTO_ACCEPT_MIN", "CG_AUTH_TOKEN", "CG_TOKENS", "CG_AUTONOMY", "CG_CONDUCTOR",
              "CG_TABLE_GRAPH", "CG_REL_PATTERNS", "CG_ADMISSION", "CANONGRAPH_LOCK_MEMORIES",
              "CG_SUBJECT"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "on")
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    monkeypatch.setenv("CG_AUTONOMY_TENTATIVE", "on")
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    SP._reset_for_tests()
    monkeypatch.setattr(SP, "model", lambda: Fake())
    from canongraph import profile as P
    P.create_profile("uni", topology_src="topologies/universal.yaml")
    P.set_active_profile("uni")
    S._reset_backend()
    yield tmp_path
    S._reset_backend()
    SP._reset_for_tests()


def _graph():
    s = S._store()
    ents = {r["entity_id"]: (r["entity_type"], json.loads(r["properties"]), bool(r["demoted"]))
            for r in s.query("SELECT entity_id, entity_type, properties, demoted FROM entity")}
    rels = {(r["rel_key"], ents[r["from_entity_id"]][1].get("name"),
             ents[r["to_entity_id"]][1].get("name"))
            for r in s.query("SELECT rel_key, from_entity_id, to_entity_id, demoted "
                             "FROM relationship") if not r["demoted"]}
    return ents, rels


def test_a_country_is_a_place_not_an_organization(uni):
    S.ingest_document("m.md", "Tern Ocean opened an office. Singapore is the fastest-growing "
                              "market.", source="m.md")
    ents, _ = _graph()
    types = {p.get("name"): t for t, p, _d in ents.values()}
    assert types.get("Singapore") == "place"


def test_spellings_and_legal_forms_fold_into_one_node(uni):
    S.ingest_document("a.md", "TernOcean signed a deal. Tern Ocean grew fast.", source="a.md")
    S.ingest_document("b.md", "Harrowgate Shipping renewed. Later Harrowgate Shipping Limited "
                              "paid.", source="b.md")
    ents, _ = _graph()
    orgs = sorted(p.get("name") for t, p, d in ents.values() if t == "organization")
    assert sum(1 for n in orgs if n.replace(" ", "").casefold() == "ternocean") == 1, orgs
    hs = [p for t, p, d in ents.values() if (p.get("name") or "").startswith("Harrowgate")]
    assert len(hs) == 1 and hs[0]["name"] == "Harrowgate Shipping"
    assert hs[0].get("legal_name") == "Harrowgate Shipping Limited"


def test_the_subject_becomes_the_hub(uni):
    S.ingest_document(
        "Tern Ocean board minutes.md",
        "Board minutes\n\nTern Ocean Analytics Limited (\"TernOcean\" or the \"Company\")\n"
        "Present: Dana Whitfield (CEO), Priya Raman (Harbourline Capital).\n"
        "The Company competes with Seaquell and Tidecrest Data.\n"
        "The Company's CTO, Elif Sandoval, presented.\n"
        "ARR reached $24.1M.\n", source="Tern Ocean board minutes.md")
    S.ingest_document("TernOcean strategy.md",
                      "TernOcean strategy\n\nOur main competitors are Seaquell and Tidecrest Data. "
                      "Gross margin is 71%.\n", source="TernOcean strategy.md")
    rep = S._subject_pass()
    assert rep["subject"] and rep["anchored_documents"] == 2, rep
    _ents, rels = _graph()
    # the subject is the node the minutes' legal name and the strategy's brand both landed on
    subj = next(n for t, pr, _d in _ents.values() if t == "organization"
                for n in [pr.get("name") or ""] if n.replace(" ", "").casefold().startswith("ternocean"))
    comp = {frozenset((a, b)) for r, a, b in rels if r == "competitor_of"}   # symmetric
    assert frozenset((subj, "Seaquell")) in comp and frozenset((subj, "Tidecrest Data")) in comp, comp
    assert ("works_at", "Dana Whitfield", subj) in rels
    assert ("works_at", "Elif Sandoval", subj) in rels
    assert ("measures", "ARR", subj) in rels
    assert ("measures", "Gross margin", subj) in rels
    # Priya is placed at her own firm, never at the subject
    assert ("works_at", "Priya Raman", subj) not in rels
    # every anchored finding cites its sentence AND the span naming the subject
    from canongraph.autonomy import logfold
    fold = logfold.cached(S._store())
    anch = [p for p in fold.proposals.values() if (p.get("signals") or {}).get("anchor")]
    assert anch and all(len(p.get("evidence") or []) >= 1 for p in anch)
    assert any(len(p["evidence"]) == 2 for p in anch)
    # idempotent: a second pass files nothing new
    before = len(fold.proposals)
    S._subject_pass()
    assert len(logfold.cached(S._store()).proposals) == before


def test_the_subject_pass_is_off_switchable(uni, monkeypatch):
    monkeypatch.setenv("CG_SUBJECT", "off")
    assert S._subject_pass() == {"skipped": "CG_SUBJECT=off"}


# ── the labelled eval's scorer ──────────────────────────────────────────────────────────────

def test_wow_scorer_counts_duplicates_types_and_the_hub():
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "scripts", "eval"))
    import graph_quality as GQ
    gold = {"subject": "Acme", "entities": [
        {"name": "Acme", "types": ["organization"], "aliases": ["Acme Ltd"]},
        {"name": "Birch", "types": ["organization"], "aliases": []},
        {"name": "Norway", "types": ["place"], "aliases": []}],
        "relations": [{"rels": ["competitor_of"], "from": "Birch", "to": "Acme",
                       "symmetric": True}],
        "properties": [{"entity": "Birch", "prop": "pricing", "value": "per vessel"}],
        "not_nodes": ["CEO"]}
    ents = [{"entity_id": "1", "entity_type": "organization", "name": "Acme", "properties": {}},
            {"entity_id": "2", "entity_type": "organization", "name": "Acme Ltd",
             "properties": {}},
            {"entity_id": "3", "entity_type": "organization", "name": "Birch",
             "properties": {"pricing": "Per vessel"}},
            {"entity_id": "4", "entity_type": "organization", "name": "Norway", "properties": {}},
            {"entity_id": "5", "entity_type": "person", "name": "CEO", "properties": {}}]
    rels = [{"rel_key": "competitor_of", "from_entity_id": "1", "to_entity_id": "3"},
            {"rel_key": "customer_of", "from_entity_id": "4", "to_entity_id": "1"}]
    r = GQ.wow_score_rows(ents, rels, gold)
    assert r["entity_recall"] == 1.0 and r["duplicate_nodes"] == 1
    assert r["type_accuracy"] == 0.75 and r["mistyped"] == {"place->organization": 1}
    assert r["junk_nodes"] == 1 and r["property_recall"] == 1.0
    assert r["relations"]["precision"] == 0.5 and r["relations"]["recall"] == 1.0
    assert r["subject"]["degree"] == 2 and r["subject"]["degree_rank"] == 1
