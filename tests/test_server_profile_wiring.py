import os
import pytest


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    S._reset_backend()
    yield tmp_path / "cg"
    S._reset_backend()


def test_server_serves_active_profile(home):
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("work"); P.set_active_profile("work")
    S._reset_backend()
    log, graph = S._backend()
    # the embedded store must live under the resolved profile dir, not ~/.canongraph/default
    assert os.path.exists(os.path.join(P.profile_dir("work"), "log.sqlite"))
    log.close(); graph.close(); S._reset_backend()


def test_server_conflict_fails_closed(home, monkeypatch):
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("default")
    monkeypatch.setenv("CG_BACKEND", "server")
    S._reset_backend()
    with pytest.raises(P.ProfileConflict):
        S._backend()
    S._reset_backend()
