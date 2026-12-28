"""cg36 — fix the source: document families, document typing, and GLiNER2's deterministic prompt.

Every name here is invented. Each guard records the mutation that was applied, seen to fail, and
reverted (DELIBERATE-BREAK)."""
import json
import os
import subprocess
import sys

import pytest

from canongraph.doctypes import classify as DC, profiles as DP
from canongraph.families import detect as FD, names as FN

from tests.autonomy_fixtures import mem, proposals  # noqa: F401  (fixture)


# ── GLiNER2's structure fields: sorted, so a rebuild in another process is identical ─────────

def _prompt_tokens():
    from canongraph import gliner_onnx as G
    s = G.Schema().entities(["person"])
    st = s.structure("person")
    for f in ("title", "email", "role", "employer", "location", "phone"):
        st = st.field(f, dtype="str")
    return G.schema_prompts(s.build())[0][0]


def test_structure_fields_reach_the_prompt_sorted():
    """DELIBERATE-BREAK (applied, failed, restored): `chosen = list(all_fields)` (the set order
    gliner2 uses) — the fields came out in hash order, not sorted."""
    pytest.importorskip("tokenizers")
    toks = _prompt_tokens()
    fields = [toks[i + 1] for i, t in enumerate(toks) if t == "[C]"]
    assert fields == sorted(fields) == ["email", "employer", "location", "phone", "role", "title"]


def test_the_prompt_is_the_same_under_any_hash_seed():
    """The bug (docs/cg2/EXTRACT_PERF.md section 6): the same build read a structure's fields in a
    different order in every process (PYTHONHASHSEED), so two rebuilds differed in 13-17 of
    ~1,220 proposals. Two processes with different seeds now build the same prompt."""
    pytest.importorskip("tokenizers")
    code = ("import json,sys; sys.path.insert(0, %r); import tests.test_cg36_source as t; "
            "print(json.dumps(t._prompt_tokens()))" % os.getcwd())
    outs = set()
    for seed in ("1", "2", "3"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        outs.add(subprocess.run([sys.executable, "-c", code], env=env, capture_output=True,
                                text=True, check=True, cwd=os.getcwd()).stdout.strip())
    assert len(outs) == 1


def test_the_extract_cache_never_reuses_an_answer_from_the_old_order(monkeypatch):
    """The cache key carries the prompt order: an answer computed under the set order misses."""
    from canongraph import extract_cache as XC, spotter as SP
    monkeypatch.setattr(SP, "status", lambda: {"backend": "onnx"})
    assert XC.model_identity().endswith("|fields:sorted")


# ── document typing ──────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name,text,tables,want", [
    ("3.1_Travel Expenses Policy.docx", "This policy applies to all staff.", None, "policy"),
    ("STANDARD NDA - Supplier.docx", "This policy applies to every supplier. This Agreement is "
     "made between", None, "policy"),
    ("Harbor - Service Agreement - Executed.pdf",
     "THIS AGREEMENT is made... WHEREAS the parties... governing law", None, "contract"),
    ("Okonkwo, Maya_Offer Letter.pdf", "We are pleased to offer you", None, "contract"),
    ("Project Gull - Tech DD Report FINAL.pdf", "Scope of work. Key findings.", None, "dd_report"),
    ("HARBOR - BOARD PACK - Q2 2024-25.pdf", "Board meeting agenda", None, "board_pack"),
    ("Harbor_Pipeline_Export - 250412.xlsx", "", [{"columns": [
        {"label": "Opportunity"}, {"label": "Stage"}, {"label": "Probability"},
        {"label": "Close date"}, {"label": "Owner"}]}], "pipeline_export"),
    ("HR extract.xlsx", "", [{"columns": [{"label": "Employee"}, {"label": "Job title"},
                                          {"label": "Department"}, {"label": "Start date"}]}],
     "census"),
    ("2025-26 MANAGEMENT ACCOUNTS.xlsx", "", None, "financial_model"),
    ("Harbor_call_transcript.txt", "", None, "transcript"),
    ("Kestrel - Case Study - Northbeam.pdf", "Book a demo", None, "collateral"),
    ("Harbor SLT org-chart.pdf", "", None, "org_chart"),
    ("Strategy offsite.pptx", "", None, "deck"),
    ("Notes.docx", "Some text about the market.", None, "other"),
    # A2: the added kinds
    ("Harbor - Financial Due Diligence Report.pdf", "", None, "fdd"),
    ("Harbor - FDD - draft 2.pdf", "", None, "fdd"),
    ("Harbor - CDD Findings.pdf", "", None, "cdd"),
    ("Harbor - Legal DD Report.pdf", "", None, "legal_dd"),
    ("Expert call - former VP Operations.docx", "", None, "expert_call"),
    ("Harbor Cap Table - Jan 2025.xlsx", "", None, "cap_table"),
    ("Harbor IP Schedule.pdf", "Patent number, filing date, registration number", None,
     "ip_schedule"),
    ("Harbor Release Notes 4.2.pdf", "", None, "release_notes"),
    ("Harbor - Investor Presentation.pdf", "", None, "investor_deck"),
    ("Harbor Deal Notes.docx", "", None, "deal_note"),
])
def test_documents_are_typed_from_name_text_and_tables(name, text, tables, want):
    assert DC.classify(name, text, tables)["type"] == want


