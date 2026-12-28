"""cg292: the calls tests read memory pressure from a fixed "ok", not from this Mac. The catch-up pauses
under pressure (`sysmem.pressure`), so a test of the catch-up failed whenever the machine running it
was short of memory. Import `calm_memory` into a test file (it is autouse there); a test ABOUT pressure
sets its own reading (`monkeypatch.setattr(sysmem, "pressure", ...)`), which wins inside that test."""
import pytest


@pytest.fixture(autouse=True)
def calm_memory(monkeypatch):
    from canongraph import sysmem
    monkeypatch.setattr(sysmem, "pressure", lambda *a, **k: "ok")
    yield
