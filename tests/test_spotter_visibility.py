"""The spotter must say what it did — and a failed load must not disable it for the process.

The shipped app extracted nothing for weeks while every ingest reported success. Two things made
that invisible: `_spotter_pass` returned None from several exits (so "ran and found nothing" and
"never ran" looked identical), and `spotter.model()` cached a load failure for the life of the
process, so one transient failure turned every later ingest into a silent 0-second no-op.
"""
import pytest

from canongraph import server as S
from canongraph import spotter as SP


@pytest.fixture(autouse=True)
def _clean():
    SP._reset_for_tests()
    yield
    SP._reset_for_tests()


@pytest.fixture()
def memory(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "on")
    # These tests are about what the PASS reports, not when it runs: inline mode runs it inside the
    # ingest call (the background worker's scheduling is tests/test_extraction_jobs.py's subject).
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    from canongraph import profile as P
    P.create_profile("spot", topology_src="topologies/personal.yaml")
    P.set_active_profile("spot")
    S._reset_backend()
    yield S
    S._reset_backend()


# ── model loading ─────────────────────────────────────────────────────────────────────────────

def test_a_failed_load_is_retried_rather_than_cached_forever(monkeypatch):
    """DELIBERATE-BREAK (applied, failed, restored): returning None whenever `_MODEL is _MISSING`
    with no retry window — the old behaviour — fails the second assertion."""
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise OSError("weights not found")
        return "MODEL"

    monkeypatch.setattr(SP, "_load", flaky)
    monkeypatch.setattr(SP, "available", lambda: True)
    monkeypatch.setenv("CG_SPOTTER_RETRY_S", "0")
    assert SP.model() is None
    assert SP.model() == "MODEL", "one failed load disabled extraction for the whole process"


def test_a_failed_load_names_its_cause_without_a_debug_flag(monkeypatch):
    monkeypatch.delenv("CG_DEBUG", raising=False)

    def boom():
        raise ImportError("transformers>=5 is not supported")

    monkeypatch.setattr(SP, "_load", boom)
    monkeypatch.setattr(SP, "available", lambda: True)
    monkeypatch.setenv("CG_SPOTTER_RETRY_S", "3600")
    assert SP.model() is None
    st = SP.status()
    assert st["loaded"] is False
    assert "ImportError" in st["last_error"] and "transformers" in st["last_error"]


def test_inside_the_retry_window_it_does_not_hammer_the_loader(monkeypatch):
    calls = []

    def boom():
        calls.append(1)
        raise OSError("nope")

    monkeypatch.setattr(SP, "_load", boom)
    monkeypatch.setattr(SP, "available", lambda: True)
    monkeypatch.setenv("CG_SPOTTER_RETRY_S", "3600")
    SP.model(); SP.model(); SP.model()
    assert len(calls) == 1


# ── the pass reports what happened ────────────────────────────────────────────────────────────

def test_ingest_says_why_the_spotter_did_not_run(memory, monkeypatch):
    """DELIBERATE-BREAK (applied, failed, restored): restoring `return None` on the model-missing
    exit drops `spotted` from the response and fails this."""
    monkeypatch.setattr(SP, "model", lambda: None)
    out = memory.ingest_document("a.md", "Dana Reyes works at Ridgeline Analytics.", source="a.md")
    assert out["spotted"]["ran"] is False
    assert "model" in out["spotted"]["reason"]


class _Fake:
    def __init__(self, raw):
        self.raw = raw

    def create_schema(self):
        return self

    def __getattr__(self, name):          # schema-builder chain: .entities(...).relations(...)
        return lambda *a, **k: self

    def extract(self, text, schema, **kw):
        return self.raw


def test_a_run_that_finds_nothing_says_so(memory, monkeypatch):
    monkeypatch.setattr(SP, "model", lambda: _Fake({"entities": {}}))
    out = memory.ingest_document("a.md", "nothing to see here.", source="a.md")
    sp = out["spotted"]
    assert sp["ran"] is True and sp["chunks"] == 1 and sp["proposals"] == 0


def test_findings_that_fail_to_propose_are_counted_and_named(memory, monkeypatch):
    """A finding `propose` rejects used to vanish through a bare `continue`."""
    text = "Dana Reyes works at Ridgeline Analytics."
    i = text.index("Dana Reyes")
    raw = {"entities": {"person": [{"text": "Dana Reyes", "start": i, "end": i + 10,
                                    "confidence": 0.99}]}}
    monkeypatch.setattr(SP, "model", lambda: _Fake(raw))

    def refuse(*a, **k):
        raise ValueError("endpoint type not declared")

    # The extraction worker proposes through `_propose_batch`, whose per-finding step is
    # `_prepare_proposal` (Phase 3a) — a finding refused there must still be counted and named.
    monkeypatch.setattr(S, "_prepare_proposal", refuse)
    out = memory.ingest_document("a.md", text, source="a.md")
    sp = out["spotted"]
    assert sp["ran"] is True and sp["failed"] >= 1
    assert "endpoint type not declared" in sp["first_error"]


def test_ingest_file_forwards_the_spotter_report(memory, monkeypatch, tmp_path):
    """`ingest_file` — the desktop app's only ingest path — dropped `spotted` on the floor."""
    monkeypatch.setattr(SP, "model", lambda: None)
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    f = tmp_path / "note.txt"
    f.write_text("Dana Reyes works at Ridgeline Analytics.")
    out = memory.ingest_file(str(f))
    assert out.get("spotted", {}).get("ran") is False
