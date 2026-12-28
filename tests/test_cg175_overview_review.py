"""cg175 — independent review of the Overview wiring: each test fails without its fix. Invented
names only."""
import os

from starlette.testclient import TestClient

from canongraph.overview import text as TX, view as V
from tests.test_cg167_overview import S, _on  # noqa: F401
from tests.test_cg174_overview_routes import _built, fake  # noqa: F401


def _client(S):  # noqa: F811
    return TestClient(S.build_rest_app())


def _dir(S):  # noqa: F811
    return os.path.dirname(os.path.abspath(S._store().db_path))


def test_a_project_with_no_key_document_is_not_rebuilt_on_every_read(S):  # noqa: F811
    # documents, but none long enough or named like a key document: the build saves `empty`.
    # The page polls every 5 s while it is told `building`; each read must not start a build.
    _on(S)
    S.ingest_document("Larch canteen menu.md", "# Canteen\n\nSoup on Mondays.", source="Larch canteen menu.md")
    c = _client(S)
    c.get("/v1/overview")
    V.join(S)
    base = V.saved(S)
    assert base is not None and base["state"] == "empty"
    st = V._sched(S._store())
    n0 = st.builds
    for _ in range(3):
        ov = c.get("/v1/overview").json()
        V.join(S)
    assert st.builds == n0, "a read started a build of a project with nothing to read"
    assert ov["header"]["state"] != "building" and not ov.get("updating")


def test_a_redaction_while_the_text_is_rewritten_leaves_no_text(S, fake, monkeypatch):  # noqa: F811
    # refresh_text read the saved base, then a redaction dropped base and text; the text made
    # from the base read before it must not be written back.
    _built(S, fake)
    d = _dir(S)
    assert V.read_text(d)
    orig = TX.session_text

    def redacted_meanwhile(ov, *a, **k):
        out = orig(ov, *a, **k)
        V.forget(S)                       # what `_redact_document` does for the Overview
        return out
    monkeypatch.setattr(TX, "session_text", redacted_meanwhile)
    V.refresh_text(S)
    assert V.read_text(d) == "", "the text of a redacted document was written back"


def test_a_failing_build_is_not_retried_on_every_read(S, monkeypatch):  # noqa: F811
    # a build that raises (after it may have sent calls it never recorded) must wait before it is
    # tried again; the page reads every 5 s while it is told `building`
    from canongraph.overview import build as BD
    _on(S)
    S.ingest_document("Larch information memorandum.md", "# Larch\n\n" + "Revenue grew. " * 60,
                      source="Larch information memorandum.md")
    n = {"collect": 0}

    def boom(*a, **k):
        n["collect"] += 1
        raise RuntimeError("a bug in the build")
    monkeypatch.setattr(BD, "collect", boom)
    c = _client(S)
    for _ in range(4):
        assert c.get("/v1/overview").json()["header"]["state"] == "building"
        V.join(S)
    assert n["collect"] == 1, "a failing build was retried on every read"


def test_a_cli_redaction_during_a_build_saves_nothing(S, fake, monkeypatch):  # noqa: F811
    # `canongraph redact` is another process: it removes the saved files and leaves the forget
    # marker. A build that read the project before it must not save what it read.
    from canongraph import forgetting
    from canongraph.overview import build as BD
    _built(S, fake)
    d = _dir(S)
    orig = BD.collect

    def collect_then_cli_redaction(*a, **k):
        out = orig(*a, **k)
        forgetting.forget_from_another_process(d)
        return out
    monkeypatch.setattr(BD, "collect", collect_then_cli_redaction)
    assert V.build_now(S) is None
    assert not os.path.exists(os.path.join(d, "derived", "overview.json"))
    assert V.saved(S) is None and V.read_text(d) == ""


def test_the_session_text_is_never_longer_than_its_cap(monkeypatch):
    # two lines that fill the cap exactly, then one more: the "…" must not push it past the cap
    monkeypatch.setattr(TX, "lines", lambda ov: ["a" * 9, "b" * 9, "c" * 9])
    out = TX.session_text({}, cap=20)
    assert len(out) <= 20, (len(out), out)
    assert out.endswith("…") and "c" not in out


def test_your_decisions_does_not_show_a_redacted_documents_value(S):  # noqa: F811
    # the Overview's "Your decisions" lists the person's settled disagreements with the value
    # they kept. The decision event outlives a redaction (it holds a source's reliability); the
    # value it quotes from the removed document must not be shown.
    from canongraph.overview import build as BD
    S.ingest_document("Larch budget.md", "# Budget\n\nRevenue EUR 41.7m in FY2025.", source="Larch budget.md")
    S.ingest_document("Larch plan.md", "# Plan\n\nRevenue EUR 39.0m in FY2025.", source="Larch plan.md")
    s = S._store()
    ids = {r["source"]: r["doc_id"] for r in s.query("SELECT doc_id, source FROM document")}
    a, b = ids["Larch budget.md"], ids["Larch plan.md"]
    with s.write_lock():
        s.append_events([{"kind": "conflict_resolved", "actor": "person", "payload": {
            "conflict_id": "c1", "resolution": "pick", "pick": 0, "actor": "person",
            "at": "2026-12-01T10:00:00+00:00", "aspect": "revenue", "verdict": "conflict",
            "entity_id": "e1",
            "sides": [{"doc_ids": [a], "claim_id": "x1", "value": "EUR 41.7m"},
                      {"doc_ids": [b], "claim_id": "x2", "value": "EUR 39.0m"}]}}])
    assert [d["answer"] for d in BD.decisions(s)] == ["EUR 41.7m"]
    S._redact_document(a)
    assert "41.7" not in str(BD.decisions(S._store()))
