"""cg201 — the Overview is about the project's SUBJECT: a document about another company never feeds
it. A Larch Parking memorandum and a Larch technology vendor due diligence report, plus a long Alder
Mobility technology report and an Alder workbook. Invented names only (Larch, Alder, Sorrel, Birch)."""
import copy
import io
import json
import os

import pytest
from starlette.testclient import TestClient

from canongraph.overview import build as BD, factsheet as F, keydocs as K, page as PG, personal as PS
from canongraph.overview import subject as SJ, view as V
from tests.test_cg167_overview import S, Fake, _ans, _on  # noqa: F401
from tests.test_cg170_overview_tables import _row

IM = "Larch Parking information memorandum.md"
LT = "Larch technology vendor due diligence report.md"
AT = "Alder technology report.md"

IM_TEXT = """# Larch Parking information memorandum

Larch Parking B.V. operates car parks in the Netherlands and Belgium.
Revenue was EUR 52.0m in FY2025.
The business employs 3.5K people as of 31 December 2025.
Katharina Larsen is Chief Executive Officer of Larch Parking.
Binding offers are due on 30 April 2026.

## Sites

Larch Parking has its head office in Utrecht, Netherlands.
"""

LT_TEXT = """# Larch technology vendor due diligence report

Larch-Parking runs Birch Ledger (ERP) on-premises in Utrecht.
The IT team of Larch Parking has 14 people.
Mirabel Dekker is Chief Information Officer of Larch Parking.
""" + "Larch Parking technology findings and recommendations. " * 12

AT_TEXT = """# Alder technology report

Alder Mobility is a rival car park operator.
Alder Mobility revenue was EUR 310.0m in FY2025.
Alder Mobility employs 3.5K people as of 30 June 2025.
Alder Mobility runs Sorrel Platform (ERP) in its own data centre.
Sven Alderson is Chief Executive Officer of Alder Mobility.
Alder Mobility closes its books on 15 January 2027.
""" + "Alder Mobility technology landscape in detail. " * 400

SCRIPT = {
    IM: [
        _ans("company_name", "Larch Parking B.V.", "Larch Parking B.V. operates car parks"),
        _ans("revenue", "EUR 52.0m", "Revenue was EUR 52.0m in FY2025", period="FY2025", basis="actual",
             scope="company"),
        _ans("employees", "3.5K", "The business employs 3.5K people as of 31 December 2025",
             period="31 December 2025", unit="employees"),
        _ans("key_people", "Katharina Larsen", "Katharina Larsen is Chief Executive Officer of Larch Parking",
             role="Chief Executive Officer", org="Larch Parking"),
        _ans("process_dates", "Binding offers due", "Binding offers are due on 30 April 2026",
             date="30 April 2026"),
        _row("t_sites", "head office in Utrecht, Netherlands", city="Utrecht", country="Netherlands",
             kind="head office"),
    ],
    LT: [
        _ans("company_name", "Larch-Parking", "Larch-Parking runs Birch Ledger"),
        _ans("erp", "Birch Ledger", "Larch-Parking runs Birch Ledger (ERP) on-premises"),
        _ans("key_people", "Mirabel Dekker", "Mirabel Dekker is Chief Information Officer of Larch Parking",
             role="Chief Information Officer", org="Larch Parking"),
        _row("t_systems", "Larch-Parking runs Birch Ledger (ERP) on-premises", category="erp",
             name="Birch Ledger", hosting="on-premises"),
    ],
    AT: [
        _ans("company_name", "Alder Mobility", "Alder Mobility is a rival car park operator"),
        _ans("revenue", "EUR 310.0m", "Alder Mobility revenue was EUR 310.0m in FY2025", period="FY2025",
             basis="actual", scope="company"),
        _ans("employees", "3.5K", "Alder Mobility employs 3.5K people as of 30 June 2025",
             period="30 June 2025", unit="employees"),
        _ans("key_people", "Sven Alderson", "Sven Alderson is Chief Executive Officer of Alder Mobility",
             role="Chief Executive Officer", org="Alder Mobility"),
        _ans("process_dates", "Books close", "Alder Mobility closes its books on 15 January 2027",
             date="15 January 2027"),
        _row("t_systems", "Alder Mobility runs Sorrel Platform (ERP) in its own data centre", category="erp",
             name="Sorrel Platform", hosting="on-premises"),
        _row("t_sites", "Alder Mobility employs 3.5K people", city="Lyon", country="France",
             kind="office"),
    ],
}
ALDER_WORDS = ("Alder", "310.0", "Sorrel Platform", "Sven", "15 January 2027", "Lyon")


