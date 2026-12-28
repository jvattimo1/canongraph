"""cg332: the invented room has two more waves for what re-reading may start to use once it has earned it. The score
reports earned-right, earned-wrong (must be 0) and not-earned, and it can FAIL: a value forced to count after one pass
is an earned-wrong. Fake mode only (a scripted provider; no model, no network)."""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _score(*extra):
    r = subprocess.run([sys.executable, str(ROOT / "scripts/eval/rereading/score.py"), "--fake", *extra],
                       capture_output=True, text=True, timeout=600, cwd=str(ROOT))
    m = re.search(r"earned: right (\d+)/(\d+)  wrong (\d+)  not earned (\d+)", r.stdout)
    assert m, r.stdout + r.stderr[-800:]
    return r.returncode, [int(x) for x in m.groups()], r.stdout


def test_the_room_earns_what_it_should_and_nothing_it_should_not():
    code, (right, want, wrong, not_earned), out = _score()
    assert code == 0, out
    # 13 earned (7 statuses and 6 about), 0 wrong; 2 kept as annotations only: the flipped value and the
    # one-pass value, and (cg334) an about its quote does not say (the one the person said is not right is gone altogether)
    assert right == want == 13 and wrong == 0 and not_earned == 3, out


def test_the_scorer_fails_a_value_that_counts_too_soon():
    code, (right, want, wrong, not_earned), out = _score("--inject", "earn-too-soon")
    assert code == 1 and wrong >= 1 and "Reed hedge list.md" in out, out


def test_the_scorer_fails_a_label_its_quote_does_not_say():
    """cg334: with the quote test switched off, the hedge plan's 'about' (given twice, never said) counts."""
    code, (right, want, wrong, not_earned), out = _score("--inject", "earn-unsaid")
    assert code == 1 and wrong >= 1 and "Reed hedge plan.md" in out, out
