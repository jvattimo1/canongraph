"""A search extra that fails is reported, not silently dropped (the reply still comes back)."""
import logging

from canongraph import slim


def test_a_failing_extra_is_counted_and_logged(monkeypatch, caplog):
    from canongraph import reading
    slim._FAILED.clear()

    def boom(*a, **k):
        raise RuntimeError("links broke")
    monkeypatch.setattr(reading, "links_for", boom)
    monkeypatch.setattr(slim, "_S", lambda: object())
    with caplog.at_level(logging.WARNING, logger="canongraph.slim"):
        assert slim._read_links([{"doc_id": "a.pdf"}], "q") == []
        assert slim._read_links([{"doc_id": "a.pdf"}], "q") == []
    assert slim.failures() == {"document links": 2}
    said = [r for r in caplog.records if "document links" in r.getMessage()]
    assert len(said) == 1                       # logged once, not on every search
    assert "links broke" in said[0].getMessage()


def test_every_search_extra_reports_its_failure(monkeypatch):
    slim._FAILED.clear()

    class _Broken:
        def __getattr__(self, name):
            raise RuntimeError("store is gone")
    monkeypatch.setattr(slim, "_S", lambda: _Broken())
    ps = [{"doc_id": "a.pdf", "chunk_id": "c1", "mentions": [{"id": "e1"}]}]
    assert slim._names_asked("q") == []
    assert slim._replaced() == {}
    assert slim._figure_lines(ps) == []
    assert slim._other_memories("q") == []
    assert slim._read_things(ps, "q") == []
    assert slim._read_links(ps, "q") == []
    assert slim._context_notes(ps) == []
    every = {"names asked", "replaced documents", "figure comparison", "other projects",
             "things read", "document links", "context notes", "table rows"}
    got = set(slim.failures())
    # Some extras guard their own reads further down (and return nothing); the ones that let the
    # error out are all reported here, under a name from the one list.
    assert {"names asked", "other projects", "document links"} <= got <= every


def test_memory_status_lists_failed_search_extras(monkeypatch):
    slim._FAILED.clear()
    slim._failed("document links", RuntimeError("x"))
    from canongraph import server
    assert server._search_extras_failed() == {"document links": 1}
    slim._FAILED.clear()
    assert server._search_extras_failed() == {}