def test_one_phrase_is_a_hint_two_are_a_signal():
    """A compliance brochure says "due diligence"; a salary letter closes with "terms and
    conditions". One phrase alone never types a document.

    DELIBERATE-BREAK (applied, failed, restored): 2 points for a single text hit — the brochure
    became a due-diligence report."""
    got = DC.classify("Kestrel - Vessel Screening.pdf",
                      "Automate your sanctions due diligence across the fleet.", None)
    assert got["type"] == "other"
    got = DC.classify("Kestrel DD.pdf", "Due diligence. Scope of our work. Key findings.", None)
    assert got["type"] == "dd_report"


def test_a_form_is_not_a_transcript():
    """Field labels ("Date:", "Type:") repeated down a form are not speakers; two named speakers
    taking turns are.

    DELIBERATE-BREAK (applied, failed, restored): a one-word label counted as a speaker
    (`{0,2}` in `_SPEAKER`) — the form became a transcript."""
    form = "\n".join(f"Date: 2024-0{i}\nType: review\nLink: x\nDescription: y" for i in range(1, 6))
    assert DC.transcript_turns(form) == 0
    talk = "\n".join(f"Maya Okonkwo: point {i}\nTom Albrecht: reply {i}" for i in range(6))
    assert DC.transcript_turns(talk) >= 8


def test_routes_allow_and_hold():
    assert not DP.allows("policy", "entity", "organization", "gliner2")
    assert DP.allows("policy", "entity", "organization", "table")   # a table's rows are never dropped
    assert DP.allows("policy", "entity", "organization", "agent")        # a person's never
    assert not DP.allows("collateral", "entity", "person", "gliner2")
    assert DP.allows("collateral", "entity", "product", "gliner2")
    # a tables-first workbook with tables: the model's reading of its cells is dropped (A2 fix 1)
    assert not DP.allows("pipeline_export", "entity", "organization", "gliner2", has_tables=True)
    assert DP.allows("pipeline_export", "entity", "organization", "gliner2", has_tables=False)
    assert not DP.allows("pipeline_export", "entity", "metric", "gliner2", has_tables=True)
    assert not DP.allows("pipeline_export", "relationship", "organization", "gliner2",
                         has_tables=True)
    assert not DP.allows("pipeline_export", "entity", "organization", "pattern", has_tables=True)
    assert DP.allows("pipeline_export", "entity", "organization", "table", has_tables=True)
    assert DP.allows("pipeline_export", "entity", "organization", "gliner2", has_tables=False)
    assert not DP.allows("transcript", "relationship", "person", "gliner2")
    assert DP.allows("transcript", "relationship", "person", "pattern")
    assert DP.type_class("company") == "organization" and DP.type_class("people") == "person"


def _ingest(S, tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text)
    return S.ingest_file(str(p))["doc_id"]


