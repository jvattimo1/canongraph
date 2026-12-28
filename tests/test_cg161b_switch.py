"""cg161b — a briefing build that outlives a project switch writes nothing into the new
project. Invented names only (projects "Larch" and "Birch")."""
import os

from tests.test_cg161_briefing import S, _two, _index  # noqa: F401
from canongraph.briefing import build as B
from canongraph import derived


def test_a_build_overtaken_by_a_project_switch_leaves_the_new_project_alone(S, monkeypatch):  # noqa: F811
    from canongraph import profile as P
    _two(S)
    _index(S)
    P.create_profile("birch", topology_src="canongraph/topologies/universal.yaml")
    real = B._lines

    def switch_midway(*a, **k):
        out = real(*a, **k)
        P.set_active_profile("birch")
        S._reset_backend()
        return out
    monkeypatch.setattr(B, "_lines", switch_midway)
    B.collect(S)
    assert not os.path.exists(derived._path(S._store(), B.SEEN))
