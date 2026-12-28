"""The lexical keyword index (#12) is maintained through the SAME projection path as the graph
chunks (respecting #9 incremental projection): it updates on document ingest, stays untouched by
entity/relationship-only ingests, and is rebuilt (self-healing) on a full rebuild. Driven on the
embedded backend (SQLite log + SqliteGraphStore) with a fake embedder so it stays fast and offline."""

import shutil
import tempfile

import pytest

from canongraph.topology import load_topology
from canongraph.project import Projector
from canongraph.backends.sqlite_log_store import SqliteLogStore
from canongraph.backends.sqlite_graph_store import SqliteGraphStore


class _FakeEmbedder:
    """Deterministic, offline stand-in — the keyword index doesn't use embeddings, but the graph
    chunk projection needs an embedder with a dim + embed()."""
    dim = 8

    def embed(self, texts):
        return [[float((len(t) % 5) + 1)] * self.dim for t in texts]

    def identity(self):
        return {"provider": "fake", "model": "f", "version": "", "dim": self.dim, "normalize": False}

    def identity_string(self):
        return "fake:f::8"


@pytest.fixture()
def wired(tmp_path):
    t = load_topology("topologies/buyout-pe.yaml")
    log = SqliteLogStore(str(tmp_path / "log.sqlite"), resolution=t.resolution_map(),
                         entity_types=[e.key for e in t.entities],
                         relationships={r.key: (r.from_, r.to) for r in t.relationships})
    log.init_schema()
    d = tempfile.mkdtemp()
    graph = SqliteGraphStore(t, log, f"{d}/chunk_vec.sqlite")
    proj = Projector(log, graph, t, embedder=_FakeEmbedder())
    yield log, graph, proj
    graph.close(); log.close()
    shutil.rmtree(d, ignore_errors=True)


def _ingest_doc(log, proj, doc_id, text):
    with log.write_lock():
        log.append_events([{"kind": "document", "payload": {
            "doc_id": doc_id, "text": text, "source": doc_id, "links": []}}])
        log.apply_incremental()
        proj.project()


def _ingest_entity(log, proj, name):
    with log.write_lock():
        log.append_events([{"kind": "entity", "entity_type": "company", "entity_key": name,
                            "payload": {"properties": {"name": name}}}])
        log.apply_incremental()
        proj.project()


def test_keyword_index_updates_on_document_ingest(wired):
    log, graph, proj = wired
    _ingest_doc(log, proj, "bluefin", "Project Bluefin migrates the legacy billing platform.")
    hits = log.keyword_search("Bluefin", 5)
    assert hits and hits[0]["doc_id"] == "bluefin"


def test_incremental_ingest_keeps_prior_docs_indexed(wired):
    log, graph, proj = wired
    _ingest_doc(log, proj, "bluefin", "Project Bluefin migrates the legacy billing platform.")
    _ingest_doc(log, proj, "espresso", "Espresso is a concentrated coffee under high pressure.")
    # Both docs remain searchable after the second (incremental) ingest.
    assert log.keyword_search("Bluefin", 5)[0]["doc_id"] == "bluefin"
    assert log.keyword_search("espresso", 5)[0]["doc_id"] == "espresso"


def test_entity_only_ingest_leaves_keyword_index_intact(wired):
    log, graph, proj = wired
    _ingest_doc(log, proj, "bluefin", "Project Bluefin migrates the legacy billing platform.")
    _ingest_entity(log, proj, "Acme Corporation")  # no document in this batch
    assert log.keyword_search("Bluefin", 5)[0]["doc_id"] == "bluefin"


def test_full_rebuild_after_redact_drops_doc_from_keyword_index(wired):
    log, graph, proj = wired
    _ingest_doc(log, proj, "bluefin", "Project Bluefin migrates the legacy billing platform.")
    _ingest_doc(log, proj, "espresso", "Espresso is a concentrated coffee under high pressure.")
    with log.write_lock():
        log.redact_document("bluefin")
        proj.rebuild_from_log()
    assert log.keyword_search("Bluefin", 5) == []          # redacted doc gone
    assert log.keyword_search("espresso", 5)[0]["doc_id"] == "espresso"  # survivor intact