def test_a_policy_is_searchable_but_not_read_for_the_graph_and_a_correction_rereads_it(
        mem, tmp_path, monkeypatch):
    """The route at extraction, the correction (an event) that re-reads the document, and the
    admission pass hiding — reversibly — what the corrected route excludes.

    DELIBERATE-BREAK (applied, failed, restored): the policy route read for the graph
    (`"policy": {"graph": True}` in doctypes/profiles.ROUTES) — the policy's names were filed."""
    S = mem
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    monkeypatch.setenv("CG_PRECISION_GATE", "off")      # the routes, not the bar, under test
    monkeypatch.setenv("CG_DOCTYPES_RETRO", "on")       # hiding what is already written is opt-in
    text = ("# Travel policy\n\nThis policy applies to all staff of Harbor Analytics. Maya Okonkwo "
            "is the Chief Financial Officer of Harbor Analytics.\n")
    did = _ingest(S, tmp_path, "Harbor Travel Policy.md", text)
    assert not [p for p in proposals(S) if any(e.get("doc_id") == did
                                               for e in p.get("evidence") or [])]
    assert S.search("Okonkwo travel")["passages"], "the policy must stay searchable"
    out = S.set_document_type(did, "other")
    assert out["doc_type"]["type"] == "other" and out["doc_type"]["basis"] == "user"
    mine = [p for p in proposals(S) if any(e.get("doc_id") == did
                                           for e in p.get("evidence") or [])]
    assert mine, "the correction did not re-read the document"
    ev = [e for e in S._store().read_events() if e["kind"] == "document_typed"]
    assert ev and ev[-1]["payload"]["type"] == "other"
    # back to policy: what only the policy states leaves the graph view (reversible markers);
    # the type corrected again brings it back
    def live():
        return {r["natural_key"] for r in S._store().query(
            "SELECT natural_key FROM entity WHERE demoted = 0")}
    assert "name=maya okonkwo" in live()
    assert S.set_document_type(did, revert=True)["admission"]["demoted"] >= 2
    assert "name=maya okonkwo" not in live()
    assert S.set_document_type(did, "other")["admission"]["promoted"] >= 2
    assert "name=maya okonkwo" in live()


def test_collateral_files_no_people(mem, tmp_path, monkeypatch):
    """DELIBERATE-BREAK (applied, failed, restored): no `filter_found` call in the spotter pass —
    the case study's person was filed."""
    S = mem
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    did = _ingest(S, tmp_path, "Kestrel - Case Study - Harbor.md",
                  "# Case study\n\nHarbor Analytics chose Kestrel Growth Partners. Book a demo. "
                  "Maya Okonkwo said it saved time.\n")
    mine = [p["change"] for p in proposals(S) if any(e.get("doc_id") == did
                                                     for e in p.get("evidence") or [])]
    kinds = {(c.get("entity_type"), c.get("entity_key")) for c in mine if c["kind"] == "entity"}
    assert ("organization", "Harbor Analytics") in kinds
    assert not any(t == "person" for t, _ in kinds)


# ── document families ────────────────────────────────────────────────────────────────────────

def test_a_name_reads_as_core_version_and_period():
    a = FN.parse("2.4.0_Harbor Upsell Map 3.14.26.xlsx")
    b = FN.parse("2.4.1_Harbor Upsell Map 8.31.26_JDK.xlsx")
    assert a["core"] == b["core"] == "harbor upsell map"
    assert b["initials"] == "JDK" and b["day"] > a["day"]
    q3 = FN.parse("HARBOR - BOARD PACK - Q2 2024-25 - FINAL.pdf")
    q4 = FN.parse("HARBOR - BOARD PACK - Q3 2024-25 - 005.pdf")
    assert q3["core"] == q4["core"] and q3["periods"] != q4["periods"]
    assert q3["status"] == 3 and q4["rev"] == 5
    c = FN.parse("Battle Cards - Copy 1.pptx")
    assert c["copy"] and c["core"] == "battle cards"
    assert FN.parse("2024-25 MANAGEMENT ACCOUNTS - 007.xlsx")["periods"] == ("fy2024-25",)


def _doc(did, source, chunks=(), shas=(), sheets=None, seq=0):
    return {"doc_id": did, "source": source, "chunks": set(chunks), "shas": set(shas),
            "sheets": sheets, "date_key": None, "seq": seq}


def test_versions_group_series_do_not_and_letters_to_two_people_are_two_letters():
    """DELIBERATE-BREAK (applied, failed, restored): (1) ignoring PERIOD labels — the Q3 and Q4
    board packs became one family; (2) the renamed rule without its one-word-difference limit —
    two salary letters to two people became versions of each other."""
    docs = [_doc("a", "Harbor Upsell Map 3.14.26.xlsx"),
            _doc("b", "Harbor Upsell Map 8.31.26_JDK.xlsx"),
            _doc("q3", "HARBOR - BOARD PACK - Q2 2024-25.pdf"),
            _doc("q4", "HARBOR - BOARD PACK - Q3 2024-25.pdf"),
            _doc("l1", "Standard Salary Increase Letter 2026 - Maya Okonkwo.pdf",
                 chunks={"x", "y"}),
            _doc("l2", "Standard Salary Increase Letter 2026 - Tom Albrecht.pdf",
                 chunks={"x", "y"}),
            _doc("c1", "Deck.pptx", shas={"s1"}), _doc("c2", "Deck final copy.pptx", shas={"s1"})]
    got = FD.detect(docs, lambda a, b: 0.0)
    fams = sorted(sorted(f["members"]) for f in got["families"])
    assert fams == [["a", "b"], ["c1", "c2"]]
    f = next(f for f in got["families"] if "a" in f["members"])
    assert f["latest"] == "b" and f["kind"] == "versions"
    assert next(f for f in got["families"] if "c1" in f["members"])["kind"] == "copies"


