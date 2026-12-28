"""The "answers that lie in how things connect" measurement (tests/eval/connect/): a seeded fictional
project with a known truth, imported through the file path, questioned with no model anywhere.

This test asserts only that the harness runs, that the scorecard is well formed, and that two runs
give the same numbers. It sets NO quality threshold: the numbers are a first measurement. It prints
the scorecard (use -s) and writes tests/eval/connect_eval_result.json (numbers only, no paths).

The large run (not part of the suite):
    CG_CONNECT_SIZE=600 PYTHONPATH=$PWD python -m pytest -p no:cacheprovider -q -s \
        tests/eval/test_connect_eval.py
"""
import json
import os
import tempfile

from tests.eval.connect import gen, run as connect

HERE = os.path.dirname(os.path.abspath(__file__))
SHAPES = ("one_step", "two_step", "counting")


def _well_formed(card):
    assert card["documents"] >= 1
    for shape in SHAPES:
        assert card["questions"]["by_shape"].get(shape, 0) >= 1, shape
    assert set(card["conditions"]) == set(connect.CONDITIONS)
    for res in card["conditions"].values():
        assert res["documents_imported"] == card["documents"]
        for t in connect.LINK_TYPES:
            for split in ("all", "variant", "no_variant"):
                b = res["link_completeness"][t][split]
                assert 0 <= b["engine_any"] <= b["n"] and 0 <= b["raw_chunk"] <= b["n"]
        assert set(res["search"]["one_call"]) == set(connect.SETTINGS)
        for sh in SHAPES:
            b = res["search"]["one_call"]["defaults"][sh]["all"]
            assert b["n_questions"] >= 1
            for k in ("doc_recall@5", "doc_recall@10", "item_cov@5", "item_cov@10"):
                assert 0.0 <= b[k] <= 1.0
            assert b["doc_recall@5"] <= b["doc_recall@10"] + 1e-9
        assert "defaults" in res["search"]["two_call"]
        assert res["counting"]["by_route"]


def test_connect_eval_runs_and_is_deterministic():
    size = int(os.getenv("CG_CONNECT_SIZE") or gen.DEFAULT_SIZE)
    card, info = connect.run(size)
    _well_formed(card)
    text = json.dumps(card, indent=2, sort_keys=True)
    assert tempfile.gettempdir() not in text and "/Users/" not in text
    print("\n" + connect.render(card))
    print("run info (not part of the scorecard):", info)
    name = "connect_eval_result.json" if size == gen.DEFAULT_SIZE else \
        f"connect_eval_result.size{size}.json"
    with open(os.path.join(HERE, name), "w", encoding="utf-8") as fh:
        fh.write(text + "\n")
    if size == gen.DEFAULT_SIZE:
        again, _ = connect.run(size)
        assert json.dumps(again, indent=2, sort_keys=True) == text, "two runs differ"
