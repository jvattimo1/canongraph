"""cg31 exact speedups — each memo returns exactly what it replaced (like cg29's
tests/test_cg29_exact_speedups.py). Measured on a 289-document memory: one autonomy sweep went
from 66 s cold / 36 s warm to 30 s / 4.2 s, every verdict unchanged.

Deliberate breaks (applied, seen to fail, reverted):
  * `scope_in` returning the memo's dict itself (no copy) -> the mutation test fails;
  * `_passage_copied_memo` keyed on the first context only -> the pairwise test fails.
"""
import random

from canongraph.autonomy import independence as I
from canongraph.autonomy import timescope as T

WORDS = ("the company revenue grew since july 2024 acme corp cfo dana reyes joined in q3 fy26 "
         "platform migration was completed until 2023 former head of sales").split()


def _text(rng, n):
    return " ".join(rng.choice(WORDS) for _ in range(n))


def test_passage_shingles_equal_shingles():
    rng = random.Random(1)
    for _ in range(300):
        t = _text(rng, rng.randint(0, 40))
        assert I._shingles_memo(t, I._PASSAGE_SHINGLE) == I.shingles(t, I._PASSAGE_SHINGLE)


def test_passage_copied_memo_equals_the_unmemoized_rule():
    rng = random.Random(2)
    pool = [_text(rng, rng.randint(2, 30)) for _ in range(40)]
    pool += [pool[0] + " extra words here", pool[1]]
    for _ in range(400):
        a = [rng.choice(pool) for _ in range(rng.randint(1, 3))]
        b = [rng.choice(pool) for _ in range(rng.randint(1, 3))]
        assert I.passage_copied(a, b) == I._passage_copied(a, b)
        assert I.passage_copied(b, a) == I._passage_copied(b, a)


def test_scope_in_memo_equals_the_unmemoized_reading():
    rng = random.Random(3)
    sentences = ["Dana Reyes has been CFO since July 2024.", "He was head of sales until 2023.",
                 "The former CFO left in Q3 FY26.", "Revenue was $40m as of March 2025.",
                 "Acme Corp", ""]
    for _ in range(200):
        s = rng.choice(sentences)
        v = rng.choice([None, "CFO", "head of sales", "$40m", "Acme"])
        dd = rng.choice([None, (24300, 24311), [24300, 24311]])
        fy = rng.choice([1, 4, 7])
        assert T.scope_in(s, v, dd, fy) == T._scope_in(s, v, dd, fy)


def test_scope_in_hands_each_caller_its_own_copy():
    s, v = "Dana Reyes has been CFO since July 2024.", "CFO"
    first = T.scope_in(s, v, None, 1)
    assert first
    first["valid_from"] = "tampered"
    first["text"] = "tampered"
    assert T.scope_in(s, v, None, 1) == T._scope_in(s, v, None, 1)