def test_a_person_splits_and_joins():
    docs = [_doc("a", "Harbor Plan v1.docx"), _doc("b", "Harbor Plan v2.docx"),
            _doc("c", "Kestrel memo.docx")]
    assert FD.detect(docs, lambda a, b: 0.0)["of"].get("a")
    assert not FD.detect(docs, lambda a, b: 0.0, cannot={("a", "b")})["of"].get("a")
    got = FD.detect(docs, lambda a, b: 0.0, must={("b", "c")})
    assert got["of"]["a"] == got["of"]["c"]


def test_a_renamed_extract_is_not_a_version():
    """A small summary whose chunks all appear in a big cube is an EXTRACT, not a re-export: the
    renamed rule needs the overlap both ways."""
    big = _doc("big", "Harbor ARR CUBE - MAY 2026.xlsx", chunks={str(i) for i in range(40)})
    small = _doc("small", "ARR CUBE - MAY 2026.xlsx", chunks={"1", "2"})
    assert not FD.detect([big, small], lambda a, b: 0.1)["families"]


V1 = ("# Harbor upsell map\n\nAs at March 2026\n\nHarbor Analytics ARR is $38.4M.\n")
V2 = ("# Harbor upsell map\n\nAs at March 2026\n\nHarbor Analytics ARR is $41.0M.\n")


@pytest.fixture()
def conf(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_FAMILIES"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    import canongraph.server as Srv
    P.create_profile("c", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("c")
    Srv._reset_backend()
    Srv.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": "Harbor Analytics",
                 "payload": {"properties": {"name": "Harbor Analytics"}}}])
    yield Srv
    Srv._reset_backend()


def _arr(S):
    from canongraph.conflicts import service
    return [c for c in service.index(S)["conflicts"] if c["aspect"] == "arr"]


def test_two_versions_disagreeing_is_an_update_not_a_conflict(conf):
    """The worked example: two versions of one analysis (same stated date, so the recency rule
    cannot order them) produced a conflict per figure. As one family the newer version is current
    and the older value is history — and a person's split brings the conflict back; undo restores.

    DELIBERATE-BREAK (applied, failed, restored): no `family_update` call in
    `conflicts.detect.newer_wins` — the pair stayed a conflict."""
    S = conf
    S.ingest_document("Harbor Upsell Map 3.14.26.md", V1,
                      source="Harbor Upsell Map 3.14.26.md")
    S.ingest_document("Harbor Upsell Map 8.31.26.md", V2,
                      source="Harbor Upsell Map 8.31.26.md")
    got = _arr(S)
    assert len(got) == 1 and got[0]["verdict"] == "change_over_time", got
    assert got[0]["family"] and got[0]["basis"] == "newer_source"
    cur = got[0]["sides"][got[0]["current"]]
    assert cur["value"] == "$41.0M"
    out = S.set_document_family("split", ["Harbor Upsell Map 3.14.26.md",
                                          "Harbor Upsell Map 8.31.26.md"])
    assert _arr(S)[0]["verdict"] == "conflict"
    S.set_document_family("undo", undo_of=out["event_id"])
    assert _arr(S)[0]["verdict"] == "change_over_time"


def test_with_families_off_the_versions_stay_a_conflict(conf, monkeypatch):
    monkeypatch.setenv("CG_FAMILIES", "off")
    S = conf
    S.ingest_document("Harbor Upsell Map 3.14.26.md", V1,
                      source="Harbor Upsell Map 3.14.26.md")
    S.ingest_document("Harbor Upsell Map 8.31.26.md", V2,
                      source="Harbor Upsell Map 8.31.26.md")
    assert _arr(S)[0]["verdict"] == "conflict"


def test_family_members_are_one_source(conf):
    """DELIBERATE-BREAK (applied, failed, restored): no family check in
    `independence.Sources.independent_count` — the two versions counted as two sources."""
    S = conf
    S.ingest_document("Harbor Plan v1.md", "# Plan\n\nHarbor Analytics has 214 staff in Leeds.",
                      source="Harbor Plan v1.md")
    S.ingest_document("Harbor Plan v2.md", "# Plan\n\nHarbor Analytics has 230 people based "
                      "across three offices, with Leeds the largest.", source="Harbor Plan v2.md")
    from canongraph.autonomy.independence import cached_sources
    src = cached_sources(S._store())
    got = src.independent_count([{"doc_id": "Harbor Plan v1.md", "char_start": 0, "char_end": 5},
                                 {"doc_id": "Harbor Plan v2.md", "char_start": 0, "char_end": 5}])
    assert got["independent"] == 1


