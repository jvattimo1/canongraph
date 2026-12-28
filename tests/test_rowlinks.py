"""cg46 row links — a TSA schedule's service rows link to the SYSTEMS their name / description cells
name, from a closed vocabulary the memory itself produced; a named system that is not a node yet is
filed as a `system` finding (the system door); the backfill adds the row figures and links to an
existing memory (dry-run + apply), idempotently and undoably. Fictional names and figures only.

DELIBERATE-BREAK checks (each applied, seen to fail, reverted — see rowobs-report.md):
  * drop the CUE check in rowlinks.find_names -> test_a_name_needs_a_system_cue_and_no_exclusion
  * drop the organization-head rule in rowlinks.vocabulary (`org_heads`)
        -> test_vocabulary_is_the_memorys_own_system_names
  * drop the `names_checked` rule in autonomy/features.py
        -> test_cell_cited_row_links_land_when_the_text_does_not_hold_the_table
"""
from types import SimpleNamespace

import pytest

from canongraph import server as S
from canongraph import spotter as SP
from canongraph.tabular import expand as X
from canongraph.tabular import mapspec as MS
from canongraph.tabular import profile as P
from canongraph.tabular import rowlinks as RL
from canongraph.topology import Topology, load_topology
from tests.autonomy_fixtures import FakeModel
from tests.test_table_expand import _tables

VOCAB = {"ledger cloud": {"name": "Ledger Cloud", "live": True},
         "ledger cloud analytics": {"name": "Ledger Cloud Analytics", "live": False},
         "harbour crm": {"name": "Harbour CRM", "live": False},
         "tidewater payroll": {"name": "Tidewater Payroll", "live": False}}


# ── the vocabulary ───────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name,ok", [("Ledger Cloud", True), ("PDM Vault Server", True),
                                     ("Ledger Cloud & Analytics", True), ("ERP system", False),
                                     ("Azure hosting", False), ("adjusted EBITDA", False),
                                     ("LC", False)])
def test_proper_names_only(name, ok):
    assert RL.proper_name(name) is ok


@pytest.mark.parametrize("name,live,other,why", [
    ("Ledger Cloud", False, False, None),
    ("ERP system", False, False, "not a proper name"),
    ("HRIS", False, False, "a bare acronym"),
    ("HRIS", True, False, None),                         # a live system keeps its acronym
    ("Norway", False, False, "a place"),
    ("Marlin Group", False, True, "the name of another kind of thing"),
])
def test_keep_name(name, live, other, why):
    assert RL.keep_name(name, live, lambda n: other) == why


def test_vocabulary_is_the_memorys_own_system_names(tmp_path):
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    st = SqliteLogStore(str(tmp_path / "g.sqlite"),
                        resolution={t: ["name"] for t in ("system", "technology", "organization")},
                        entity_types=["system", "technology", "organization"])
    st.init_schema()
    for et, nm in [("system", "Ledger Cloud"), ("technology", "Tidewater Payroll"),
                   ("technology", "Marlin"), ("organization", "Marlin Group plc"),
                   ("technology", "ERP system"), ("technology", "Norway"),
                   ("organization", "Harbour Bank"), ("technology", "Harbour Bank")]:
        st.append_event("entity", {"properties": {"name": nm}}, entity_type=et, entity_key=nm)
    st.apply_incremental()
    # a mention the spine set aside is still a name the memory read
    st._conn.execute("UPDATE entity SET demoted=1 WHERE json_extract(properties,'$.name')="
                     "'Tidewater Payroll'")
    topo = SimpleNamespace(entities=[SimpleNamespace(key=k) for k in ("system", "organization")])
    voc = RL.vocabulary(st, topo)
    assert voc == {"ledger cloud": {"name": "Ledger Cloud", "live": True},
                   "tidewater payroll": {"name": "Tidewater Payroll", "live": False}}
    st.close()


