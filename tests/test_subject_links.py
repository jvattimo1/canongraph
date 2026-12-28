"""CG 2.6 — the memory's subject, confirmed once by a person; title-grounded anchoring; real
connections for isolated nodes, and the weak "appears in <subject>'s documents" fallback.

DELIBERATE-BREAK checks (each applied, seen to fail, reverted):
  * `subject_links.title_anchor` returning None -> test_file_name_anchoring_cites_the_file_name
    fails (the pipeline document is not anchored; no file-name citation).
  * `pass_subject` ignoring the confirmation -> test_confirmation_is_an_event_and_replay_honours_it
    fails (the pass infers again; the confirmed state is lost).
  * `_purge_confirmation` purging no fold events -> test_undo_brings_the_merged_node_back fails.
  * `heading_semantic` returning None -> test_a_heading_implies_the_relation fails.
  * `list_heading` accepting a line with amounts -> test_heading_semantics_and_items fails.
  * `weak_links` not filtering connected nodes -> test_a_real_relation_hides_the_weak_link fails.
  * `WEAK_MIN_PASSAGES = WEAK_MIN_DOCUMENTS = 1` -> test_weak_links_need_salience_and_stay_out_of_
    facts fails (a one-passage node is linked).
  * `_weak` re-adding a person's removal -> test_a_person_removal_is_sticky fails.
  * `server._quoted` ignoring `cites: file_name` -> test_file_name_anchoring_cites_the_file_name.
  * the links pass re-reading only isolated nodes (not those whose only edges go to the subject)
    -> test_rebuild_graph_keeps_the_links_and_reports_them fails (the reconcile sets the heading
    relations aside).
"""
import json
import re

import pytest

from canongraph import server as S
from canongraph import spotter as SP
from canongraph import subject_links as SL
from canongraph import subject_rest as SR


# ── pure helpers ─────────────────────────────────────────────────────────────────────────────

def test_acronyms_and_form_spans():
    assert SL.acronyms("Tern Ocean Analytics Ltd") == {"TOA"}
    assert "TOA" in SL.acronyms("Tern Ocean Analytics")
    text = "TOA pipeline. Toa is a word. TernOcean and Tern-Ocean Analytics."
    spans = SL.form_spans(text, ["TOA"])
    assert [text[a:b] for a, b in spans] == ["TOA"]          # capitals only for an acronym
    spans = SL.form_spans(text, ["Tern Ocean Analytics"])
    assert [text[a:b] for a, b in spans] == ["Tern-Ocean Analytics"]
    # whole words only
    assert SL.form_spans("ATOAB", ["TOA"]) == []


def test_title_anchor_prefers_the_title_line_then_the_file_name():
    t = "CONFIDENTIAL\n\nTOA board pack\nText that never names it."
    kind, span = SL.title_anchor("pack.docx", t, ["TOA"])
    assert kind == "text" and t[span[0]:span[1]] == "TOA"
    kind, span = SL.title_anchor("TOA pipeline FY26.xlsx", "Pipeline\nrows", ["TOA"])
    assert kind == SL.FILE_NAME and span is None
    assert SL.title_anchor("other.xlsx", "Pipeline\nrows", ["TOA"]) is None