def _xlsx(tmp_path, name, rows_by_sheet):
    from openpyxl import Workbook
    wb = Workbook()
    first = True
    for title, rows in rows_by_sheet.items():
        ws = wb.active if first else wb.create_sheet()
        ws.title = title
        first = False
        for r in rows:
            ws.append(r)
    p = tmp_path / name
    p.write_bytes(b"")
    buf = io.BytesIO()
    wb.save(buf)
    p.write_bytes(buf.getvalue())
    return str(p)


def _project(S, tmp_path, workbooks=True):  # noqa: F811
    _on(S)
    S.ingest_document(IM, IM_TEXT, source=IM)
    S.ingest_document(LT, LT_TEXT, source=LT)
    S.ingest_document(AT, AT_TEXT, source=AT)
    if workbooks:
        S.ingest_file(_xlsx(tmp_path, "Larch board pack.xlsx", {"P&L": [
            ["Line", "FY2024A", "FY2025A"], ["Net sales", 480, 520], ["COGS", -300, -330],
            ["Gross profit", 180, 190], ["EBITDA", 60, 66]]}))
        S.ingest_file(_xlsx(tmp_path, "Alder board pack.xlsx", {"P&L": [
            ["Line", "FY2024A", "FY2025A"], ["Net sales", 2900, 3100], ["COGS", -1800, -1900],
            ["Gross profit", 1100, 1200], ["EBITDA", 400, 450]]}))
        S.ingest_file(_xlsx(tmp_path, "Alder depots.xlsx", {"Depots": [
            ["Site", "Country", "Owner"], ["Lyon", "France", "A"], ["Lyon", "France", "B"],
            ["Lyon", "France", "C"]]}))


def _fake():
    return Fake(script=SCRIPT)


def _without(ov, *keys):
    o = copy.deepcopy(ov)
    for k in keys:
        o.pop(k, None)
    return o


def _asked(fake, name):
    return [p for p in fake.prompts if f'Document: "{name}' in p]


# ── names ────────────────────────────────────────────────────────────────────────────────

def test_a_name_in_another_spelling_is_the_same_company():
    names = ["Larch Parking B.V."]
    for other in ("Larch Parking", "Larch-Parking", "LARCH PARKING Ltd", "larch parking b.v. (the Company)",
                  "Lärch Parking N.V."):
        assert SJ.same_company(other, names), other
    assert not SJ.same_company("Larch Parkway", names)
    assert not SJ.same_company("Alder Mobility", names)
    assert SJ.key_of("Larch Parking Holdings Ltd") == "larch parking" == SJ.key_of("Larch-Parking GmbH")


def test_a_short_name_never_matches_inside_another_word():
    rx = SJ.matcher(["Ace"])
    assert SJ.count(SJ.fold("Ace and an ACE; the Palace, spaceship"), rx) == 2
    assert SJ.count(SJ.fold("Larch-Parking, Larch Parking and larchparking."),
                    SJ.matcher(["Larch Parking B.V."])) == 3
    assert SJ.count(SJ.fold("Larch Parkings"), SJ.matcher(["Larch Parking"])) == 0


def test_a_code_name_is_not_the_subject():
    metas = [{"doc_id": "a", "name": "a", "role": "cim", "priority": 0, "company": "Project Lime"},
             {"doc_id": "b", "name": "b", "role": "management_presentation", "priority": 1,
              "company": "Larch Parking B.V."}]
    got = SJ.subject_of(metas, None, project="lime")
    assert got["name"] == "Larch Parking B.V." and got["by"] == "documents"
    assert SJ.subject_of(metas[:1], None, project="Project Lime") is None
    assert "project lime" not in " ".join(got["names"]).lower()


def test_the_subject_comes_from_a_deal_document_first():
    metas = [{"doc_id": "r", "name": "report", "role": "technology_dd", "priority": 2, "company": "Alder Mobility"},
             {"doc_id": "m", "name": "memo", "role": "cim", "priority": 0, "company": "Larch Parking"}]
    assert SJ.subject_of(metas, None)["name"] == "Larch Parking"
    assert SJ.subject_of(metas[:1], None)["name"] == "Alder Mobility"          # no deal document: the best stated
    assert SJ.subject_of(metas, {"name": "Birch Holdings", "aliases": ["Birch"]})["by"] == "you"