def test_relation_for_prefers_the_one_the_named_queries_use():
    def topo(queries):
        return SimpleNamespace(
            relationships=[SimpleNamespace(key="covers_system", from_="tsa_service", to="system"),
                           SimpleNamespace(key="provides_system", from_="tsa_service", to="system"),
                           SimpleNamespace(key="tsa_provided_by", from_="tsa_service",
                                           to="organization")],
            queries=queries)
    assert RL.relation_for(topo([]), "tsa_service") == "covers_system"
    q = [{"id": "systems_with_tsa", "match": [{"node": "t"}, {"rel": "provides_system"}, {"node": "s"}]}]
    assert RL.relation_for(topo(q), "tsa_service") == "provides_system"
    assert RL.relation_for(topo(q), "organization") is None


# ── matching ─────────────────────────────────────────────────────────────────────────────────

def test_a_name_needs_a_system_cue_and_no_exclusion():
    got = RL.find_names("Parent to provide continued access to Ledger Cloud and Harbour CRM.", VOCAB)
    assert [g["name"] for g in got] == ["Ledger Cloud", "Harbour CRM"]
    # no system cue in the sentence: a name in passing is not a covered system
    assert RL.find_names("Support for the Ledger Cloud migration workshop team.", VOCAB) == []
    assert RL.find_names("Ledger Cloud reports are reviewed monthly by Finance.", VOCAB) == []
    # the name as a modifier ("the Ledger Cloud team") is not the system
    assert RL.find_names("Badge access for the Ledger Cloud team.", VOCAB) == []
    # an exclusion before it
    assert RL.find_names("Application support, excluding Harbour CRM.", VOCAB) == []
    # written lowercase: not the proper name
    assert RL.find_names("access to the harbour crm queue", VOCAB) == []
    # the longest name wins inside a bullet that names it as software
    got = RL.find_names("Scope: - Ledger Cloud Analytics licences - payroll cut-over", VOCAB)
    assert [g["name"] for g in got] == ["Ledger Cloud Analytics"]


HEAD = ["Service ID", "Service Name", "Function", "Service Description", "Comments",
        "Duration (months)", "Monthly Fee (k$)"]


def _schedule():
    (t,) = _tables({"TSA Schedule": [HEAD] + RAW})
    return t


RAW = [     ["TSA-001", "Core Applications Access", "IT",
             "Continued access to Ledger Cloud and Harbour CRM during the transition.", "", 12, 30.0],
            ["TSA-002", "Payroll Processing", "HR",
             "Parent runs payroll on the Tidewater Payroll platform until cut-over.", "", 9, 12.5],
            ["TSA-003", "Facilities Support", "Facilities",
             "Office moves and badge access for the Ledger Cloud team.", "", 6, 3.0],
            ["TSA-004", "Service Desk", "IT", "First-line support for end users.",
             "Harbour CRM licences are out of scope", 12, 8.0],
            ["TSA-005", "Payroll Processing", "HR",
             "Second payroll region on the Tidewater Payroll platform.", "", 9, 6.5]]


def _co():
    return load_topology("topologies/carve_out.yaml")


def test_plan_document_links_services_to_named_systems_and_files_new_systems():
    t = _schedule()
    co = _co()
    plan = X.plan_document("sched.xlsx", "", [{"chunk_id": "c1", "doc_id": "sched.xlsx",
                                               "char_start": 0, "char_end": 10, "text": "x" * 10}],
                           [t], co, vocab=VOCAB)
    rels = {(r["change"]["from_key"], r["change"]["to_key"], r["change"]["rel_key"])
            for r in plan["relations"]}
    assert rels == {("Core Applications Access", "Ledger Cloud", "covers_system"),
                    ("Core Applications Access", "Harbour CRM", "covers_system"),
                    ("Payroll Processing", "Tidewater Payroll", "covers_system")}
    # "badge access for the Ledger Cloud team" names a team, not the system: no link
    systems = {e["change"]["entity_key"] for e in plan["entities"]
               if e["change"]["entity_type"] == "system"}
    assert systems == {"Harbour CRM", "Tidewater Payroll"}         # Ledger Cloud is live already
    for r in plan["relations"]:
        assert r["_table"]["names_checked"] and r["_table"]["cell"].startswith("TSA Schedule!")
        assert r["_extractor"] == "table"
    # the comment column is never read; the payroll figures are two parts of one service
    pay = [o for o in plan["observations"] if o["subject"][1] == "Payroll Processing"
           and o["measure"] == "tsa_monthly_fee"]
    assert sorted(o["value"] for o in pay) == [6.5, 12.5] and all(o.get("part") for o in pay)


