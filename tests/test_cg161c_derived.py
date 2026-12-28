"""cg161c — after a redaction, no file under `<data_dir>/derived/` holds anything the redacted
document said: the conflicts index (saved and in memory) goes in the same step as the briefing.
Invented names only (project "Larch")."""
import os

from tests.test_cg161_briefing import S, _two, _index  # noqa: F401
from canongraph.briefing import view as V
from canongraph import derived

SAID = ("41.0M", "260 people", "employs 260", "b.md")


def _docid(S, src):
    return next(r["doc_id"] for r in S._store().query("SELECT doc_id, source FROM document")
                if r["source"] == src)


def _offenders(d):
    out = []
    for root, _dirs, files in os.walk(d):
        for name in files:
            p = os.path.join(root, name)
            with open(p, "rb") as fh:
                blob = fh.read()
            out += [(os.path.relpath(p, d), w) for w in SAID if w.encode() in blob]
    return out


def test_nothing_under_derived_quotes_a_redacted_document(S):  # noqa: F811
    _two(S)
    _index(S)
    V.build_now(S)
    s = S._store()
    d = derived._dir(s)
    assert any(w == "41.0M" for _p, w in _offenders(d))      # the index and the view quote it
    S.redact(_docid(S, "b.md"))
    V.join(S)
    assert _offenders(d) == []
    hit = getattr(s, "_conflicts_index", None)
    assert hit is None or "41.0M" not in repr(hit[1])
