"""cg241 - the synthetic project can be made in the REAL shape (observations in the hundreds of
thousands, one table row over a hundred MB at scale 1.0, little text); every name invented."""
import importlib.util
import os
import sqlite3

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="module")
def real_project(tmp_path_factory):
    out = str(tmp_path_factory.mktemp("real"))
    saved = dict(os.environ)           # the generator sets CANONGRAPH_* and more: put them back
    spec = importlib.util.spec_from_file_location(
        "make_project_cg241", os.path.join(ROOT, "scripts", "eval", "memory", "make_project.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    counts = mod.build(out, scale=0.02, seed=241, log=lambda *a, **k: None, shape="real")
    db = sqlite3.connect(os.path.join(out, "home", "synth", "log.sqlite"))
    try:
        yield counts, db
    finally:
        db.close()
        os.environ.clear()
        os.environ.update(saved)
        try:
            from canongraph import server as S
            S._reset_backend()
        except Exception:  # noqa: BLE001
            pass


def _n(db, kind):
    return db.execute("SELECT COUNT(*), COALESCE(SUM(LENGTH(payload)),0), COALESCE(MAX(LENGTH(payload)),0) "
                      "FROM event_log WHERE kind=?", (kind,)).fetchone()


def test_the_real_shape_has_observations_cards_and_trust(real_project):
    counts, db = real_project
    assert counts["observations"] == _n(db, "observation")[0] == int(635359 * 0.02)
    assert _n(db, "reading_card")[0] >= 25
    assert _n(db, "trust_upgraded")[0] > 0


def test_the_observations_have_the_real_keys_and_a_long_tail(real_project):
    _c, db = real_project
    keys = {k for (k,) in db.execute(
        "SELECT DISTINCT je.key FROM (SELECT payload FROM event_log WHERE kind='observation' LIMIT 500) e,"
        " json_each(e.payload) je")}
    assert {"source", "part", "subject_id", "measure", "measure_label", "extractor", "period",
            "doc_as_of", "value", "basis"} <= keys
    per = [n for (n,) in db.execute(
        "SELECT COUNT(*) FROM event_log WHERE kind='observation' GROUP BY "
        "json_extract(payload,'$.source.doc_id')")]
    assert max(per) > 20 * sorted(per)[len(per) // 2]          # most documents few, some many


def test_the_giant_table_row_is_the_largest_event_and_text_is_little(real_project):
    _c, db = real_project
    big = max(_n(db, k)[2] for k in ("table_records", "table_extracted"))
    assert big == _n(db, "table_records")[2]
    assert big > 5 * max(_n(db, "document")[2], _n(db, "chunk_set_created")[2])
    # table payloads dwarf the text, the opposite of the text shape
    assert _n(db, "table_records")[1] > 5 * _n(db, "document")[1]


# ── the lean copy of the log leaves the figures out (cg241) ───────────────────────────────────
import tracemalloc  # noqa: E402

from tests.autonomy_fixtures import mem  # noqa: E402,F401


def _obs(i, doc="d0"):
    return {"kind": "observation", "payload": {
        "subject_id": f"subj-{i % 50}", "measure": "revenue", "period": f"FY{2000 + i % 30}",
        "basis": "actual", "value": float(i), "extractor": "table_figures",
        "part": f"Line {i}: " + "x" * 40,
        "source": {"doc_id": doc, "cell": f"Sheet1!A{i}", "document_version_id": "dv-1",
                   "quote": "revenue quote " * 4}}}


def _seed(S, n=6000):
    S.ingest_document("d0", "A note by Maya Okonkwo at Harbor Labs.\n\nAlpha beta.\n", source="d0.md")
    st = S._store()
    for i in range(0, n, 1000):
        st.append_events([_obs(j) for j in range(i, min(n, i + 1000))], canonicalize=False)
    return st


def _decoded_directly(st):
    return st._decode_events(st.query("SELECT * FROM event_log ORDER BY event_id"))


def test_the_lean_copy_keeps_no_observation_and_a_full_read_still_has_them(mem):
    st = _seed(mem, 3000)
    lean = st.read_events(light=True)
    assert not any(e["kind"] == "observation" for e in lean)
    assert any(e["kind"] == "document" for e in lean)
    assert not any(r["kind"] == "observation" for r in st._events_light_memo[2])
    # the full read is the whole log, figures included, exactly as a direct decode
    assert st.read_events() == _decoded_directly(st)
    assert sum(1 for e in st.read_events() if e["kind"] == "observation") == 3000


def test_an_append_and_a_purge_after_the_lean_read_stay_exact(mem):
    S = mem
    st = _seed(S, 2000)
    st.read_events(light=True)
    st.append_events([_obs(9000 + i) for i in range(10)], canonicalize=False)      # only figures
    S.ingest_document("d1", "Another note about Maya Okonkwo.", source="d1.md")      # then a document
    st.append_events([_obs(9100)], canonicalize=False)
    assert st.read_events() == _decoded_directly(st)
    lean = st.read_events(light=True)
    assert [e["event_id"] for e in lean] == [
        e["event_id"] for e in _decoded_directly(st) if e["kind"] != "observation"]
    victim = [r["event_id"] for r in st.read_events_of(("entity",))][:1]
    if victim:
        st.purge_events(victim, "activity_undone", {"group_id": "t", "proposal_ids": [], "actor": "t",
                                                    "at": "2026-01-01T00:00:00+00:00", "event_count": 1})
    assert st.read_events() == _decoded_directly(st)


def test_the_lean_read_holds_bytes_of_the_rest_of_the_log_not_of_the_figures(mem):
    st = _seed(mem, 20000)
    st._events_light_memo = None
    import gc
    gc.collect()
    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        lean = st.read_events(light=True)
        held = tracemalloc.get_traced_memory()[0] - before
    finally:
        tracemalloc.stop()
    figures_json = st.query("SELECT SUM(LENGTH(payload)) n FROM event_log WHERE kind='observation'")[0]["n"]
    assert len(lean) < 100 and held < 0.2 * figures_json, (held, figures_json)


# ── graph2's "decisions at risk" does not read the figures and the tables (cg241) ─────────────

def _run_with_decisions(S, run="t-run", n=4):
    """n findings filed under backfill run `run` (pending: low confidence), the first two then
    ACCEPTED by a person outside the run (untagged later decisions)."""
    from canongraph.backends.log_base import run_tag
    items = [{"change": {"kind": "entity", "entity_type": "person", "entity_key": f"Zed Quill {i}",
                         "properties": {"name": f"Zed Quill {i}"}},
              "evidence": [], "confidence": 0.2} for i in range(n)]
    with run_tag(run):
        res = S._propose_batch("document_extraction", items)
    pids = [r.get("proposal_id") for r in (res.get("results") or []) if r.get("proposal_id")]
    for pid in pids[:2]:
        S.accept_proposal(pid, actor="person")
    return pids


def test_the_decision_count_is_the_same_and_skips_figures_and_tables(mem):
    from canongraph import graph2 as G2
    from canongraph.tabular import backfill as BF
    S = mem
    st = _seed(S, 1500)
    pids = _run_with_decisions(S)
    assert len(pids) == 4
    # a figure and a table event that carry the run tag too (what a backfill writes)
    st.append_events([{"kind": "observation", "payload": {**_obs(7)["payload"],
                                                         "_prov": {"run": "t-run"}}}],
                     canonicalize=False)
    after = 0
    old_ids = BF._events_of_run(st, "t-run", after=after)
    new_ids = BF._events_of_run(st, "t-run", after=after, only_proposals=True)
    assert set(new_ids) <= set(old_ids) and len(new_ids) < len(old_ids)
    old = G2._run_decisions(st, "t-run", old_ids)
    new = G2._run_decisions(st, "t-run", new_ids)
    assert old == new == 2, (old, new)
    kinds = {r["kind"] for r in st.query("SELECT kind FROM event_log WHERE event_id IN (%s)" %
                                         ",".join(str(i) for i in new_ids))}
    assert not kinds & set(BF.NO_PROPOSAL_KINDS)


def test_counting_never_runs_json_extract_over_the_excluded_kinds(mem):
    from canongraph.tabular import backfill as BF
    S = mem
    st = _seed(S, 500)
    _run_with_decisions(S)
    seen = []
    conn = st._conn
    conn.set_trace_callback(seen.append)
    try:
        BF._events_of_run(st, "t-run", after=0, only_proposals=True)
    finally:
        conn.set_trace_callback(None)
    scans = [q for q in seen if "json_extract" in q and "event_log" in q]
    assert scans
    for q in scans:
        for k in BF.NO_PROPOSAL_KINDS:
            assert f"'{k}'" in q and "kind NOT IN" in q, q


def test_a_huge_table_payload_costs_the_count_no_memory(tmp_path):
    """Peak growth around the count, in a fresh process, with a 60 MB-of-JSON table row in the log
    that the run's id tags: today's query parsed it (SQLite keeps a parse tree of it)."""
    import subprocess
    import sys
    script = r'''
import os, sys, json, resource
home, mode = sys.argv[1], sys.argv[3]
os.environ.update(CANONGRAPH_HOME=home + "/home", CG_LOG_DIR=home + "/logs", CG_SUPPORT_DIR=home + "/support",
                  CG_SPOTTER="off", CG_INBOX_DRAIN_INTERVAL="0", CG_MCP_TOOLS="lean")
for d in ("logs", "support"):
    os.makedirs(home + "/" + d, exist_ok=True)
sys.path.insert(0, sys.argv[2])
from canongraph import profile as P, server as S, graph2 as G2
from canongraph.tabular import backfill as BF
if mode == "make":
    P.create_profile("synth", topology_src=os.path.join(os.path.dirname(P.__file__), "topologies", "universal.yaml"))
    P.set_active_profile("synth"); S._reset_backend()
    st = S._store()
    S.ingest_document("d0", "A note.\n", source="d0.md")
    pl = json.loads(st.query("SELECT payload FROM event_log WHERE kind='topology_set' LIMIT 1")[0]["payload"])
    pl["actor"], pl["reason"] = G2.ACTOR, G2.REASON
    st.append_events([{"kind": "topology_set", "payload": pl}])
    BF.save_state(S, {"done": {}, "runs": [{"run_id": "r1", "head_before": st.head_event_id(), "docs": [],
                                             "progress": {}, "attempts": {}}]})
    with st.write_lock():
        st._conn.execute(
            "INSERT INTO event_log (kind, payload, idem_key) VALUES ('table_records', "
            "'{\"_prov\": {\"run\": \"r1\"}, \"doc_id\": \"d0\", \"v\": [' || "
            "replace(hex(zeroblob(1500000)), '0', '{\"a\": \"v\", \"b\": 1.5},') || '1]}', 'big')")
        st._conn.commit()
    print("MADE", st.query("SELECT LENGTH(payload) n FROM event_log WHERE kind='table_records'")[0]["n"])
else:
    P.set_active_profile("synth"); S._reset_backend()
    st = S._store()
    import gc; gc.collect()
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    G2._decisions_at_risk(S)
    after = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    print("GROWTH_MB", (after - before) / (1e6 if sys.platform == "darwin" else 1024))
'''
    f = tmp_path / "probe.py"
    f.write_text(script)
    for mode in ("make", "measure"):
        out = subprocess.run([sys.executable, str(f), str(tmp_path / "p"), ROOT, mode],
                             capture_output=True, text=True, timeout=300)
    line = [ln for ln in out.stdout.splitlines() if ln.startswith("GROWTH_MB")]
    assert line, out.stdout[-800:] + out.stderr[-800:]
    assert float(line[0].split()[1]) < 30, line
