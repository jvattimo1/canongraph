"""`canongraph name-audit` (nice-names P4) — find what already displays as a machine id.

Read-only over the log store (like list/show/export — never opens the graph, coexists with a
live server). Flags entities whose DISPLAY name (the shared canongraph.display policy) is
id-like, and documents whose label (source / first text line) is — i.e. exactly what the P0
prettifier can't rescue and only a re-ingest with a human `name` (or a P1-style title) fixes.
"""
import contextlib
import io
import json
import os

import pytest

import canongraph.cli as C

TOPO_PATH = "topologies/buyout-pe.yaml"


def _run(argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = C.main(argv)
    return code, buf.getvalue()


@pytest.fixture()
def seeded(monkeypatch, tmp_path):
    """An isolated embedded profile seeded with one nicely-named and one slug-named company,
    a codename-keyed deal with no name, a human document, and a pre-P1 session document."""
    from canongraph import profile as P
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    from canongraph.topology import load_topology

    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    P.create_profile("me", topology_src=TOPO_PATH)
    t = load_topology(TOPO_PATH)
    log = SqliteLogStore(
        os.path.join(P.profile_dir("me"), "log.sqlite"),
        resolution=t.resolution_map(),
        entity_types=[e.key for e in t.entities],
        relationships={r.key: (r.from_, r.to) for r in t.relationships})
    log.init_schema()
    uuid = "550e8400-e29b-41d4-a716-446655440000"
    log.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "payload": {"properties": {"name": "Acme"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": "asd0fds-40yadshu",
         "payload": {"properties": {"name": "asd0fds-40yadshu"}}},
        {"kind": "entity", "entity_type": "deal", "entity_key": "x9k2mq7p",
         "payload": {"properties": {"codename": "x9k2mq7p"}}},
        {"kind": "document", "entity_type": None, "entity_key": None,
         "payload": {"doc_id": "doc-1", "source": "memo.txt",
                     "text": "Acme quarterly memo.", "links": []}},
        {"kind": "document", "entity_type": None, "entity_key": None,
         "payload": {"doc_id": f"session-{uuid}", "source": f"session:{uuid}",
                     "text": f"Session {uuid} (2026-07-16)\nDate: 2026-07-16\n", "links": []}},
    ])
    log.replay()
    log.close()
    return uuid


def test_name_audit_flags_idlike_and_spares_nice(seeded):
    code, out = _run(["--profile", "me", "name-audit"])
    assert code == 0
    assert "asd0fds-40yadshu" in out              # slug-named company flagged
    assert "x9k2mq7p" in out                      # nameless, id-like-codename deal flagged
    assert f"session-{seeded}" in out             # pre-P1 session document flagged
    assert "Acme" not in out.replace("Acme quarterly", "")   # nicely named company spared
    assert "memo.txt" not in out                  # human-labeled document spared
    assert "name" in out.lower()                  # remediation hint present


def test_name_audit_json(seeded):
    code, out = _run(["--profile", "me", "name-audit", "--json"])
    assert code == 0
    data = json.loads(out)
    ents = {e["display_name"] for e in data["entities"]}
    assert "asd0fds-40yadshu" in ents
    assert "x9k2mq7p" in ents
    assert all(e["entity_id"] and e["entity_type"] for e in data["entities"])
    assert [d["doc_id"] for d in data["documents"]] == [f"session-{seeded}"]


def test_name_audit_type_filter(seeded):
    code, out = _run(["--profile", "me", "name-audit", "--type", "deal", "--json"])
    assert code == 0
    data = json.loads(out)
    assert {e["entity_type"] for e in data["entities"]} == {"deal"}


def test_name_audit_clean_graph_says_so(monkeypatch, tmp_path):
    from canongraph import profile as P
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    P.create_profile("me", topology_src=TOPO_PATH)
    code, out = _run(["--profile", "me", "name-audit"])
    assert code == 0
    assert "plain-language" in out or "no id-like" in out