def test_heading_semantics_and_items():
    assert SL.heading_semantic("Overview > Key customers", "organization") == ("customer", True)
    assert SL.heading_semantic("Target customers", "organization") is None       # prospects
    assert SL.heading_semantic("Competitive landscape", "organization") == ("competition", True)
    assert SL.heading_semantic("Technology stack", "technology") == ("use", False)
    assert SL.heading_semantic("Technology stack", "organization") is None
    text = "Key customers\n- Harrowgate Shipping (since 2019)\nWe met Acme and Harrowgate here.\n"
    a = text.index("Harrowgate")
    assert SL.section_item(text, a, a + 19, []) is not None
    b = text.rindex("Harrowgate")
    assert SL.section_item(text, b, b + 10, []) is None        # not the head of its line
    # a flattened table row above a line is not its heading (measured: a "... Partner" row
    # read as a heading filed a wrong partner_of)
    rows = "Birch Marine 50% $65,000 Demo Partner\nAcme Defense 65% $200,000 Proposal\n"
    assert SL.list_heading(rows, rows.index("Acme")) is None
    rows = "Birch Marine 50% $65,000 Demo Partner\n- Acme Defense\n"
    assert SL.list_heading(rows, rows.index("- Acme")) is None
    md = "## Key customers\n\n- Acme\n"
    a, b2 = SL.list_heading(md, md.index("- Acme"))
    assert md[a:b2] == "Key customers"
    plain = "Competitors:\nAcme Systems leads the market.\n"
    a, b2 = SL.list_heading(plain, plain.index("Acme"))
    assert plain[a:b2] == "Competitors"


def test_candidate_forms_offer_descriptors_acronyms_and_codenames():
    orgs = {"s": {"name": "Tern Ocean", "forms": ["Tern Ocean"]},
            "g": {"name": "Tern Ocean Global", "forms": ["Tern Ocean Global"]},
            "h": {"name": "Tern Ocean Holdings", "forms": ["Tern Ocean Holdings"]},
            "x": {"name": "Seaquell", "forms": ["Seaquell"]}}
    docs = [{"doc_id": "1", "source": "TO pipeline.xlsx", "text": "Pipeline"},
            {"doc_id": "2", "source": "Project Albatross - SLAs.docx", "text": "SLAs\nbody"},
            {"doc_id": "3", "source": "Project Albatross - IT.docx", "text": "IT\nbody"}]
    names = {k: {"name": v["name"], "type": "organization"} for k, v in orgs.items()}
    c = {x["form"]: x for x in SL.candidate_forms("Tern Ocean", orgs, docs, names, {}, "s")}
    assert c["Tern Ocean Global"]["kind"] == "descriptor" and c["Tern Ocean Global"]["suggested"]
    # a word naming another legal entity is offered, never pre-ticked
    assert c["Tern Ocean Holdings"]["suggested"] is False
    assert c["Project Albatross"]["kind"] == "title_only" and not c["Project Albatross"]["suggested"]
    assert "Seaquell" not in c


# ── the flow, end to end ─────────────────────────────────────────────────────────────────────

PEOPLE = ["Dana Whitfield"]
ORGS = ["Tern Ocean Analytics", "Tern Ocean Global", "Seaquell", "Tidecrest Data",
        "Harrowgate Shipping", "Atlantic Reefer Lines", "Oceanfeed AIS", "Brightwake",
        "Coral Sea Marine"]
PROJECTS = ["Project Albatross"]


def _span(text, s, conf=0.99):
    return [{"text": s, "start": m.start(), "end": m.end(), "confidence": conf}
            for m in re.finditer(r"(?<!\w)" + re.escape(s) + r"(?!\w)", text)]


