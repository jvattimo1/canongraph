"""e2: the name book measured on the c1 fictional project (tests/eval/connect/), no model anywhere.

    PYTHONPATH=$PWD python -m pytest -p no:cacheprovider -q -s tests/eval/test_e2_name_book_eval.py

Three things:
  * the generator's NAME DISTRACTORS (off by default) are additive: with them on, every document
    the project had is written the same; only the two workbooks gain rows and new files appear;
  * with no variants written (variant rate 0), every reply checked is byte-identical with the name
    book on and off;
  * size 60, without and with distractors (engine without extractor; with distractors also with the
    bundled extractor): the scorecard, written to tests/eval/name_book_eval_result.json, and the
    one hard number of the design: ZERO wrong automatic joins, over every pair the book holds.
"""
import json
import os
import tempfile

import pytest

from tests.eval.connect import gen, questions, run as connect

HERE = os.path.dirname(os.path.abspath(__file__))


def _files(d):
    out = {}
    for f in sorted(os.listdir(d)):
        if f.endswith((".md", ".txt")):
            with open(os.path.join(d, f), encoding="utf-8") as fh:
                out[f] = fh.read()
    return out


def test_distractors_are_off_by_default_and_only_add(tmp_path):
    off = gen.build(str(tmp_path / "off"))
    on = gen.build(str(tmp_path / "on"), distractors=True)
    assert off["rivals"] == [] and not off["distractors"]
    a, b = _files(tmp_path / "off"), _files(tmp_path / "on")
    assert all(b[f] == t for f, t in a.items())                  # every old document unchanged
    assert {d["kind"] for d in on["docs"]} - {d["kind"] for d in off["docs"]} == \
        {"distractor_contract", "distractor_term"}
    kinds = {r["distractor"] for r in on["rivals"]}
    assert kinds == {"parent", "legal_form", "sibling", "abbreviation_claim", "shared_surname",
                     "shared_first_word",          # round 2: the independent review's pairs
                     "digits", "person_vs_firm_spacing", "possessive", "last_first_onto_a_firm",
                     "term_two_legal_forms",
                     # round 3: the second review's pairs
                     "defined_elsewhere", "short_term_inside_longer_name",
                     "statement_firm_vs_person_cell", "trailing_stop_vs_acronym",
                     "compatibility_superscript",
                     # round 4: the third review's bridges
                     "all_capitals_bridge", "all_capitals_hyphen_bridge", "hyphen_chain_bridge",
                     "last_first_bridge"}
    ix = questions.index(on)
    real = {f.casefold() for e in ix["ents"] for f in questions.forms_of(on, ix, e)}
    assert not any(r["name"].casefold() in real for r in on["rivals"])   # never a real form
    # truth is unchanged: the same questions, the same answers
    assert questions.build_questions(off) == questions.build_questions(on)


def test_no_variants_every_reply_is_byte_identical_with_the_book_on_and_off():
    tmp = tempfile.mkdtemp(prefix="cg-e2-ident-")
    room = os.path.join(tmp, "room")
    truth = gen.build(room, gen.DEFAULT_SIZE, gen.DEFAULT_SEED, variant_rate=0.0)
    env = {"CANONGRAPH_HOME": os.path.join(tmp, "home"), "CG_BACKEND": "embedded",
           "CG_DATA_DIR": os.path.join(tmp, "data"), "CG_TOPOLOGY": "topologies/universal.yaml",
           "CG_INGEST_ROOTS": tmp, "CG_EXTRACTION_MODE": "inline", "CG_SPOTTER": None,
           "CG_READ_ONLY": None, "CG_TOKENS": None, "CG_AUTH_TOKEN": None, "CG_NAME_BOOK": None}
    cwd = os.getcwd()
    import shutil
    try:
        with connect._env(env):
            os.chdir(connect.REPO)
            import canongraph.server as S
            S._reset_backend()
            try:
                for d in truth["docs"]:
                    assert S.ingest_file(os.path.join(room, d["file"])).get("extracted")
                from canongraph import namebook as _nb    # round 5: the builder lands first
                assert _nb.settle(S._store(), 600)
                qs = questions.build_questions(truth)
                tabs = {t["doc_id"]: t["table"] for t in S.tables(op="list")["tables"]}
                reg, inv = tabs[truth["register_file"]], tabs[truth["inventory_file"]]
                v0, p0 = truth["vendors"][0]["name"], truth["people"][0]["name"]

                def replies():
                    out = [S.tables(op="read", table=reg, where={"vendor": v0}),
                           S.tables(op="aggregate", table=reg, group_by=["vendor"]),
                           S.tables(op="aggregate", table=inv, where={"owner": p0},
                                    group_by=["owner"]),
                           S.sql(f"SELECT vendor, COUNT(*) n FROM {reg} GROUP BY vendor"),
                           S.grep(pattern=v0), S.figures(entity=v0)]
                    out += [S.search(q["text"], top_k=10) for q in qs[::4]]
                    return json.dumps(out, sort_keys=True, default=str)
                on = replies()
                with connect._env({"CG_NAME_BOOK": "off"}):
                    off = replies()
                assert on == off
            finally:
                S._reset_backend()
                os.chdir(cwd)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@pytest.mark.parametrize("distractors", [False, True], ids=["plain", "distractors"])
def test_name_book_scorecard_at_size_60(distractors):
    size = int(os.getenv("CG_CONNECT_SIZE") or gen.DEFAULT_SIZE)
    assert size <= 100, "the name-book eval runs at size 60 (never 600 here)"
    conds = ["no_extractor", "bundled_extractor"] if distractors else ["no_extractor"]
    card, info = connect.run(size, conditions=conds, distractors=distractors)
    text = json.dumps(card, indent=2, sort_keys=True)
    assert tempfile.gettempdir() not in text and "/Users/" not in text
    print("\n" + connect.render(card))
    print("run info (not part of the scorecard):", info)
    name = f"name_book_eval_result.{'distractors' if distractors else 'plain'}.json"
    with open(os.path.join(HERE, name), "w", encoding="utf-8") as fh:
        fh.write(text + "\n")
    for cond, res in card["conditions"].items():
        nb = res["name_book"]
        assert nb["wrong_joins"]["of"] > 0
        assert nb["wrong_joins"]["pairs"] == 0, (cond, nb["wrong_joins"])
        for k, d in nb["distractor_wrong_joins"].items():
            assert d["wrong"] == 0, (cond, k, d)
        if distractors:
            assert sum(d["held"] for d in nb["distractor_wrong_joins"].values()) > 0
