import pytest
from canongraph.backends.factory import make_backend

def test_server_backend_is_an_explicit_error(monkeypatch):
    monkeypatch.setenv("CG_BACKEND", "server")
    from canongraph.topology import load_topology
    t = load_topology("topologies/buyout-pe.yaml")
    with pytest.raises(ValueError, match="server backend was removed"):
        make_backend(t)

def test_unknown_backend_is_rejected():
    from canongraph.topology import load_topology
    t = load_topology("topologies/buyout-pe.yaml")
    with pytest.raises(ValueError, match="CG_BACKEND"):
        make_backend(t, backend="nonsense")

def test_make_backend_explicit_data_dir(tmp_path):
    from canongraph.backends.factory import make_backend
    from canongraph.topology import load_topology
    t = load_topology("topologies/buyout-pe.yaml")
    d = tmp_path / "explicit"
    log, graph = make_backend(t, backend="embedded", data_dir=str(d))
    assert (d / "log.sqlite").exists()          # used the explicit dir, not ~/.canongraph
    log.close(); graph.close()