def test_no_vocabulary_means_no_links():
    plan = X.plan_document("sched.xlsx", "", [], [_schedule()], _co(), vocab=None)
    assert plan["relations"] == []
    assert not [e for e in plan["entities"] if e["change"]["entity_type"] == "system"]


# ── end to end: the backfill on an existing memory ───────────────────────────────────────────

TOPO_YAML = """\
extends: carve_out
vertical: carve_out
relationships:
  - key: provides_system
    from: tsa_service
    to: system
    rel_type: PROVIDES_SYSTEM
    description: A TSA service gives continued access to, or operation of, a system.
queries:
  - id: systems_with_tsa
    description: Every system with the TSA service that covers it
    match:
      - node: t
        type: tsa_service
      - rel: provides_system
      - node: s
        type: system
    return:
      service: t.name
      system: s.name
    order_by: [system, service]
"""


def _xlsx(path, rows):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "TSA Schedule"
    for r in rows:
        ws.append(r)
    wb.save(path)


@pytest.fixture()
def carve(tmp_path, monkeypatch):
    stage = tmp_path / "docs"
    stage.mkdir()
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_CONDUCTOR", "CG_TABLE_BACKFILL"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "on")
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    monkeypatch.setenv("CG_INGEST_ROOTS", str(stage))
    monkeypatch.setenv("CG_TABLE_EXPAND", "off")     # imported before the expansion
    SP._reset_for_tests()
    monkeypatch.setattr(SP, "model", lambda: FakeModel())
    from canongraph import profile as PR
    topo = tmp_path / "carve.yaml"
    topo.write_text(TOPO_YAML)
    PR.create_profile("carve", topology_src=str(topo))
    PR.set_active_profile("carve")
    S._reset_backend()
    s = S._store()
    # the memory already knows these systems: one node, one name an extractor read and is pending
    s.append_event("entity", {"properties": {"name": "Ledger Cloud"}}, entity_type="system",
                   entity_key="Ledger Cloud")
    s.apply_incremental()
    p = str(stage / "tsa.xlsx")
    _xlsx(p, [HEAD] + RAW)
    S.ingest_file(p)
    S.wait_for_extraction(300)
    S.propose(origin="model", change={"kind": "entity", "entity_type": "system",
                                      "entity_key": "Tidewater Payroll",
                                      "properties": {"name": "Tidewater Payroll"}},
              rationale="named in a systems inventory")
    monkeypatch.setenv("CG_TABLE_EXPAND", "on")
    yield S
    S._reset_backend()
    SP._reset_for_tests()


