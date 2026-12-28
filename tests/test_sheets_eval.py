"""The diligence Q&A evaluation (tests/eval/sheets_eval.py) as a regression gate: every question
over the fictional data room is found, answered with the right numbers and cited to cells that add
up to the answer when re-read from the workbook file."""
import io

import pytest


def test_the_fictional_data_room_really_has_a_broken_workbook(tmp_path):
    import openpyxl
    from tests.eval import dataroom
    truth = dataroom.build(str(tmp_path))
    with pytest.raises(Exception):
        openpyxl.load_workbook(tmp_path / truth["files"]["plan"], read_only=True, data_only=True)


def test_diligence_questions_are_answered_with_cited_numbers():
    from tests.eval.sheets_eval import run
    rep = run()
    failed = [(r["id"], r.get("why") or r.get("cite_why")) for r in rep["results"]
              if not r["passed"]]
    assert not failed, failed
    assert all(v["extracted"] for v in rep["ingest"].values())
    assert rep["one_shot_table_surfaced"] >= 17
