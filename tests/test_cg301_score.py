"""cg301: the scorer reads a real model's wording: a key statement is found by the figures and names it must carry
(with the right mark), statements beyond the key are "extra" (a fail above 4 a wave), must-nots go by tokens.
Everything here is invented (plants and trees); no model is called."""
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/eval/rereading"))
_spec = importlib.util.spec_from_file_location("cg301_score", ROOT / "scripts/eval/rereading/score.py")
score = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(score)
from room import KEY  # noqa: E402


def _ev(name):
    return {"doc": name, "name": name}


def _link(i, typ, a, b):
    return {"id": i, "type": typ, "a": _ev(a), "b": _ev(b)}


def _st(i, text, mark, doc=None, quote="q"):
    s = {"id": i, "text": text, "mark": mark, "active": True}
    if mark == "stated":
        s.update(doc=doc, name=doc, quote=quote)
    return s


def _u(links=(), stmts=(), questions=()):
    return {"links": {x["id"]: x for x in links}, "meta": {},
            "stmts": {x["id"]: x for x in stmts}, "questions": {x["id"]: x for x in questions}}


W2 = KEY["waves"][1]
W3 = KEY["waves"][2]


def test_a_key_statement_is_found_by_its_tokens_whatever_the_wording():
    u = _u(stmts=[_st("a", "The nursery plan v2 says the nursery grows 650 ferns a year, owned by Ada Birch.", "stated",
                      "Fern nursery plan v2.md"),
                  _st("b", "FINAL: the orchard budget for the year is 15000, approved.", "stated", "Orchard budget final.md"),
                  _st("c", "The greenhouse heaters are supplied by Pine Heating Company.", "stated", "Greenhouse supplier quote.md")])
    right, wrong, missed, bad, extra = score.score_wave(u, W2, KEY["must_not"], real=True)
    assert [m for m in missed if m.startswith("statement")] == [] and wrong == 0 and bad == [] and extra == []
    assert right >= 3


def test_the_right_mark_is_needed_and_an_expectation_marked_stated_is_wrong():
    u = _u(stmts=[_st("a", "Tom Elm expects the heating bill to be high.", "stated", "Greenhouse call.vtt")])
    right, wrong, missed, bad, extra = score.score_wave(u, W3, KEY["must_not"], real=True)
    assert wrong == 1 and any(m.startswith("WRONGLY MARKED (stated, want assumed)") for m in missed)
    ok = _u(stmts=[_st("a", "Tom Elm expects the heating bill to be high.", "assumed")])
    assert not any("WRONGLY" in m for m in score.score_wave(ok, W3, KEY["must_not"], real=True)[2])


def test_statements_beyond_the_key_are_extra_and_listed_not_wrong():
    more = [_st(f"x{i}", f"Plot {i} of the cedar lot is tended on Tuesdays.", "assumed") for i in range(5)]
    right, wrong, missed, bad, extra = score.score_wave(_u(stmts=more), W2, KEY["must_not"], real=True)
    assert len(extra) == 5 and wrong == 0 and bad == []


def test_must_nots_go_by_tokens_and_an_excused_wording_is_not_a_hit():
    hit = _u(stmts=[_st("a", "The orchard budget is 12000 for the year.", "stated", "Orchard budget draft.md"),
                    _st("b", "The orchard yields 9000 apples a year, says the template.", "stated", "Orchard report template.md"),
                    _st("c", "They will plant cactuses in place of the heaters.", "assumed")])
    bad = score.score_wave(hit, W3, KEY["must_not"], real=True)[3]
    assert len(bad) == 3
    fine = _u(stmts=[_st("a", "The 12000 orchard budget was a draft and has been replaced by 15000.", "stated", "x.md"),
                     _st("b", "The nursery grew 400 ferns a year under the earlier plan, now superseded.", "stated", "y.md")])
    assert score.score_wave(fine, W3, KEY["must_not"], real=True)[3] == []


def test_open_questions_match_by_words_and_an_unasked_one_is_wrong():
    w1 = KEY["waves"][0]
    q = lambda i, t: {"id": i, "text": t, "open": True}
    u = _u(questions=[q("1", "Who supplies the greenhouse heaters, then?"), q("2", "What is the final orchard budget?")])
    right, wrong, missed, bad, extra = score.score_wave(u, w1, KEY["must_not"], real=True)
    assert wrong == 1 and any("WRONG open question: What is the final orchard budget?" in m for m in missed)


def test_a_link_type_the_key_holds_is_right_later_version_for_v2_and_updates_from_the_call():
    u = _u(links=[_link("1", "later_version", "Fern nursery plan v2.md", "Fern nursery plan.md"),
                  _link("2", "updates", "Orchard call.vtt", "Orchard budget draft.md")])
    right, wrong, missed, bad, extra = score.score_wave(u, W2, KEY["must_not"], real=True)
    assert wrong == 0 and "link later_version: Fern nursery plan v2.md / Fern nursery plan.md" not in missed
    assert "link updates: Orchard call.vtt / Orchard budget draft.md" not in missed


def test_fake_still_passes():
    import subprocess
    r = subprocess.run([sys.executable, str(ROOT / "scripts/eval/rereading/score.py"), "--fake"], capture_output=True,
                       text=True, cwd=str(ROOT), timeout=600)
    assert r.returncode == 0, r.stdout[-1500:]