# ── key documents: roles ─────────────────────────────────────────────────────────────────

def test_the_new_roles_find_a_due_diligence_report_by_name_and_title():
    assert K.role_of(LT, "")[0] == "technology_dd"
    assert K.role_of("Larch VDD.pdf", "")[0] == "dd_report"
    assert K.role_of("Larch red flag report.pdf", "")[0] == "dd_report"
    assert K.role_of("Larch IT assessment.docx", "")[0] == "technology_dd"
    assert K.role_of("Larch financial due diligence report.pdf", "")[0] == "financial_dd"
    assert K.role_of("Larch commercial DD.pdf", "")[0] == "commercial_dd"
    assert K.role_of("Larch legal due diligence.pdf", "")[0] == "legal_dd"
    assert K.role_of("Larch tax due diligence.pdf", "")[0] == "tax_dd"
    assert K.role_of("Larch ESG due diligence report.pdf", "")[0] == "esg_dd"
    assert K.role_of("Larch 0007.pdf", "Technology due diligence report")[0] == "technology_dd"
    assert K.role_of("Larch information memorandum.pdf", "")[0] == "cim"            # unchanged
    assert K.ROLES["technology_dd"]["priority"] > K.ROLES["management_presentation"]["priority"]
    assert K.ROLES["technology_dd"]["priority"] < K.ROLES["financial_model"]["priority"]


def test_a_deal_may_have_ten_key_documents_and_other_projects_six(S):  # noqa: F811
    S.ingest_document("Larch information memorandum.md", "# Larch IM\n\n" + "Larch text. " * 80)
    for kind in ("technology", "financial", "commercial", "legal", "tax", "ESG", "IT"):
        S.ingest_document(f"Larch {kind} due diligence report.md", f"# {kind}\n\n" + "Larch text. " * 80)
    S.ingest_document("Larch management presentation.md", "# MP\n\n" + "Larch text. " * 80)
    S.ingest_document("Larch process letter.md", "# PL\n\n" + "Larch text. " * 80)
    got = K.choose(S._store())
    assert got["layout"] == "deal" and 6 < len(got["key"]) <= 10
    assert [k["role"] for k in got["key"]][:2] == ["cim", "management_presentation"]


# ── the whole page ───────────────────────────────────────────────────────────────────────

def test_the_alder_documents_feed_nothing(S, tmp_path):  # noqa: F811
    _project(S, tmp_path)
    fake = _fake()
    ov = BD.build(S, caller=fake)
    assert ov["header"]["subject"]["name"] == "Larch Parking B.V." and ov["header"]["subject"]["by"] == "documents"
    assert ov["header"]["subject"]["source"] == IM
    keys = {k["doc_id"] for k in ov["key_documents"]}
    assert {IM, LT} <= keys and AT not in keys
    # the long Alder report was asked (its answer said so) and then left out; the Larch report took its place
    assert _asked(fake, AT) and _asked(fake, LT)
    tiles = {t["key"]: t for t in ov["tiles"]}
    # cg295: the board pack states FY2025 revenue AND EBITDA, the memorandum only revenue: both tiles are the board
    # pack's (one source, one format), never the memorandum's revenue beside the pack's EBITDA
    assert tiles["revenue"]["fact"]["value"] == "520" and not tiles["revenue"]["fact"].get("also")
    assert tiles["revenue"]["fact"]["source"]["document"] == tiles["ebitda"]["fact"]["source"]["document"] == "Larch board pack.xlsx"
    assert tiles["employees"]["fact"]["value"] == "3.5K" and not tiles["employees"]["fact"].get("also")
    assert [r["fields"]["name"] for r in ov["tables"]["t_systems"]] == ["Birch Ledger"]
    assert "Birch Ledger" in json.dumps(ov["technology"]) and "Sorrel" not in json.dumps(ov["technology"])
    assert {p["name"] for p in ov["people"]} == {"Katharina Larsen", "Mirabel Dekker"}
    others = ov["other_companies"]
    assert [g["name"] for g in others] == ["Alder Mobility"]
    docs = {d["doc_id"] for d in others[0]["documents"]}
    assert AT in docs and "Alder board pack.xlsx" in docs and "Alder depots.xlsx" in docs
    # nothing of Alder anywhere else in what is served (tiles, tabs, tables, P&L, sites, line, timeline)
    text = json.dumps(_without(ov, "other_companies"), default=str)
    for w in ALDER_WORDS:
        assert w not in text, w
    pl = (ov.get("financials") or {}).get("pnl")
    assert pl is not None and "Larch board pack.xlsx" in json.dumps(ov["financials"])
    assert ov["location_more"]["left_out"]["other_company_tables"] == 2        # both Alder workbooks
    assert ov["financials"]["pnl"]["other_company_tables"] == 2
    assert all("Alder" not in json.dumps(s) for s in ov["date_suggestions"])


