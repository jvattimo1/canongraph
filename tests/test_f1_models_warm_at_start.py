"""The connector runs one throwaway search behind the protocol, so the first question is not the first search."""


def test_warm_up_searches_once_when_a_project_is_open_and_never_raises(monkeypatch):
    from canongraph import server
    seen = []
    monkeypatch.setattr(server, "_STARTUP_THREAD", None)
    monkeypatch.setattr(server, "_BACKEND", None)
    monkeypatch.setattr(server, "search", lambda q, **kw: seen.append(q) or {"passages": []})
    server._start_model_warmup().join(10)
    assert seen == []                                   # nothing open: it opens nothing

    class Store:
        pass
    monkeypatch.setattr(server, "_BACKEND", (Store(), None))
    monkeypatch.setattr(server, "_store", lambda: Store())
    server._start_model_warmup().join(10)
    assert seen == ["warm up"]

    def boom(q, **kw):
        raise RuntimeError("no model here")
    monkeypatch.setattr(server, "search", boom)
    t = server._start_model_warmup()
    t.join(10)
    assert not t.is_alive()