def test_only_in_an_older_version_is_history(conf, monkeypatch):
    from canongraph.families import fold as FF, service as FS
    fam = {"families": [{"family_id": "fam:x", "members": ["old", "new"], "latest": "new",
                         "kind": "versions", "links": []}],
           "of": {"old": "fam:x", "new": "fam:x"}, "rank": {"old": 0, "new": 1}}
    monkeypatch.setattr(FF, "families", lambda store: fam)
    texts = {"old": "Deal with Kestrel Growth Partners, owner Tom Albrecht. " * 3,
             "new": "Deals: Northbeam Ventures, owner Rachel Kim. " * 3}
    got = FS.older_only(None, ["old"], ("Kestrel Growth Partners", "Tom Albrecht"), texts)
    assert got and got["latest"] == "new"
    # the latest still names both: an extractor miss, not evidence it is gone
    texts["new"] += "Kestrel Growth Partners, Tom Albrecht."
    assert FS.older_only(None, ["old"], ("Kestrel Growth Partners", "Tom Albrecht"), texts) is None
    # a latest much shorter than the older one is an extract, not a restatement
    texts["new"] = "short"
    assert FS.older_only(None, ["old"], ("Kestrel Growth Partners",), texts) is None
    assert FS.older_only(None, ["new"], (), texts) is None


def test_family_and_type_events_replay_and_are_purged_with_the_document(conf):
    S = conf
    S.ingest_document("a v1.md", "# A\n\nText one about Harbor Analytics.", source="a v1.md")
    S.ingest_document("a v2.md", "# A\n\nText two about Harbor Analytics.", source="a v2.md")
    S.set_document_type("a v1.md", "deck")
    S.set_document_family("split", ["a v1.md", "a v2.md"])
    kinds = [e["kind"] for e in S._store().read_events()]
    assert "document_typed" in kinds and "family_override" in kinds
    S.redact("a v1.md")
    kinds = [e["kind"] for e in S._store().read_events()]
    assert "document_typed" not in kinds and "family_override" not in kinds


def test_library_rows_carry_type_and_family(conf):
    S = conf
    S.ingest_document("Harbor Plan v1.md", "# Plan\n\nOne.", source="Harbor Plan v1.md")
    S.ingest_document("Harbor Plan v2.md", "# Plan\n\nTwo.", source="Harbor Plan v2.md")
    rows = {d["doc_id"]: d for d in S.documents_page()["documents"]}
    v2 = rows["Harbor Plan v2.md"]
    assert v2["family"]["latest"] and v2["family"]["size"] == 2
    assert rows["Harbor Plan v1.md"]["family"]["position"] == 1
    assert v2["doc_type"]["type"] and v2["doc_type"]["route"]
    fams = S.document_families()
    assert fams["summary"]["families"] == 1
    assert {t["type"] for t in S.document_types()["types"]} == set(DC.TYPE_KEYS)


# ── precision-first ──────────────────────────────────────────────────────────────────────────

def test_paths_clear_the_bar_only_on_measured_precision(monkeypatch):
    """DELIBERATE-BREAK (applied, failed, restored): `p >= bar()` replaced by `True` in
    `precision.verdict` — every path cleared, the model's organizations included."""
    from canongraph import precision as PR
    monkeypatch.setenv("CG_PRECISION_GATE", "on")
    monkeypatch.delenv("CG_PRECISION_BAR", raising=False)
    assert PR.verdict("table", "entity", "organization", "wb")["cleared"]
    assert PR.verdict("table", "relationship", "for_account", "wb")["cleared"]
    v = PR.verdict("gliner2", "entity", "organization", "prose")
    assert not v["cleared"] and "below the 95% bar" in v["reason"]
    assert not PR.verdict("pattern", "relationship", "measures", "prose")["cleared"]
    # a stratum with too few judgements falls back to its coarser one
    assert PR.verdict("gliner2", "entity", "project", "prose")["measured_as"] == \
        "gliner2/entity/*/*"
    assert PR.verdict("agent", "entity", "organization", "prose")["cleared"]
    monkeypatch.setenv("CG_PRECISION_BAR", "0.4")
    assert PR.verdict("gliner2", "entity", "organization", "prose")["cleared"]
    monkeypatch.setenv("CG_PRECISION_GATE", "off")
    assert PR.verdict("pattern", "relationship", "measures", "prose")["cleared"]


