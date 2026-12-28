"""cg161b — nothing a redacted document said survives in the Briefing (served or saved).
Invented names only (project "Larch")."""
import json
import os

from tests.test_cg161_briefing import S, _two, _index  # noqa: F401
from canongraph.briefing import build as B, view as V
from canongraph import derived


def _docid(S, src):
    return next(r["doc_id"] for r in S._store().query("SELECT doc_id, source FROM document")
                if r["source"] == src)


def test_a_redacted_document_leaves_the_briefing(S):  # noqa: F811
    _two(S)
    _index(S)
    V.build_now(S)
    assert "41.0M" in json.dumps(V.read(S))
    S.redact(_docid(S, "b.md"))
    s = S._store()
    p = derived._path(s, "briefing")
    assert not os.path.exists(p) or "41.0M" not in open(p).read()
    body = json.dumps(V.read(S))
    V.join(S)
    assert "41.0M" not in body and "b.md" not in body
    V.build_now(S)                      # the conflicts index on hand still predates the redaction
    body = json.dumps(V.read(S))
    assert "41.0M" not in body and "b.md" not in body
    assert "41.0M" not in open(p).read() and "b.md" not in open(p).read()


def test_a_saved_view_from_before_a_redaction_is_filtered_at_read_time():
    view = {"lines": [{"id": "cq:1", "doc_ids": ["d1", "d2"]}, {"id": "cq:2", "doc_ids": ["d1"]}],
            "imports": [{"id": "imp:1", "count": 1, "from": "Larch secret.pdf", "doc_ids": ["d2"]},
                        {"id": "imp:2", "count": 2, "from": "Larch plan.pdf", "doc_ids": ["d1", "d2"]},
                        {"id": "imp:3", "count": 2, "from": "folder 8.3", "doc_ids": ["d1", "d3"]}]}
    out = B.only_live(view, {"d1", "d3"})
    assert [x["id"] for x in out["lines"]] == ["cq:2"]
    assert [(i["id"], i["count"], i["from"]) for i in out["imports"]] == [
        ("imp:2", 1, "files you added"), ("imp:3", 2, "folder 8.3")]
    assert B.only_live(view, {"d1", "d2", "d3"}) is view