def test_a_document_found_to_be_alder_after_it_was_asked_is_not_asked_again(S, tmp_path):  # noqa: F811
    _project(S, tmp_path, workbooks=False)
    f1 = _fake()
    base = BD.collect(S, f1)
    assert len(_asked(f1, AT)) >= 1                                         # the calls were spent
    assert AT in {d for d, v in base["doc_about"].items() if v["about"] == "other"}
    assert AT not in base["key_ids"] and LT in base["key_ids"]
    # its answers are stored ...
    assert any(p["doc_id"] == AT for p in F.payloads(S._store(), "answers"))
    f2 = _fake()
    base2 = BD.collect(S, f2)
    assert _asked(f2, AT) == [] and _asked(f2, LT) == [] and _asked(f2, IM) == []   # ... and never asked again
    assert base2["key_ids"] == base["key_ids"]


def test_the_subject_under_another_spelling_is_the_subject(S, tmp_path):  # noqa: F811
    _project(S, tmp_path, workbooks=False)
    base = BD.collect(S, _fake())
    assert base["doc_about"][IM]["about"] == "subject" and base["doc_about"][LT]["about"] == "subject"
    assert base["subject"]["name"] == "Larch Parking B.V."


def test_a_document_of_another_company_is_found_without_a_model(S, tmp_path):  # noqa: F811
    _project(S, tmp_path, workbooks=False)
    S.ingest_document("Alder fleet notes.md", "# Fleet notes\n\nThe fleet grows by ten vehicles.", source="Alder fleet notes.md")
    S.ingest_document("Notes on the market.md", "# Market\n\n" + "Alder Mobility sells permits. " * 8 +
                      "Larch Parking is mentioned once.", source="Notes on the market.md")
    S.ingest_document("Notes on both.md", "# Both\n\n" + "Alder Mobility is named here. " * 3 +
                      "Larch Parking is named here. " * 2, source="Notes on both.md")
    S.ingest_document("Larch parking tariffs.md", "# Tariffs\n\nPrices per hour.", source="Larch parking tariffs.md")
    S.ingest_document("Untitled.md", "# Untitled\n\nNothing about companies.", source="Untitled.md")
    base = BD.collect(S, _fake())
    ab = {d: v["about"] for d, v in base["doc_about"].items()}
    assert ab["Alder fleet notes.md"] == "other"                  # the file name
    assert ab["Notes on the market.md"] == "other"                # 8 mentions against 1: at least 3 and 5 times as often
    assert ab["Notes on both.md"] == "subject"                    # 3 vs 2: not 5 times as often
    assert ab["Larch parking tariffs.md"] == "subject"
    assert "Untitled.md" not in ab                                # unknown


