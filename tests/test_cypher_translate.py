"""Existing memories keep their named queries after Kùzu's removal.

Every memory a user already made carries its own `topology.yaml`, written with `cypher:` queries.
The embedded backend no longer runs Cypher, so those queries are translated to the declarative form
at run time (canongraph/cypher_translate.py) — never by rewriting the user's file.

THE ORACLE: when Kùzu was removed, every BUNDLED query was rewritten by hand into the declarative
form. So for each bundled topology we have both the original Cypher (git history, pinned below as
fixtures) and a human-written twin. The translation of the Cypher must compile to the SAME SQL as
the twin. That is a much stronger check than "it parses".
"""
import subprocess
import pathlib

import pytest
import yaml

from canongraph import query_dsl
from canongraph.cypher_translate import translate
from canongraph.topology import load_topology

REPO = pathlib.Path(__file__).resolve().parent.parent
PRE_REWRITE = "7a757b0"   # last commit whose bundled topologies were written in Cypher
FILES = ["topologies/buyout-pe.yaml", "topologies/demo.yaml", "topologies/personal.yaml",
         "topologies/tech-diligence.yaml", "canongraph/default_topology.yaml"]


def _old_queries(path):
    try:
        raw = subprocess.run(["git", "show", f"{PRE_REWRITE}:{path}"], cwd=REPO, check=True,
                             capture_output=True, text=True).stdout
    except (subprocess.CalledProcessError, FileNotFoundError):
        pytest.skip("git history for the pre-rewrite topologies is not available")
    return {q["id"]: q["cypher"] for q in (yaml.safe_load(raw).get("queries") or [])
            if q.get("cypher")}


def _sql(spec, topo):
    return query_dsl.compile_sql(query_dsl.parse(spec, topo), topo,
                                 {p: "x" for p in spec.get("params") or []})


CASES = []
for _f in FILES:
    CASES.append(_f)


@pytest.mark.parametrize("path", CASES)
def test_every_bundled_cypher_query_translates_to_its_hand_written_twin(path):
    """DELIBERATE-BREAK (applied, failed, restored): flipping `<-` to dir "out" in `_chain`
    makes the reversed-arrow queries compile to a different join (buyout-pe fails)."""
    topo = load_topology(str(REPO / path))
    twins = {q.id: query_dsl.query_spec(q) for q in topo.queries}
    old = _old_queries(path)
    assert old, f"no pre-rewrite cypher found for {path}"
    for qid, cypher in old.items():
        spec = translate(cypher, topo)
        assert spec is not None, f"{path}:{qid} did not translate:\n{cypher}"
        assert _sql(spec, topo) == _sql(twins[qid], topo), f"{path}:{qid} means something else"


@pytest.mark.parametrize("cypher", [
    "MATCH (a:Person) OPTIONAL MATCH (a)-[:WORKS_ON]->(p:Project) RETURN a.name AS n",
    "MATCH (a:Person) WHERE a.name <> $x RETURN a.name AS n",
    "MATCH (a:Person) WITH a RETURN a.name AS n",
    "MATCH (a:Person {name: 'literal'}) RETURN a.name AS n",
    "MATCH (a:Nope) RETURN a.name AS n",
    "CREATE (a:Person {name: $n}) RETURN a.name AS n",
])
def test_outside_the_subset_is_refused_not_guessed(cypher):
    topo = load_topology(str(REPO / "topologies/personal.yaml"))
    assert translate(cypher, topo) is None


def test_the_null_inequality_and_or_operators_mean_what_cypher_meant(tmp_path):
    """`thin_findings` / `open_questions` in real memories use IS NULL, OR and <>. Checked by
    RUNNING them, with Cypher's null semantics: `status <> 'answered'` excludes a missing status.

    DELIBERATE-BREAK (applied, failed, restored): compiling `ne` as `(x IS NULL OR x <> ?)` returns
    the status-less finding and fails the `open` assertion."""
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    from canongraph.backends.sqlite_graph_store import SqliteGraphStore

    tp = tmp_path / "t.yaml"
    tp.write_text("vertical: t\nentities:\n  - key: finding\n    label: Finding\n"
                  "    properties: [name, recommendation, evidence, status]\n"
                  "    resolution_keys: [name]\nrelationships: []\n")
    topo = load_topology(str(tp))
    log = SqliteLogStore(str(tmp_path / "log.sqlite"), resolution=topo.resolution_map(),
                         entity_types=["finding"], relationships={},
                         entity_properties=topo.entity_property_map())
    log.init_schema()
    g = SqliteGraphStore(topo, log, str(tmp_path / "chunk_vec.sqlite"))
    fprops = ["status"]
    log.append_events([{"kind": "entity", "entity_type": "finding", "entity_key": r["name"],
                        "payload": {"properties": r}} for r in (
        dict(name="A", recommendation="fix", evidence="e", status="open"),
        dict(name="B", evidence="e", status="answered"),
        dict(name="C"))])
    log.apply_incremental()

    thin = translate("MATCH (f:Finding) WHERE f.recommendation IS NULL OR f.evidence IS NULL "
                     "RETURN f.name AS finding ORDER BY finding", topo)
    assert [r["finding"] for r in g.run_named_query(thin)] == ["B", "C"]
    if "status" in fprops:
        open_q = translate("MATCH (f:Finding) WHERE f.status <> 'answered' "
                           "RETURN f.name AS finding ORDER BY finding", topo)
        assert [r["finding"] for r in g.run_named_query(open_q)] == ["A"], "open"