def test_a_below_bar_finding_is_never_written_automatically(mem, tmp_path, monkeypatch):
    """The sweep: a model-read person (measured 0.88 < 0.95) waits for review — neither auto
    nor tentative; with the gate off the same finding is written tentative as before.

    DELIBERATE-BREAK (applied, failed, restored): the `below_bar` check removed from
    `policy.gates_pass` — the finding was written tentative."""
    S = mem
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    monkeypatch.setenv("CG_PRECISION_GATE", "on")
    did = _ingest(S, tmp_path, "Harbor notes.md",
                  "# Notes\n\nMaya Okonkwo is the Chief Financial Officer of Harbor Analytics.\n")
    mine = [p for p in proposals(S) if any(e.get("doc_id") == did for e in p.get("evidence") or [])
            and p["change"].get("entity_key") == "Maya Okonkwo"]
    assert mine and all(p["status"] == "pending" for p in mine), mine
    from canongraph.autonomy.features import Context
    f = Context(S).features(mine[0]["proposal_id"])
    assert f["below_bar"]["path"] == "gliner2/entity/person/prose"


def test_with_the_gate_off_the_finding_is_written_tentative(mem, tmp_path, monkeypatch):
    S = mem
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    monkeypatch.setenv("CG_PRECISION_GATE", "off")
    did = _ingest(S, tmp_path, "Harbor notes.md",
                  "# Notes\n\nMaya Okonkwo is the Chief Financial Officer of Harbor Analytics.\n")
    mine = [p for p in proposals(S) if any(e.get("doc_id") == did for e in p.get("evidence") or [])
            and p["change"].get("entity_key") == "Maya Okonkwo"]
    assert mine and any(p["status"] == "accepted" for p in mine), mine


def test_hiding_what_was_already_written_below_the_bar_is_opt_in(mem, tmp_path, monkeypatch):
    """Part 6 of the admission pass: off by default (it hid most of a real memory's graph);
    with `CG_PRECISION_RETRO=on` a below-bar tentative node leaves the graph view (reversible).

    DELIBERATE-BREAK (applied, failed, restored): `retro_enabled` returning `enabled()` — the
    default pass demoted the node."""
    S = mem
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    monkeypatch.setenv("CG_PRECISION_GATE", "off")
    _ingest(S, tmp_path, "Harbor notes.md",
            "# Notes\n\nMaya Okonkwo is the Chief Financial Officer of Harbor Analytics.\n")

    def live():
        return {r["natural_key"] for r in S._store().query(
            "SELECT natural_key FROM entity WHERE demoted = 0")}
    assert "name=maya okonkwo" in live()
    monkeypatch.setenv("CG_PRECISION_GATE", "on")
    S._admission_pass()
    assert "name=maya okonkwo" in live()
    monkeypatch.setenv("CG_PRECISION_RETRO", "on")
    assert S._admission_pass()["demoted"] >= 1
    assert "name=maya okonkwo" not in live()


def test_two_documents_tables_are_not_a_conflict(conf):
    """DELIBERATE-BREAK (applied, failed, restored): the dataset skip removed from
    `conflicts.detect.compare_all` — two workbooks' "Table 1" row counts became a conflict."""
    from canongraph.conflicts import service
    S = conf
    S.ingest([{"kind": "entity", "entity_type": "dataset", "entity_key": "Table 1",
               "payload": {"properties": {"name": "Table 1", "row_count": 40}}}])
    S.ingest([{"kind": "entity", "entity_type": "dataset", "entity_key": "Table 1",
               "payload": {"properties": {"name": "Table 1", "row_count": 27}}}])
    S.ingest_document("a.md", "# A\n\nTable 1 has 40 rows.", source="a.md")
    S.ingest_document("b.md", "# B\n\nTable 1 has 27 rows.", source="b.md")
    assert not [c for c in service.index(S)["conflicts"] if c["entity"] == "Table 1"
                and c["verdict"] == "conflict"]