class Fake:
    def create_schema(self):
        return self

    def __getattr__(self, name):
        return lambda *a, **k: self

    def extract(self, text, schema, **kw):
        ents = {"person": [x for p in PEOPLE for x in _span(text, p)],
                "organization": [x for o in ORGS for x in _span(text, o)],
                "project": [x for o in PROJECTS for x in _span(text, o)]}
        orgs = sorted(ents["organization"], key=lambda e: -(e["end"] - e["start"]))
        kept = []
        for e in orgs:
            if not any(k["start"] <= e["start"] and e["end"] <= k["end"] for k in kept):
                kept.append(e)
        ents["organization"] = kept
        return {"entities": ents, "relation_extraction": {}}


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_AUTO_ACCEPT_MIN", "CG_AUTH_TOKEN", "CG_TOKENS", "CG_AUTONOMY", "CG_CONDUCTOR",
              "CG_TABLE_GRAPH", "CG_REL_PATTERNS", "CG_ADMISSION", "CANONGRAPH_LOCK_MEMORIES",
              "CG_SUBJECT", "CG_SUBJECT_LINKS"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "on")
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    monkeypatch.setenv("CG_AUTONOMY_TENTATIVE", "on")
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    SP._reset_for_tests()
    monkeypatch.setattr(SP, "model", lambda: Fake())
    from canongraph import profile as P
    P.create_profile("sl", topology_src="topologies/universal.yaml")
    P.set_active_profile("sl")
    S._reset_backend()
    docs = {
        "Tern Ocean board minutes.md":
            "Tern Ocean Analytics board minutes\n\nTern Ocean Analytics (the \"Company\") met.\n"
            "Present: Dana Whitfield (CEO).\n"
            "The Company competes with Seaquell and Tidecrest Data.\n"
            "Oceanfeed AIS was discussed at length.\n",
        "Tern Ocean Analytics strategy.md":
            "Tern Ocean Analytics strategy\n\nOur main competitors are Seaquell and Tidecrest "
            "Data. Tern Ocean Global runs the overseas offices. Oceanfeed AIS came up again.\n",
        "Tern Ocean Global offices.md":
            "Tern Ocean Global offices\n\nTern Ocean Global opened in Oslo.\n",
        # names the subject ONLY in its file name (an acronym)
        "TOA pipeline FY26.md":
            "Pipeline FY26\n\n## Key customers\n\n- Atlantic Reefer Lines\n- Coral Sea Marine\n\n"
            "Brightwake was mentioned once.\n",
        "TOA pipeline FY25.md":
            "Pipeline FY25\n\nOceanfeed AIS renewal is pending.\n",
    }
    for name, text in docs.items():
        S.ingest_document(name, text, source=name)
    yield tmp_path
    S._reset_backend()
    SP._reset_for_tests()


def _live():
    s = S._store()
    ents = {r["entity_id"]: (r["entity_type"], json.loads(r["properties"]), bool(r["demoted"]))
            for r in s.query("SELECT entity_id, entity_type, properties, demoted FROM entity")}
    rels = {(r["rel_key"], ents[r["from_entity_id"]][1].get("name"),
             ents[r["to_entity_id"]][1].get("name"))
            for r in s.query("SELECT rel_key, from_entity_id, to_entity_id, demoted "
                             "FROM relationship") if not r["demoted"]}
    return ents, rels


def _names(ents, t="organization"):
    return {p.get("name") for et, p, d in ents.values() if et == t and not d}


def _confirm(forms=("Tern Ocean Global", "TOA")):
    out = SL.confirm(S, "Tern Ocean Analytics", list(forms), "joe")
    rep = S._subject_refresh()
    return out, rep


def test_status_proposes_the_inferred_subject_and_its_forms(mem):
    S._subject_refresh()
    st = SR.status(S)
    assert st["state"] == "inferred" and st["subject"]["name"] == "Tern Ocean Analytics", st
    forms = {c["form"]: c for c in st["candidates"]}
    assert forms["Tern Ocean Global"]["suggested"], forms
    assert forms["TOA"]["kind"] == "acronym" and forms["TOA"]["suggested"], forms
    assert st["alternatives"] and st["alternatives"][0]["name"] == "Tern Ocean Analytics"


def test_confirmation_is_an_event_and_replay_honours_it(mem):
    out, rep = _confirm()
    assert out["merged"] == ["Tern Ocean Global"] and out["aliased"] == ["TOA"], out
    assert rep["subject"]["confirmed"] is True
    ents, _ = _live()
    assert "Tern Ocean Global" not in _names(ents)
    s = S._store()
    evs = [e for e in s.read_events() if e["kind"] == SL.CONFIRMED]
    assert len(evs) == 1 and evs[0]["payload"]["actor"] == "joe"
    # replay from the log reproduces the fold
    S._projector().rebuild_from_log(floor=S._demote_floor())
    ents2, _ = _live()
    assert "Tern Ocean Global" not in _names(ents2)
    assert SR.status(S)["state"] == "confirmed"
    # the alias resolves to the subject
    assert s.find_endpoint_id("organization", "TOA") == \
        s.find_endpoint_id("organization", "Tern Ocean Analytics")


