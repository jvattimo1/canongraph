"""24 Dec 2026 - an AI session began with "Overview of the project ''"."""
from types import SimpleNamespace

from canongraph import profile as P
from canongraph.overview import build as B


def test_the_open_project_is_named_when_no_project_is_active(monkeypatch):
    monkeypatch.setattr(P, "read_active_profile", lambda: None)
    S = SimpleNamespace(_resolved=lambda: SimpleNamespace(name="Larch"))
    assert B._project_name(S) == "Larch"


def test_the_open_project_wins_over_another_active_one(monkeypatch):
    monkeypatch.setattr(P, "read_active_profile", lambda: "Alder")
    S = SimpleNamespace(_resolved=lambda: SimpleNamespace(name="Larch"))
    assert B._project_name(S) == "Larch"
    assert B._project_name(SimpleNamespace()) == "Alder"      # nothing open: as before