def test_no_subject_known_behaves_as_before(S, monkeypatch):  # noqa: F811
    _on(S)
    from tests.test_cg167_overview import MP, IM as OLD_IM
    S.ingest_document("Sorrel information memorandum.md", OLD_IM.replace("Larch", "Sorrel"), source="Sorrel information memorandum.md")
    S.ingest_document("Sorrel management presentation.md", MP.replace("Larch", "Sorrel"), source="Sorrel management presentation.md")
    script = {n: [a for a in v if a["id"] != "company_name"] for n, v in {
        "Sorrel information memorandum.md": [
            _ans("revenue", "EUR 41.2m", "Revenue was EUR 41.2m in FY2025", period="FY2025", basis="actual",
                 scope="company"),
            _ans("erp", "SAP S/4HANA", "x")][:1],
        "Sorrel management presentation.md": [
            _ans("revenue", "EUR 40.9m", "Revenue FY2025: EUR 40.9m.", period="FY2025", basis="actual"),
            _ans("erp", "SAP S/4HANA", "The ERP system is SAP S/4HANA.")]}.items()}
    ov = BD.build(S, caller=Fake(script=script))
    assert ov["header"]["subject"] is None and ov["other_companies"] == []
    real = SJ.analyse
    monkeypatch.setattr(SJ, "analyse", lambda *a, **k: SJ.Context(None, {}, {}, set()))
    old = BD.build(S, caller=Fake(script=script))
    monkeypatch.setattr(SJ, "analyse", real)
    vol = ("as_of", "read_at", "counts")
    new_ = _without(ov, "other_companies", *vol)
    old_ = _without(old, "other_companies", *vol)
    new_["header"].pop("as_of", None), old_["header"].pop("as_of", None)
    assert new_ == old_


# ── the person decides ───────────────────────────────────────────────────────────────────

def test_the_person_sets_the_subject_marks_documents_and_undoes_it(S, tmp_path):  # noqa: F811
    _project(S, tmp_path, workbooks=False)
    BD.collect(S, _fake())
    # a word on a document beats the documents: the Alder report is about the subject
    assert PS.set_doc_about(S, AT, "subject")
    b = BD.collect(S, _fake())
    assert AT in b["key_ids"] and b["doc_about"][AT]["about"] == "subject"
    assert PS.set_doc_about(S, AT, None)                                      # undone
    b = BD.collect(S, _fake())
    assert AT not in b["key_ids"] and b["doc_about"][AT]["about"] == "other"
    # the other way: the Larch report is about another company
    assert PS.set_doc_about(S, LT, "other", "Birch Holdings")
    b = BD.collect(S, _fake())
    assert LT not in b["key_ids"] and b["doc_about"][LT] == {"about": "other", "company": "Birch Holdings", "by": "you"}
    assert "Birch Holdings" in [g["name"] for g in b["other_companies"]]
    assert PS.doc_about_words(S._store()) == {LT: {"about": "other", "company": "Birch Holdings"}}
    assert PS.set_doc_about(S, LT, None)
    assert PS.doc_about_words(S._store()) == {}
    # the person names the subject
    assert PS.set_subject(S, "Alder Mobility", ["Alder"])
    b = BD.collect(S, _fake())
    assert b["subject"]["by"] == "you" and b["subject"]["name"] == "Alder Mobility"
    assert AT in b["key_ids"] and IM not in b["key_ids"]
    assert PS.set_subject(S, None)
    b = BD.collect(S, _fake())
    assert b["subject"]["by"] == "documents" and b["subject"]["name"] == "Larch Parking B.V."
    assert PS.subject_word(S._store()) is None


def test_the_page_shows_the_persons_subject_at_once(S, tmp_path):  # noqa: F811
    _project(S, tmp_path, workbooks=False)
    base = BD.collect(S, _fake())
    PS.set_subject(S, "Birch Holdings")
    ov = BD.present(S, base)
    assert ov["header"]["subject"]["by"] == "you" and ov["header"]["subject"]["name"] == "Birch Holdings"


def test_a_redaction_drops_the_persons_word_and_never_brings_an_older_one_back(monkeypatch):
    from tests.test_cg169_forget import _left, _one_doc
    from tests.test_prune_commit import _teardown
    import canongraph.server as Srv
    d, s, dd, did = _one_doc(monkeypatch)
    try:
        PS.set_doc_about(Srv, did, "other", "Quillfeather Works")
        PS.set_doc_about(Srv, did, "subject")
        PS.set_doc_about(Srv, did, "other", "Quillfeather Works")
        assert PS.doc_about_words(s) == {did: {"about": "other", "company": "Quillfeather Works"}}
        assert _left(dd, "Quillfeather")
        Srv.redact(did)
        assert PS.doc_about_words(s) == {}                                   # no older word comes back
        assert _left(dd, "Quillfeather") == [], "the company the person typed is still on disk"
    finally:
        _teardown(d)


# ── the route ────────────────────────────────────────────────────────────────────────────