def test_backfill_adds_figures_and_row_links_and_undo_takes_them_back(carve):
    from canongraph.tabular import backfill as BF
    S_ = carve
    s = S_._store()
    before = [(e["event_id"], e["kind"]) for e in s.read_events()]
    pre = BF.preview(S_, force=True, detail=True)
    o = pre["observations"]
    assert o["by_measure"].get("tsa_monthly_fee", 0) + o["after_findings"].get("tsa_monthly_fee", 0) == 5
    assert pre["findings"]["relations_new"].get("provides_system", 0) >= 2
    assert [(e["event_id"], e["kind"]) for e in s.read_events()] == before   # dry run wrote nothing
    rep = BF.run(S_, use_model=False, force=True)
    assert rep["state"] == "done" and not rep["errors"], rep
    s = S_._store()
    fees = s.query("SELECT o.value, o.part FROM observation o JOIN entity e ON "
                   "e.entity_id=o.subject_id WHERE e.entity_type='tsa_service' AND "
                   "o.measure='tsa_monthly_fee' AND o.superseded_by IS NULL")
    assert sorted(r["value"] for r in fees) == [3.0, 6.5, 8.0, 12.5, 30.0]
    assert sum(1 for r in fees if r["part"]) == 2
    got = S_.query(query_id="systems_with_tsa", limit=50)
    pairs = {(r["service"], r["system"]) for r in got["rows"]}
    assert ("Core Applications Access", "Ledger Cloud") in pairs
    assert ("Payroll Processing", "Tidewater Payroll") in pairs
    assert not any(r["service"] in ("Facilities Support", "Service Desk") and
                   r["system"] == "Harbour CRM" for r in got["rows"])
    # a second run adds no figure and changes no edge (re-filed findings are the same proposals)
    rels0 = s.query("SELECT rel_key, from_entity_id, to_entity_id, demoted FROM relationship "
                    "ORDER BY 1, 2, 3")
    n = len(list(s.read_events()))
    BF.run(S_, use_model=False, force=True)
    s = S_._store()
    new = list(s.read_events())[n:]
    assert not [e for e in new if e["kind"] in ("observation", "table_figures", "table_records",
                                                  "entity", "relationship")]
    assert s.query("SELECT rel_key, from_entity_id, to_entity_id, demoted FROM relationship "
                   "ORDER BY 1, 2, 3") == rels0
    # replay == incremental
    from canongraph.observations import store as OT
    inc = OT.dump(s._conn)
    rel = s.query("SELECT rel_key, from_entity_id, to_entity_id, demoted FROM relationship "
                  "ORDER BY 1, 2, 3")
    s.replay()
    assert OT.dump(s._conn) == inc
    assert s.query("SELECT rel_key, from_entity_id, to_entity_id, demoted FROM relationship "
                   "ORDER BY 1, 2, 3") == rel
    # undo takes the run back
    BF.undo(S_, rep["run_id"])
    s = S_._store()
    assert not s.query("SELECT 1 FROM relationship WHERE rel_key='provides_system'")
    assert not s.query("SELECT 1 FROM observation WHERE measure='tsa_monthly_fee'")


def test_cell_cited_row_links_land_when_the_text_does_not_hold_the_table(carve, monkeypatch):
    """A long schedule is not in the document text: every finding is cited by its cell address,
    and a row link — checked at planning time to name both ends in the row's cells — still lands."""
    from canongraph.tabular import backfill as BF
    monkeypatch.setattr(X.Tab, "span", lambda self, i, j: None)
    monkeypatch.setattr(X.Tab, "row_span", lambda self, i: None)
    rep = BF.run(carve, use_model=False, force=True)
    assert rep["state"] == "done" and not rep["errors"], rep
    pairs = {(r["service"], r["system"])
             for r in carve.query(query_id="systems_with_tsa", limit=50)["rows"]}
    assert ("Payroll Processing", "Tidewater Payroll") in pairs
    assert ("Core Applications Access", "Ledger Cloud") in pairs


def test_a_fresh_import_files_the_figures_and_row_links_too(carve, tmp_path):
    """With the expansion on at import (every new memory), the same schedule's figures and links
    are filed by the import itself — no backfill needed."""
    p = str(tmp_path / "docs" / "tsa_v2.xlsx")
    _xlsx(p, [HEAD] + [r[:1] + [r[1] + " Plus"] + r[2:] for r in RAW])
    carve.ingest_file(p)
    carve.wait_for_extraction(300)
    carve._subject_pass_safe()
    s = carve._store()
    fees = s.query("SELECT o.value FROM observation o JOIN entity e ON e.entity_id=o.subject_id "
                   "WHERE e.entity_type='tsa_service' AND json_extract(e.properties,'$.name') "
                   "LIKE '% Plus' AND o.measure='tsa_monthly_fee' AND o.superseded_by IS NULL")
    assert sorted(r["value"] for r in fees) == [3.0, 6.5, 8.0, 12.5, 30.0]
    pairs = {(r["service"], r["system"])
             for r in carve.query(query_id="systems_with_tsa", limit=50)["rows"]}
    assert ("Core Applications Access Plus", "Ledger Cloud") in pairs