def test_added_types_route_as_specified():
    """A2: an IP schedule's class text is search-only (no prose finding of any class, from
    either prose extractor) and the model is not run over it; an expert call holds model
    relations like a transcript; release notes read like collateral; cap tables are tables-first."""
    for cls in ("person", "organization", "product", "technology", "event", "metric"):
        assert not DP.allows("ip_schedule", "entity", cls, "gliner2", has_tables=False)
        assert not DP.allows("ip_schedule", "entity", cls, "pattern", has_tables=True)
        assert DP.allows("ip_schedule", "entity", cls, "table", has_tables=True)
    assert not DP.reads_prose("ip_schedule") and DP.reads_prose("contract")
    assert DP.held_reason("expert_call") and not DP.allows("expert_call", "entity", "product",
                                                           "gliner2")
    assert DP.allows("release_notes", "entity", "product", "gliner2")
    assert not DP.allows("release_notes", "entity", "person", "gliner2")
    assert DP.route("cap_table").get("tables_first")
    for t in ("fdd", "cdd", "legal_dd", "investor_deck", "deal_note"):
        assert DP.allows(t, "entity", "person", "gliner2")


def test_precision_gate_is_off_by_default(monkeypatch):
    from canongraph import precision
    monkeypatch.delenv("CG_PRECISION_GATE", raising=False)
    assert not precision.enabled()
    monkeypatch.setenv("CG_PRECISION_GATE", "on")
    assert precision.enabled()


def test_a_search_only_document_gets_no_linked_mentions_until_its_type_changes(
        mem, tmp_path, monkeypatch):
    """A2: a policy names entities other documents established; it is searchable but attributed
    no graph nodes (no linked / coref mention rows). Correcting the type restores them, and
    reverting removes them again.

    DELIBERATE-BREAK (applied, failed, restored): no `_search_only_doc_ids` skip in
    `linked_mention_rows` — the policy was attributed the organization it names."""
    S = mem
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    monkeypatch.setenv("CG_PRECISION_GATE", "off")
    other = _ingest(S, tmp_path, "Harbor Strategy.md",
                    "# Strategy\n\nHarbor Analytics is a software company led by Maya Okonkwo.\n")
    pol = _ingest(S, tmp_path, "Harbor Travel Policy.md",
                  "# Travel policy\n\nThis policy applies to all staff of Harbor Analytics.\n")
    st = S._store()

    def mentions(doc):
        return st.query("SELECT COUNT(*) AS n FROM mention WHERE doc_id = %s", (doc,))[0]["n"]
    assert mentions(other) >= 1
    assert mentions(pol) == 0
    assert S.search("travel policy staff")["passages"], "still searchable"
    S.set_document_type(pol, "other")
    assert mentions(pol) >= 1
    S.set_document_type(pol, revert=True)
    assert mentions(pol) == 0


# ── A2 fix round 1 ───────────────────────────────────────────────────────────────────────────

_MONTHS = [{"columns": [{"label": h} for h in
                        ("Metric", "Jan 2025", "Feb 2025", "Mar 2025", "Apr 2025", "May 2025")]}]


@pytest.mark.parametrize("name,text,tables,not_want", [
    ("KPI reporting template.xlsx", "", _MONTHS, "policy"),
    ("Monthly reporting template.xlsx", "", _MONTHS, "policy"),
    ("Customer contract terms analysis.xlsx", "", _MONTHS, "policy"),
    ("Customer contract terms analysis.xlsx", "", None, "policy"),
    ("Sales commission plan template.xlsx", "", _MONTHS, "policy"),
    ("Pricing guidelines.xlsx", "", _MONTHS, "policy"),
    ("Pricing guidelines.xlsx", "", None, "policy"),
    ("Revenue recognition procedures.pdf", "Revenue by month.", None, "policy"),
    ("Disclosure letter.pdf", "Re: the sale. The intellectual property is described by "
     "registration number 123.", None, "ip_schedule"),
    ("IP schedule.pdf", "", None, "ip_schedule"),        # a name alone is not evidence
])
def test_a_name_alone_never_sends_a_document_to_a_route_that_reads_less(name, text, tables,
                                                                       not_want):
    """DELIBERATE-BREAK (applied, failed, restored): no GUARDED check in classify — every case
    above typed policy / ip_schedule from its name."""
    assert DC.classify(name, text, tables)["type"] != not_want


def test_an_ip_schedule_whose_text_names_its_schedule_is_typed_from_name_and_text():
    """G25 regression: a register PDF titled "IP Schedule" whose own text opens "SCHEDULE OF TRADE
    MARK APPLICATIONS AND REGISTRATIONS" matched no content phrase, so the guard dropped the type
    and the model read its prose (48 nodes, 29 wrong). DELIBERATE-BREAK (applied, failed,
    restored): remove the two schedule phrases from the ip_schedule text signals."""
    txt = "SCHEDULE OF TRADE MARK APPLICATIONS AND\nREGISTRATIONS\nExample Ltd\nSome Firm LLP"
    assert DC.classify("Example - IP Schedule - JUN 2026.pdf", txt)["type"] == "ip_schedule"
    assert DC.classify("Example - IP Schedule.pdf", "")["type"] != "ip_schedule"   # name alone: no


