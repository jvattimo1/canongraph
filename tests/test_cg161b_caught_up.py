"""cg161b — "I'm caught up" on a view settles everything it showed, imports that arrived after
the conflicts index it read included. Invented names only (project "Larch")."""
import time
from datetime import timedelta

from tests.test_cg161_briefing import S, _two, _index  # noqa: F401
from canongraph.briefing import build as B, marker as M


def test_collect_dates_the_view_no_earlier_than_its_newest_import(S, monkeypatch):  # noqa: F811
    _two(S)
    _index(S)
    later_at = M.now_utc() + timedelta(minutes=30)
    time.sleep(1.2)                                     # the log dates arrivals to the second
    S.ingest_document("e.md", "# Larch Holdings staff note\n\nLarch Holdings has 9 offices.",
                      source="e.md")
    v = B.collect(S)
    last = max(M.parse(i["last"]) for i in v["imports"])
    assert M.parse(v["as_of"]) >= last
    M.caught_up(S, v["as_of"], {})
    b = B.present(v, M.fold(S._store()), set(), later_at)
    assert not b["arrived"] and not b["disagrees"]
