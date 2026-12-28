"""cg286 item 2 - nothing serves an Overview base of an older version: the session-start text leaves its lines out, and an
AI app's read of an out-of-date Overview starts the one background rebuild and answers "being rebuilt". Invented names."""
import json

from canongraph import derived
from canongraph.overview import factsheet as F, view as V
from tests.test_cg167_overview import S, _on  # noqa: F401
from tests.test_cg174_overview_routes import _built, fake  # noqa: F401
from tests.test_cg199_overview_tool import manage  # noqa: F401


def _old_text(S):  # noqa: F811
    s = F.store_of(S)
    p = V._text_path(s)
    import os
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w", encoding="utf-8").write("Overview of the project 'x':\n- Net sales: share table 100 (Old report, p.1)")
    return os.path.dirname(os.path.dirname(p))


def test_the_session_start_text_of_an_older_base_is_left_out(S, fake):  # noqa: F811
    _built(S, fake)
    s = F.store_of(S)
    data_dir = _old_text(S)                                  # written by a build of an older version: no version mark
    assert V.read_text(data_dir) == ""
    V.refresh_text(S)                                        # a build of this version writes its mark
    assert "Overview of the project" in V.read_text(data_dir) and "share table" not in V.read_text(data_dir)
    assert s is not None


def test_an_ai_app_reading_an_out_of_date_base_starts_the_rebuild_and_is_told(S, fake, monkeypatch):  # noqa: F811
    _built(S, fake)
    s = F.store_of(S)
    s.__dict__.pop("_overview_base", None)
    real = derived.load
    monkeypatch.setattr(derived, "load", lambda st, name, default=None: {"v": 4, "state": "ready", "sec": {}} if name == V.NAME else real(st, name, default))
    started, built = [], []
    monkeypatch.setattr(V, "schedule", lambda *a, **k: started.append(k.get("now")) or True)
    monkeypatch.setattr(V, "build_now", lambda *a, **k: built.append(1))
    monkeypatch.setattr(derived, "load_any", lambda st, name: ((0,), {"v": 4}) if name == V.NAME else None)
    txt = manage(S, "overview")
    assert "being rebuilt" in txt and "ask again shortly" in txt
    assert started == [True] and built == []                # the one background job; nothing built on the call
    st = json.loads(manage(S, "overview", {"format": "json"}))
    assert st.get("rebuilding") is True


def test_a_project_never_built_still_asks_for_nothing_on_an_ai_read(S, monkeypatch):  # noqa: F811
    _on(S)
    S.ingest_document("Larch note.md", "# Larch\n\nSome text about Larch.", source="Larch note.md")
    started = []
    monkeypatch.setattr(V, "schedule", lambda *a, **k: started.append(1) or True)
    txt = manage(S, "overview")
    assert "being rebuilt" not in txt and started == []