def test_search_only_is_judged_from_the_same_inputs_as_the_type(mem, tmp_path, monkeypatch):
    """A workbook named like a policy keeps its tables, and fold.search_only_docs agrees with
    fold.types (one classifier, one set of inputs)."""
    from canongraph.doctypes import fold as DF
    S = mem
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    p = tmp_path / "Pricing guidelines.csv"
    p.write_text("Customer,Stage,Probability,Close date,Owner\n"
                 "Acme Ltd,Won,100,2025-01-01,Maya Okonkwo\n")
    did = S.ingest_file(str(p))["doc_id"]
    st = S._store()
    row = [d for d in st.current_documents() if d["doc_id"] == did]
    assert did not in DF.search_only_docs(st, row)
    assert DF.types(st)[did]["type"] != "policy"


def test_explicit_version_outranks_a_date_in_a_family():
    """DELIBERATE-BREAK (applied, failed, restored): the date compared first again (plain
    `order_key` sort) — the dated v2 became the latest over the undated v3."""
    docs = [_doc("a", "Harbor Model v2 8.31.26.xlsx", chunks={"x", "y"}),
            _doc("b", "Harbor Model v3.xlsx", chunks={"x", "y"})]
    got = FD.detect(docs, lambda a, b: 1.0)
    assert got["families"], "the two versions did not group"
    assert got["families"][0]["latest"] == "b"
    assert got["families"][0]["members"] == ["a", "b"]


def test_doctype_demotion_of_existing_facts_is_opt_in(mem, tmp_path, monkeypatch):
    from canongraph import admission as A
    monkeypatch.delenv("CG_DOCTYPES_RETRO", raising=False)
    assert not A.doctypes_retro_enabled()
    monkeypatch.setenv("CG_DOCTYPES_RETRO", "on")
    assert A.doctypes_retro_enabled()


@pytest.mark.parametrize("name,text,tables", [
    ("Intellectual Property Assignment Agreement.pdf",
     "THIS AGREEMENT is made between the parties. The Assignor assigns all intellectual "
     "property and registration number rights. Governing law: England.", None),
    ("Intellectual property policy.docx",
     "This policy applies to all staff. Intellectual property created at work belongs to the "
     "company. Filing date rules apply.", None),
    ("Patent portfolio review.pptx", "Intellectual property strategy. Our patent portfolio and roadmap.", None),
    ("Intellectual property rights.docx",
     "Intellectual property rights protect what a company creates.", None),
])
def test_an_ip_named_document_without_register_content_is_not_an_ip_schedule(name, text, tables):
    """DELIBERATE-BREAK (applied, failed, restored): bare 'intellectual property' as ip_schedule
    text evidence / ties going to ip_schedule — all four typed ip_schedule and lost their prose."""
    assert DC.classify(name, text, tables)["type"] != "ip_schedule"


def test_register_headings_type_an_ip_schedule():
    for txt in ("Schedule of Trade-Marks Applications and Registrations",
                "Patent applications and registrations", "Registrations and applications"):
        assert DC.classify("Example IP register.pdf", txt)["type"] == "ip_schedule", txt


def test_a_later_dated_unversioned_member_outranks_an_older_version():
    """In a mixed family the dates lead: an 'UPDATED' export dated after 'v2' is the latest."""
    docs = [_doc("a", "Harbor Pipeline v2 1.15.26.xlsx", chunks={"x", "y"}),
            _doc("b", "Harbor Pipeline UPDATED 7.3.26.xlsx", chunks={"x", "y"})]
    got = FD.detect(docs, lambda a, b: 1.0)
    assert got["families"], "the two exports did not group"
    assert got["families"][0]["latest"] == "b"


def test_latest_family_member_is_independent_of_input_order():
    import itertools
    docs = [_doc("a", "Harbor Plan v1.docx"), _doc("b", "Harbor Plan v3.docx"),
            _doc("c", "Harbor Plan v2.docx"), _doc("d", "Harbor Plan 3.14.26.docx"),
            _doc("e", "Harbor Plan final.docx")]
    seen = set()
    for perm in itertools.permutations(docs):
        for f in FD.detect(list(perm), lambda a, b: 0.0)["families"]:
            seen.add((tuple(f["members"]), f["latest"]))
    assert len(seen) == 1, seen