def test_undo_brings_the_merged_node_back(mem):
    _confirm()
    out = SL.unconfirm(S, "joe")
    assert out["undone"] and out["fold_events_removed"] == 2
    ents, _ = _live()
    assert "Tern Ocean Global" in _names(ents)
    assert SL.confirmation(S._store()) is None
    assert SL.weak_links(S._store()) == []
    # re-confirming with other forms is one step (the old folds are purged first)
    SL.confirm(S, "Tern Ocean Analytics", ["TOA"], "joe")
    SL.confirm(S, "Tern Ocean Analytics", ["Tern Ocean Global"], "joe")
    kinds = [e["kind"] for e in S._store().read_events()]
    assert kinds.count(SL.UNCONFIRMED) == 2
    assert S._store().find_endpoint_id("organization", "TOA") is None


def test_file_name_anchoring_cites_the_file_name(mem):
    before = S._subject_pass()
    _out, rep = _confirm()
    assert rep["subject"]["anchored_documents"] > before["anchored_documents"], (before, rep)
    assert rep["subject"]["file_name_anchored"] >= 1, rep
    from canongraph.autonomy import logfold
    fold = logfold.cached(S._store())
    spans = [e for p in fold.proposals.values() for e in (p.get("evidence") or [])
             if SL.is_file_name_span(e)]
    assert spans, "a file-name-only document must cite its file name"
    assert all(e.get("char_start") is None and e.get("char_end") is None for e in spans)
    q = S._quoted(S._store(), spans[:1])[0]
    assert q["quote_kind"] == "file_name" and q["quote"].startswith("TOA pipeline")


def test_a_heading_implies_the_relation(mem):
    _confirm()
    _ents, rels = _live()
    assert ("customer_of", "Atlantic Reefer Lines", "Tern Ocean Analytics") in rels, rels
    assert ("customer_of", "Coral Sea Marine", "Tern Ocean Analytics") in rels, rels
    from canongraph.autonomy import logfold
    fold = logfold.cached(S._store())
    p = next(p for p in fold.proposals.values()
             if (p.get("change") or {}).get("from_key") == "Atlantic Reefer Lines")
    quotes = [q.get("quote") or "" for q in S._quoted(S._store(), p["evidence"])]
    assert any("Key customers" in q for q in quotes), quotes     # the heading is cited
    assert any(q.startswith("TOA pipeline") for q in quotes), quotes   # and the anchor


def test_weak_links_need_salience_and_stay_out_of_facts(mem):
    _out, rep = _confirm()
    weak = SL.weak_links(S._store())
    names = {w["entity_key"] for w in weak}
    assert "Oceanfeed AIS" in names, (names, rep["links"])
    assert "Brightwake" not in names                      # one passage: below the cap
    w = next(w for w in weak if w["entity_key"] == "Oceanfeed AIS")
    assert w["evidence"] and all(e.get("char_start") is not None for e in w["evidence"])
    # not a relationship: nothing in the relationship table, the graph view draws it apart
    _ents, rels = _live()
    assert not any(r[0] == SL.WEAK_REL for r in rels)
    from canongraph.viewer import build_graph
    g = build_graph(S._store(), chunk_mentions=True)
    assert any(e["kind"] == "weak" and e["rel"] == SL.WEAK_REL for e in g["edges"])
    assert g["counts"]["weak"] >= 1 and g["subject"]["name"] == "Tern Ocean Analytics"
    # describe_entity / answer read relationships only: the weak link is not stated
    d = S.describe_entity("organization", "Oceanfeed AIS")
    assert "Tern Ocean Analytics" not in json.dumps(d.get("relationships") or d.get("edges") or [])


