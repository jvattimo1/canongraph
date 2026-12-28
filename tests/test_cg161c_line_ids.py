"""cg161c — Later and client questions act only on a line the current briefing has (or its
Earlier); any other id is a 404 and appends nothing. Invented names only (project "Larch")."""
import pytest

from tests.test_cg161_briefing import S, _two, _index  # noqa: F401
from tests.test_cg161_briefing_routes import _client
from canongraph.briefing import marker as M, view as V


def _n(s):
    return len(s.query("SELECT event_id FROM event_log WHERE kind='briefing_action'"))


def test_an_unknown_line_id_is_refused_and_appends_nothing(S):  # noqa: F811
    _two(S)
    _index(S)
    s = S._store()
    with pytest.raises(LookupError):
        M.later(S, "cq:nothing-yet")            # no saved view at all
    V.build_now(S)
    n = _n(s)
    for fn in (M.later, M.client_question):
        with pytest.raises(LookupError):
            fn(S, "cq:not-a-line")
    assert _n(s) == n
    c = _client(S)
    for p in ("/v1/briefing/later", "/v1/briefing/client-questions"):
        assert c.post(p, json={"line_id": "cq:not-a-line"}).status_code == 404, p
        assert c.post(p, json={"line_id": "cq:" + "x" * 500}).status_code == 400, p
    assert _n(s) == n
    real = V.saved(S)["lines"][0]["id"]
    assert c.post("/v1/briefing/later", json={"line_id": real}).status_code == 200
    V.join(S)


def test_a_line_folded_into_earlier_is_still_known(S):  # noqa: F811
    _two(S)
    _index(S)
    V.build_now(S)
    M.caught_up(S, M.iso(M.now_utc()), {"arrived": [], "disagrees": ["cq:folded-earlier"]})
    assert M.client_question(S, "cq:folded-earlier")["count"] == 1
    V.join(S)
