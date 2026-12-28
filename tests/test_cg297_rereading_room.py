"""cg297 / cg298: the invented room is scored by the real engine with a scripted provider, wave by wave: all true
items, nothing wrong, 0 must-not. And the scorer can FAIL: each careless answer it is fed costs points or is a
must-not hit."""
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _score(*extra):
    r = subprocess.run([sys.executable, str(ROOT / "scripts/eval/rereading/score.py"), "--fake", *extra],
                       capture_output=True, text=True, timeout=300, cwd=str(ROOT))
    m = re.search(r"score (-?\d+)/(\d+)  wrong (\d+)  must-not hits (\d+)", r.stdout)
    assert m, r.stdout + r.stderr[-800:]
    return r.returncode, int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)), r.stdout


def test_the_room_has_the_briefs_size_and_a_key_per_wave():
    sys.path.insert(0, str(ROOT / "scripts/eval/rereading"))
    try:
        from room import KEY, WAVES
    finally:
        sys.path.pop(0)
    assert len(WAVES) == 3
    assert sum(len(w["docs"]) for w in WAVES) == 12 and sum(len(w["calls"]) for w in WAVES) == 3
    assert len(KEY["waves"]) == 3 and all(k["links"] and k["status"] and k["statements"] for k in KEY["waves"])
    assert any(m == "assumed" for _, m, *_ in KEY["waves"][-1]["statements"])
    assert KEY["must_not"]["links"] and KEY["must_not"]["statements"] and KEY["must_not"]["status"]


def test_the_room_scores_all_right_with_no_must_not_hits():
    code, got, total, wrong, bad, out = _score()
    assert code == 0 and got == total and wrong == 0 and bad == 0, out
    assert total >= 30, out


@pytest.mark.parametrize("inject,kind", [("wrong-link", "wrong"), ("must-not-link", "must-not"),
                                         ("wrongly-stated", "must-not"), ("draft-as-final", "must-not"),
                                         ("joke", "must-not"), ("stale-active", "must-not")])
def test_the_scorer_fails_a_careless_answer(inject, kind):
    code, got, total, wrong, bad, out = _score("--inject", inject)
    assert code == 1, out
    assert got < total, out                      # every careless answer costs points
    assert (wrong if kind == "wrong" else bad) >= 1, out
