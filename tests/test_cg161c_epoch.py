"""cg161c — a briefing build that was reading when a document was redacted saves nothing it
read (neither the view nor the first-seen sidecar); it reads again. Invented names only
(project "Larch")."""
import json

from tests.test_cg161_briefing import S, _two, _index  # noqa: F401
from canongraph.briefing import build as B, view as V
from canongraph import derived


def _docid(S, src):
    return next(r["doc_id"] for r in S._store().query("SELECT doc_id, source FROM document")
                if r["source"] == src)


def test_a_redaction_during_a_build_saves_nothing_the_build_read_before_it(S, monkeypatch):  # noqa: F811
    _two(S)
    _index(S)
    b_id = _docid(S, "b.md")
    touching_b = {ln["id"] for ln in B.collect(S)["lines"] if b_id in ln["doc_ids"]}
    assert touching_b
    s = S._store()
    import os
    for name in (B.SEEN, V.NAME):            # start clean: the very first build
        p = derived._path(s, name)
        if os.path.exists(p):
            os.remove(p)
    saves = []
    real_save = derived.save

    def spy(store, name, sig, obj):
        if name in (B.SEEN, V.NAME):
            saves.append((name, json.dumps(obj)))
        return real_save(store, name, sig, obj)
    monkeypatch.setattr(derived, "save", spy)
    real = B._lines
    done = []

    def redact_midway(*a, **k):
        out = real(*a, **k)
        if not done:                         # the lines are read; now the redaction lands
            done.append(1)
            S.redact(b_id)
        return out
    monkeypatch.setattr(B, "_lines", redact_midway)
    view = V.build_now(S)
    assert done and view is not None
    for name, text in saves:
        assert "41.0M" not in text and "b.md" not in text, name
        if name == B.SEEN:
            seen = json.loads(text)
            assert not [k for k in touching_b if k in seen and not seen[k].get("gone")], seen
    on_disk = open(derived._path(s, V.NAME)).read()
    assert "41.0M" not in on_disk and "b.md" not in on_disk
    V.join(S)


def test_the_saver_refuses_a_view_read_before_a_bump(S, monkeypatch):  # noqa: F811
    """Even a view that finished reading cleanly is not saved once the epoch moved before the
    save: the build reads again."""
    _two(S)
    _index(S)
    s = S._store()
    real = B.collect
    calls = []

    def collect_then_bump(S_):
        v = real(S_)
        calls.append(v.get("epoch"))
        if len(calls) == 1:
            V.bump(s)
        return v
    monkeypatch.setattr(B, "collect", collect_then_bump)
    V.build_now(S)
    assert len(calls) == 2 and calls[1] == calls[0] + 1
    assert V.saved(S)["epoch"] == calls[1]
    V.join(S)