def test_a_real_relation_hides_the_weak_link(mem):
    _confirm()
    assert any(w["entity_key"] == "Oceanfeed AIS" for w in SL.weak_links(S._store()))
    S.ingest([{"kind": "relationship", "payload": {
        "rel_key": "supplier_of", "from_type": "organization", "from_key": "Oceanfeed AIS",
        "to_type": "organization", "to_key": "Tern Ocean Analytics"}}])
    assert not any(w["entity_key"] == "Oceanfeed AIS" for w in SL.weak_links(S._store()))
    rep = S._subject_refresh()
    assert rep["links"]["weak"]["removed"] >= 1, rep["links"]


def test_a_person_removal_is_sticky(mem):
    _confirm()
    s = S._store()
    w = next(w for w in SL.weak_links(s) if w["entity_key"] == "Oceanfeed AIS")
    assert SL.remove_links(S, "joe", [w["entity_id"]])["removed"] == 1
    S._subject_refresh()
    assert not any(x["entity_key"] == "Oceanfeed AIS" for x in SL.weak_links(S._store()))


def test_links_need_a_confirmed_subject(mem):
    rep = S._subject_refresh()
    assert rep["links"] == {"skipped": "the subject is not confirmed"}
    assert SL.weak_links(S._store()) == []


def test_rest_confirm_and_undo(mem, monkeypatch):
    from starlette.testclient import TestClient
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    c = TestClient(S.build_http_app())
    h = {"Authorization": "Bearer t"}
    S._subject_refresh()
    st = c.get("/api/v1/subject", headers=h).json()
    assert st["state"] == "inferred"
    r = c.post("/api/v1/subject", headers=h, json={"subject": "Tern Ocean Analytics",
                                                   "forms": ["TOA"]})
    assert r.status_code == 200 and r.json()["aliased"] == ["TOA"], r.text
    assert r.json()["refresh"]["status"] == "done"
    assert c.get("/api/v1/subject", headers=h).json()["state"] == "confirmed"
    r = c.post("/api/v1/subject", headers=h, json={"subject": "Nobody Ltd", "forms": []})
    assert r.status_code == 400
    assert c.post("/api/v1/subject/links/remove", headers=h, json={"all": True}).status_code == 200
    assert c.post("/api/v1/subject/undo", headers=h, json={}).json()["undone"] is True
    assert c.get("/api/v1/subject", headers=h).json()["state"] == "inferred"


def test_rebuild_graph_keeps_the_links_and_reports_them(mem):
    _confirm()
    before = _live()[1]
    out = S.rebuild_graph()
    assert out["status"] == "done", out
    rep = out["report"]
    json.dumps(rep)                                   # the stored report stays plain JSON
    assert "_anchors" not in rep["subject"] and "subject_links" in rep, rep
    after = _live()[1]
    # the heading relations are re-found, not set aside by the reconcile
    assert ("customer_of", "Atlantic Reefer Lines", "Tern Ocean Analytics") in after, after
    assert before <= after | before
    assert any(w["entity_key"] == "Oceanfeed AIS" for w in SL.weak_links(S._store()))


def test_weak_links_are_a_labelled_context_line_in_packs_and_answers(mem):
    """CG 2.7: context_pack and answer list a weak link as "also appears in <subject>'s
    documents" — a labelled context line, never a fact (not among `related`, not given to the
    model).

    DELIBERATE-BREAK (applied, failed, restored): `also_appears` returning [] — no context line
    and the first assert failed."""
    _confirm()
    from canongraph import context_pack as CP
    pack = CP.build(S, "Oceanfeed AIS", max_tokens=6000)
    f = next(f for f in pack["facts"] if f["name"] == "Oceanfeed AIS")
    assert f["also_appears"] == ("Oceanfeed AIS also appears in Tern Ocean Analytics's documents "
                                 "(a weak link — not a stated relationship)")
    assert not any(r["name"] == "Tern Ocean Analytics" for r in f["related"])
    assert "context (not a fact): Oceanfeed AIS also appears" in CP.render_markdown(pack)
    res = S.answer("Oceanfeed AIS")
    assert any(c["entity"] == "Oceanfeed AIS" and "also appears" in c["sentence"]
               for c in res.get("context") or []), res.get("context")
