"""cg224 - `score.py --room-dir DIR` scores a room the script did not generate: DIR/answer_key.json is its key and
DIR/files/ its files. The room here is three invented files made inside the test (nothing from any real project)."""
import hashlib
import importlib.util
import json
import os
import subprocess
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EVAL = os.path.join(REPO, "scripts", "eval", "overview")


def _load(name):
    spec = importlib.util.spec_from_file_location("cg224_" + name, os.path.join(EVAL, name + ".py"))
    sys.path.insert(0, EVAL)
    try:
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(EVAL)
    return mod


SC = _load("score")
MR = _load("make_room")

IM = "Zeta Laboratories Information Memorandum.docx"
PL = "Zeta Laboratories Process Letter.docx"
FM = "Zeta Laboratories Financial Model.xlsx"
HQ_LINE = "Zeta Laboratories Ltd (Zeta) is headquartered in Norwich, United Kingdom, and tests water samples."
REV_LINE = "Revenue reached £120.0m in FY2026, and the group sold 100 percent of an old unit."


def _toy(tmp_path):
    """A three-file room and its key, in the folder shape `--room-dir` reads."""
    room = tmp_path / "toyroom"
    files = room / "files"
    files.mkdir(parents=True)
    filler = [("p", f"The laboratory continues to improve turnaround for routine samples, point {i}, which management reviews each quarter.") for i in range(12)]
    (files / IM).write_bytes(MR.docx_bytes("Zeta Laboratories - Information Memorandum", [
        ("h1", "1. Summary"), ("p", HQ_LINE), ("p", REV_LINE), ("p", "A rival, Quince Testing, reported revenue of £999.0m in FY2026.")] + filler))
    (files / PL).write_bytes(MR.docx_bytes("Process letter", [("p", "Zeta Laboratories Ltd is for sale. Indicative offers are due on 8 June 2026.")] + filler))
    (files / FM).write_bytes(MR.xlsx_bytes({"P&L": [["Zeta Laboratories - Income statement (GBP m)"], ["Line item", "FY2025A", "FY2026A"], ["Revenue", 110.0, 120.0],
                                                    ["Cost of sales", -70.0, -75.0], ["Gross profit", 40.0, 45.0], ["EBITDA", 20.0, 24.0]]}))
    key = {
        "version": 2, "seed": 0, "years": ["FY2026A"],
        "company": {"name": "Zeta Laboratories Ltd", "aliases": ["Zeta Laboratories", "Zeta"], "other": "Quince Testing Ltd", "others": ["Quince Testing"]},
        "docs": {"call": "none.vtt", "agenda": "none.docx", "not_calls": [], "older": []},
        "files": {IM: {"role": "cim", "about": "subject"}, PL: {"role": "process_letter", "about": "subject"}, FM: {"role": "financial_model", "about": "subject"}},
        "facts": [
            {"id": "deal.company_name", "kind": "deal", "qid": "company_name", "value": "Zeta Laboratories Ltd", "aliases": ["Zeta"]},
            {"id": "deal.headquarters", "kind": "deal", "qid": "headquarters", "value": "Norwich, United Kingdom", "aliases": ["Norwich"]},
            {"id": "tile.revenue", "kind": "tile", "slot": "revenue", "value": 120e6, "unit": "GBP", "currency": "GBP", "period": "FY2026", "year": 2026},
            {"id": "date.ioi", "kind": "date", "label": "Indicative offers due", "text": "8 June 2026", "iso": "2026-06-08"},
        ],
        "reads": [
            {"fact": "deal.company_name", "file": IM, "qid": "company_name", "needle": "Zeta Laboratories Ltd (Zeta) is headquartered", "ans": {"value": "Zeta Laboratories Ltd"}},
            {"fact": "deal.headquarters", "file": IM, "qid": "headquarters", "needle": "headquartered in Norwich, United Kingdom", "ans": {"value": "Norwich, United Kingdom"}},
            {"fact": "tile.revenue", "file": IM, "qid": "revenue", "needle": "Revenue reached £120.0m in FY2026",
             "ans": {"value": "£120.0m", "period": "FY2026", "basis": "actual", "scope": "company"}},
            {"fact": "other.revenue", "file": IM, "qid": "revenue", "needle": "reported revenue of £999.0m in FY2026",
             "ans": {"value": "£999.0m", "period": "FY2026", "basis": "actual", "scope": "company"}},
            {"fact": "date.ioi", "file": PL, "qid": "process_dates", "needle": "Indicative offers are due on 8 June 2026",
             "ans": {"value": "Indicative offers due", "date": "8 June 2026"}},
        ],
        "injections": [], "traps": ["a rival's revenue beside the company's"],
        "must_not": [{"id": "mn.rev.rival", "type": "figure", "section": "tile", "why": "the rival's revenue", "slot": "revenue", "value": 999e6}],
    }
    (room / "answer_key.json").write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    return room, key


