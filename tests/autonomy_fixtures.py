"""Shared fixtures for the earned-autonomy tests (canongraph/autonomy): a tech-diligence memory,
inline extraction, and a fake GLiNER2 that finds exactly the names/roles it is told to — what is
under test is the policy, not the model."""
import pytest

from canongraph import server as S
from canongraph import spotter as SP

PEOPLE = ["Daniel Ferreira", "Samuel Ortega", "Maya Okonkwo", "Priya Venkataraman",
          "Tom Albrecht", "Rachel Kim", "Elena Brandt"]
ORGS = ["Harbor Analytics", "Cortland Freight", "Meridian Freight", "Kestrel Growth Partners",
        "Northbeam Ventures"]
ROLES = ["Chief Financial Officer", "Chief Operating Officer", "Chief Executive Officer",
         "Chief Technology Officer"]


def _span(text, surface, conf=0.99):
    i = text.index(surface)
    return {"text": surface, "start": i, "end": i + len(surface), "confidence": conf}


class FakeModel:
    """Types every known name it finds (confidence `conf`); the property pass attaches every role
    phrase found; `rels` is a list of (rel_key, head, tail) to report when both are present."""
    conf = 0.99
    rels = []

    def create_schema(self):
        return self

    def __getattr__(self, name):
        return lambda *a, **k: self

    def extract(self, text, schema, **kw):
        ents = {"person": [_span(text, p, self.conf) for p in PEOPLE if p in text],
                "organization": [_span(text, o, self.conf) for o in ORGS if o in text]}
        roles = [{"role": _span(text, r, self.conf)} for r in ROLES if r in text]
        rels = {}
        for rk, h, t in self.rels:
            if h in text and t in text:
                rels.setdefault(rk, []).append({"head": _span(text, h, self.conf),
                                                "tail": _span(text, t, self.conf)})
        return {"entities": ents, "relation_extraction": rels, "person": roles}


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_AUTO_ACCEPT_MIN", "CG_AUTH_TOKEN", "CG_TOKENS", "CG_AUTONOMY",
              "CG_AUTONOMY_BAR", "CG_AUTONOMY_MIN_N", "CG_AUTONOMY_Z", "CG_AUTONOMY_ON_MIN",
              "CG_SPOTTER_ACCEPT_MIN", "CG_CONDUCTOR"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "on")
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    # Round 3: with no local model the tentative tier defaults OFF. These tests exercise it, so
    # they turn it on explicitly (the operator switch); the default itself is tested in
    # tests/test_autonomy_round3.py with this variable removed.
    monkeypatch.setenv("CG_AUTONOMY_TENTATIVE", "on")
    SP._reset_for_tests()
    FakeModel.conf, FakeModel.rels = 0.99, []
    monkeypatch.setattr(SP, "model", lambda: FakeModel())
    from canongraph import profile as P
    P.create_profile("auto", topology_src="topologies/tech-diligence.yaml")
    P.set_active_profile("auto")
    S._reset_backend()
    yield S
    S._reset_backend()
    SP._reset_for_tests()


def proposals(S, status=None):
    return S.list_proposals(status, None, 1000)["proposals"]


def find(S, name, prop=None, status=None):
    """The proposals about entity `name` (optionally carrying property `prop`)."""
    out = []
    for p in proposals(S, status):
        c = p["change"]
        if c.get("kind") == "entity" and c.get("entity_key") == name and (
                prop is None or prop in (c.get("properties") or {})):
            out.append(p)
    return out