def test_the_route_validates_and_stores_only_the_persons_words(S, tmp_path):  # noqa: F811
    _project(S, tmp_path, workbooks=False)
    V.build_now(S, _fake())
    c = TestClient(S.build_rest_app())
    url = "/v1/overview/about"
    assert c.post(url, json={"doc_id": AT, "about": "subject"}).status_code == 200
    assert PS.doc_about_words(S._store())[AT]["about"] == "subject"
    assert c.post(url, json={"doc_id": AT, "about": None}).status_code == 200
    assert c.post(url, json={"doc_id": LT, "about": "other", "company": "Birch Holdings"}).json()["company"] == "Birch Holdings"
    for body in ({"doc_id": LT, "about": "somebody"}, {"doc_id": 7, "about": "other"}, {"about": "other"},
                 {"doc_id": LT, "about": "other", "company": "x" * 121}, {"doc_id": LT, "about": "other", "company": 5},
                 {"subject": "text"}, {"subject": {"name": ""}}, {"subject": {"name": "y" * 121}},
                 {"subject": {"name": "A", "aliases": "B"}}, {"subject": {"name": "A", "aliases": ["b"] * 11}}):
        r = c.post(url, json=body)
        assert r.status_code == 400, body
    r = c.post(url, json={"doc_id": "Not in this project.md", "about": "other"})
    assert r.status_code == 409
    assert c.post(url, json={"subject": {"name": "Birch Holdings", "aliases": ["Birch"]}}).status_code == 200
    assert PS.subject_word(S._store()) == {"name": "Birch Holdings", "aliases": ["Birch"]}
    assert c.post(url, json={"subject": None}).status_code == 200 and PS.subject_word(S._store()) is None
    rows = S._store().query("SELECT payload FROM event_log WHERE kind = ?", ("overview_fact",))
    assert not any("x" * 121 in r["payload"] for r in rows)
    assert c.post(url, content=b"x" * (300 * 1024), headers={"content-type": "application/json"}).status_code == 413
    assert "POST /api/v1/overview/about" in open(os.path.join(os.path.dirname(__file__), "..", "desktop", "src-tauri",
                                                               "allowed_routes.txt")).read().splitlines()


def test_the_served_page_passes_the_schema(S, tmp_path):  # noqa: F811
    import jsonschema
    _project(S, tmp_path, workbooks=False)
    schema = json.load(open(os.path.join(os.path.dirname(__file__), "fixtures", "overview.schema.json")))
    jsonschema.validate(BD.build(S, caller=_fake()), schema)


# ── the pieces ───────────────────────────────────────────────────────────────────────────

def test_tables_of_another_company_are_not_candidates(S, tmp_path):  # noqa: F811
    from canongraph.overview import pnl as PL, sites as ST
    _project(S, tmp_path)
    store = F.store_of(S)
    full = PL.pnl(store, [], today_year=2026)
    assert full and full["left_out"]["other_company_tables"] == 0
    cut = PL.pnl(store, [], today_year=2026, excluded_docs={"Alder board pack.xlsx"})
    assert cut["left_out"]["other_company_tables"] == 1
    assert {t["doc_id"] for t in cut["tables"]} == {"Larch board pack.xlsx"}
    assert PL.pnl(store, [], today_year=2026, excluded_docs={"Alder board pack.xlsx", "Larch board pack.xlsx"}) is None
    s0 = ST.find(store)
    s1 = ST.find(store, excluded_docs={"Alder depots.xlsx"})
    assert "Lyon" in {x["city"] for x in s0["sites"]} and "Lyon" not in {x["city"] for x in s1["sites"]}
    assert s1["left_out"]["other_company_tables"] == 1 and s0["left_out"]["other_company_tables"] == 0


# ── a number keeps its scale ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("value,unit,num,u", [
    ("3.5K", "employees", "3.5K", "employees"), ("3.5K", None, "3.5K", None), ("3,500", "employees", "3,500", "employees"),
    ("2 thousand", None, "2K", None), ("1.2m", "people", "1.2M", "people"),
    ("EUR 41.2m", "EUR", "41.2", "EUR m"), ("EUR 41.2m", None, "41.2", "EUR m"), ("EUR 41.2m", "EUR m", "41.2", "EUR m"),
    ("$5m", "USD", "5", "USD m"), ("12%", "%", "12", "%"), ("412", None, "412", None)])
def test_a_scale_is_never_dropped_when_a_unit_is_supplied(value, unit, num, u):
    assert PG.split_value(value, unit) == (num, u)