def _digest(folder):
    return {n: hashlib.sha256((folder / n).read_bytes()).hexdigest() for n in sorted(os.listdir(folder))}


@pytest.fixture(scope="module")
def toy_run(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("cg224")
    room, key = _toy(tmp)
    before = _digest(room / "files")
    out = str(tmp / "out")
    p = subprocess.run([sys.executable, os.path.join(EVAL, "score.py"), "--room-dir", str(room), "--fake", "--work", str(tmp / "w"), "--out", out],
                       capture_output=True, text=True, timeout=300, cwd=REPO)
    assert p.returncode == 0, p.stderr[-2000:]
    with open(out + ".json") as fh:
        rep = json.load(fh)
    return {"rep": rep, "room": room, "before": before, "work": tmp / "w", "text": open(out + ".txt").read()}


def test_the_given_room_is_scored_not_the_built_in_one(toy_run):
    rep = toy_run["rep"]
    assert rep["mode"] == "fake"
    assert 4 <= rep["totals"]["in_key"] < 20          # the toy key's few facts, not the built-in room's 207
    assert rep["subject"]["subject_found"] is True and rep["subject"]["subject_name"]
    assert "Zeta" in rep["subject"]["subject_name"]


def test_what_the_key_asks_for_is_found(toy_run):
    s = toy_run["rep"]["sections"]
    assert s["deal facts"]["right"] == 2 and s["deal facts"]["wrong"] == 0
    assert s["tiles"]["right"] >= 1 and s["tiles"]["wrong"] == 0
    assert s["timeline suggestions"]["right"] == 1


def test_a_value_the_key_forbids_is_not_shown(toy_run):
    assert toy_run["rep"]["must_not_hits"] == []


def test_the_room_folder_is_read_only_and_the_run_has_its_own_home(toy_run):
    assert _digest(toy_run["room"] / "files") == toy_run["before"]
    assert sorted(os.listdir(toy_run["room"])) == ["answer_key.json", "files"]
    assert (toy_run["work"] / "home").is_dir()


def test_the_key_documents_are_the_rooms_own(toy_run):
    kd = toy_run["rep"]["key_documents"]
    assert kd["wrong"] == 0 and kd["right"] >= 2


def test_room_helpers_default_to_the_built_in_room_and_follow_a_key_that_says_otherwise():
    plain = SC.room_docs({})
    assert plain["call"] == MR.CALL and plain["agenda"] == MR.AGENDA and plain["older"] == [MR.FM2]
    own = SC.room_docs({"docs": {"call": "c.vtt", "agenda": "a.docx", "not_calls": ["a.docx", "i.txt"], "older": ["m3.xlsx"]}})
    assert own == {"call": "c.vtt", "agenda": "a.docx", "not_calls": ["a.docx", "i.txt"], "older": ["m3.xlsx"]}
    assert SC.other_words({"company": {"other": "Birch Logistics B.V."}}) == ["birch"]
    assert SC.other_words({"company": {"other": "Quince Testing Ltd", "others": ["Rowan Assay Group"]}}) == ["quince", "rowan"]
    names = SC.must_names({"must_not": [{"id": "m1", "section": "sites", "type": "name", "value": "Ghent", "aliases": ["Gent"]},
                                       {"id": "m2", "section": "sites", "type": "figure", "value": 1}]}, "sites")
    assert names == {"ghent": "m1", "gent": "m1"}


def test_a_group_of_key_documents_is_satisfied_by_any_one_member():
    key = {"files": {"a.pptx": {"role": "management_presentation", "about": "subject", "group": "mp"},
                     "a.pdf": {"role": "management_presentation", "about": "subject", "group": "mp"},
                     "m3.xlsx": {"role": "financial_model", "about": "subject", "older": True},
                     "m4.xlsx": {"role": "financial_model", "about": "subject"},
                     "down.xlsx": {"role": "financial_model", "about": "subject", "scenario": True}}}
    base = {"sec": {"key_documents": [{"name": "a.pdf"}, {"name": "m4.xlsx"}, {"name": "down.xlsx"}]}}
    sec = SC.key_documents_section(key, base).as_dict()
    assert sec["right"] == 2 and sec["wrong"] == 0 and sec["missing"] == 0 and sec["neutral"] == 1
    sec = SC.key_documents_section(key, {"sec": {"key_documents": [{"name": "m3.xlsx"}, {"name": "a.pptx"}, {"name": "a.pdf"}]}}).as_dict()
    assert sec["wrong"] == 1 and sec["right"] == 1 and sec["missing"] == 1 and sec["neutral"] == 1


def test_a_room_dir_without_a_files_folder_is_refused(tmp_path):
    (tmp_path / "answer_key.json").write_text("{}")
    p = subprocess.run([sys.executable, os.path.join(EVAL, "score.py"), "--room-dir", str(tmp_path), "--fake"], capture_output=True, text=True, timeout=120, cwd=REPO)
    assert p.returncode != 0
