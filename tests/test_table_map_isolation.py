"""Graph 2.0 B2 fix round 1 — the model table mapper's background work, under concurrency and across
memories. Synthetic workbooks and a FAKE model only.

What this guards (review B2-review.md):
  C1  the background mapping is bound to the memory the document was imported into — a non-active
      import, or a memory switch while the model is thinking, never writes into another memory;
  I1  the dataset node is re-emitted only while the document version is still the current one and
      the document is not redacted (no resurrection, an older run never overwrites a newer version);
  I2  one coordinator per memory: one queue, one worker, no second call for a layout already being
      asked, a budget shared across imports, at most MAX_CONCURRENT_CALLS model calls at once;
  I3  a `table_mapping` names the documents whose tables produced or used it, and redaction removes
      a mapping only when no live document still uses it (person edits included);
  plus the persisted `table_mapping_failed` marker and the cheap minors (M1, M2, M4, M7).
"""
import json
import os
import threading
import time

import pytest

openpyxl = pytest.importorskip("openpyxl")

from canongraph.backends.sqlite_log_store import SqliteLogStore
from canongraph.tabular import map_queue as MQ
from canongraph.tabular import model_map as MM
from tests.test_table_profile import _payload, _topo, _xlsx

ANSWER = {"kind": "record_list", "headerless": False, "basis": None,
          "columns": ["Account", "ARR ($)"], "skip_rows": [], "record_column": "Account",
          "entity_columns": {}, "group_columns": {}, "measures": [],
          "period": {"axis": "document"}, "admission": {"all": True}, "reasons": ["rows"]}
MAPPED = "Account, ARR ($)"
DET = "Account, Owner, Segment, ARR ($), Stage"


def _list_sheet(ws, rows=6):
    for j, h in enumerate(["Account", "Owner", "Segment", "ARR ($)", "Stage"], 1):
        ws.cell(1, j, h)
    for i in range(rows):
        ws.cell(2 + i, 1, f"Harbor Trading {i} Ltd")
        ws.cell(2 + i, 2, f"Pat Quill {i % 3}")
        ws.cell(2 + i, 3, ["East", "West"][i % 2])
        ws.cell(2 + i, 4, 1000 + 10 * i)
        ws.cell(2 + i, 5, ["Won", "Lost", "Open"][i % 3])


def _write_xlsx(path, rows=6, sheet="Pipeline"):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    _list_sheet(wb.create_sheet(sheet), rows)
    wb.save(path)
    return str(path)


class Gated:
    """A fake model that blocks until released and records every call (and peak concurrency)."""

    def __init__(self, answer=ANSWER, block=True):
        self.answer, self.prompts = answer, []
        self.entered = threading.Event()
        self.release = threading.Event()
        if not block:
            self.release.set()
        self._lock = threading.Lock()
        self.live = self.peak = 0

    def __call__(self, prompt):
        with self._lock:
            self.prompts.append(prompt)
            self.live += 1
            self.peak = max(self.peak, self.live)
        self.entered.set()
        try:
            assert self.release.wait(30)
            return json.dumps(self.answer)
        finally:
            with self._lock:
                self.live -= 1


@pytest.fixture(autouse=True)
def _reset():
    MM._reset_for_tests()
    MQ._reset_for_tests()
    yield
    MQ.wait_idle(30)
    MM._reset_for_tests()
    MQ._reset_for_tests()


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_SPOTTER", "CG_AUTH_TOKEN", "CG_TOKENS"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph import profile as P
    S._reset_backend()
    P.create_profile("work", topology_src="topologies/universal.yaml")
    P.create_profile("personal", topology_src="topologies/universal.yaml")
    P.set_active_profile("personal")
    S._reset_backend()
    from canongraph.curator.store import CuratorStore
    CuratorStore(P.resolve_profile(explicit="work").data_dir).set_settings({"enabled": True})
    yield S, P, tmp_path
    MQ.wait_idle(30)
    S._reset_backend()


def _use_caller(monkeypatch, caller):
    monkeypatch.setattr(MM, "default_caller", lambda settings: caller)


def _store_of(S, name):
    with S._bind_profile(name):
        return S._store()


def _kinds(s, kind):
    return [json.loads(r[0]) for r in s._conn.execute(
        "SELECT payload FROM event_log WHERE kind=? ORDER BY event_id", (kind,)).fetchall()]


def _datasets(s):
    return [json.loads(r[0])["properties"] for r in s._conn.execute(
        "SELECT payload FROM event_log WHERE kind='entity' AND entity_type='dataset' "
        "ORDER BY event_id").fetchall()]


# ── C1: the job's memory ─────────────────────────────────────────────────────────────────────

def test_a_nonactive_import_is_mapped_in_its_own_memory(home, monkeypatch):
    """DELIBERATE-BREAK: the worker using the active memory (no `_bind_profile`) — the mapping and
    the refreshed node land in `personal`."""
    S, P, tmp = home
    m = Gated(block=False)
    _use_caller(monkeypatch, m)
    S.ingest_file(_write_xlsx(tmp / "pipe.xlsx"), profile="work")
    assert MQ.wait_idle(30)
    work, personal = _store_of(S, "work"), _store_of(S, "personal")
    assert len(m.prompts) == 1
    assert len(_kinds(work, "table_mapping")) == 1 and _kinds(personal, "table_mapping") == []
    assert _datasets(work)[-1]["columns"] == MAPPED
    assert _datasets(personal) == []
    assert P.read_active_profile() == "personal"


def test_a_memory_switch_mid_call_keeps_the_mapping_in_the_import_memory(home, monkeypatch):
    S, P, tmp = home
    S.use_profile("work")
    m = Gated()
    _use_caller(monkeypatch, m)
    S.ingest_file(_write_xlsx(tmp / "pipe.xlsx"))
    assert m.entered.wait(20)
    S.use_profile("personal")                         # the person switches while the model thinks
    m.release.set()
    assert MQ.wait_idle(30)
    work, personal = _store_of(S, "work"), _store_of(S, "personal")
    assert len(_kinds(work, "table_mapping")) == 1 and _kinds(personal, "table_mapping") == []
    assert _datasets(work)[-1]["columns"] == MAPPED and _datasets(personal) == []


def test_a_job_whose_memory_was_replaced_is_dropped(home, monkeypatch):
    S, P, tmp = home
    m = Gated(block=False)
    _use_caller(monkeypatch, m)
    S.ingest_file(_write_xlsx(tmp / "pipe.xlsx"), profile="work")
    assert MQ.wait_idle(30)
    calls = len(m.prompts)
    from canongraph.profile import canongraph_home
    payload = _kinds(_store_of(S, "work"), "table_extracted")[-1]
    for t in payload["tables"]:
        t["sheet"] = "Unseen layout"                  # a layout the cache does not hold
    (tmp / "elsewhere").mkdir()                       # exists: only the name check can refuse it
    job = {"profile": "work", "data_dir": str(tmp / "elsewhere"), "home": canongraph_home(),
           "doc_id": payload["doc_id"], "payload": payload, "before": {}}
    MM._reset_for_tests()
    S._run_table_mapping_job(job)                    # the name now resolves to another directory
    assert len(m.prompts) == calls


# ── I1: never resurrect, never overwrite a newer version ─────────────────────────────────────

def test_a_document_redacted_during_the_call_gets_no_node_back(home, monkeypatch):
    """DELIBERATE-BREAK: re-emitting without the liveness check — a dataset node is appended after
    the redaction."""
    S, P, tmp = home
    S.use_profile("work")
    m = Gated()
    _use_caller(monkeypatch, m)
    out = S.ingest_file(_write_xlsx(tmp / "pipe.xlsx"))
    assert m.entered.wait(20)
    s = _store_of(S, "work")
    S.redact(out["doc_id"])
    n = len(_datasets(s))
    m.release.set()
    assert MQ.wait_idle(30)
    assert len(_datasets(s)) == n                     # nothing re-emitted after the redaction
    assert _kinds(s, "table_mapping") == []           # and the mapping it produced is not kept


def test_a_queued_document_redacted_meanwhile_is_not_re_emitted(home, monkeypatch):
    """A's call is in flight; B (same layout) is queued behind it and redacted before A's answer
    lands. B's job then sees the new mapping — it must not write B's node back.

    DELIBERATE-BREAK: `_table_payload_is_current` always True — B's node is appended after its
    redaction."""
    S, P, tmp = home
    S.use_profile("work")
    m = Gated()
    _use_caller(monkeypatch, m)
    S.ingest_file(_write_xlsx(tmp / "a.xlsx", rows=4))
    assert m.entered.wait(20)
    b = S.ingest_file(_write_xlsx(tmp / "b.xlsx", rows=8))
    s = _store_of(S, "work")
    S.redact(b["doc_id"])
    n_b = sum(1 for d in _datasets(s) if d.get("source_document") == b["doc_id"])
    m.release.set()
    assert MQ.wait_idle(30)
    assert sum(1 for d in _datasets(s) if d.get("source_document") == b["doc_id"]) == n_b
    assert [u for u in _kinds(s, "table_mapping_used") if u["doc_id"] == b["doc_id"]] == []


def test_an_older_version_never_overwrites_a_newer_one(home, monkeypatch):
    """v1's call is in flight when v2 (same layout, more rows) is imported. v1 must not re-emit its
    node; v2 reuses v1's answer (no second call) and its node carries v2's row count."""
    S, P, tmp = home
    S.use_profile("work")
    m = Gated()
    _use_caller(monkeypatch, m)
    S.ingest_file(_write_xlsx(tmp / "pipe.xlsx", rows=4), doc_id="pipe.xlsx")
    assert m.entered.wait(20)
    S.ingest_file(_write_xlsx(tmp / "pipe2.xlsx", rows=9), doc_id="pipe.xlsx")
    s = _store_of(S, "work")
    assert _datasets(s)[-1]["row_count"] == "9"
    m.release.set()
    assert MQ.wait_idle(30)
    assert len(m.prompts) == 1
    ds = _datasets(s)
    assert ds[-1]["row_count"] == "9" and ds[-1]["columns"] == MAPPED
    assert all(d["row_count"] == "9" for d in ds[ds.index(next(d for d in ds
                                                                if d["row_count"] == "9")):])


# ── I2: one coordinator per memory ───────────────────────────────────────────────────────────

def test_concurrent_imports_of_one_layout_ask_once_and_enqueue(home, monkeypatch):
    """DELIBERATE-BREAK: a thread per import (no queue) — two calls for one layout."""
    S, P, tmp = home
    S.use_profile("work")
    m = Gated()
    _use_caller(monkeypatch, m)
    S.ingest_file(_write_xlsx(tmp / "a.xlsx", rows=5))
    assert m.entered.wait(20)
    for k in range(3):                                  # a folder drop / watch re-imports
        S.ingest_file(_write_xlsx(tmp / f"b{k}.xlsx", rows=6 + k))
    workers = [t for t in threading.enumerate() if t.name.startswith("cg-table-map")]
    assert len(workers) == 1
    m.release.set()
    assert MQ.wait_idle(30)
    assert len(m.prompts) == 1
    s = _store_of(S, "work")
    assert len(_kinds(s, "table_mapping")) == 1
    cols = {}
    for d in _datasets(s):
        cols[d["source_document"]] = d["columns"]
    assert set(cols.values()) == {MAPPED}               # every import's node got the answer


def test_calls_never_exceed_distinct_signatures_under_concurrency(tmp_path):
    s = SqliteLogStore(str(tmp_path / "log.sqlite"))
    s.init_schema()
    m = Gated(block=False)
    pays = [_payload(_xlsx({"Pipeline": lambda ws, r=r: _list_sheet(ws, r),
                            "Other": lambda ws: _list_sheet(ws, 3)})) for r in (3, 4, 5, 6)]
    for k, p in enumerate(pays):
        p["doc_id"] = f"d{k}"
    ths = [threading.Thread(target=MM.ensure_payload_mappings,
                            args=(s, p, _topo(), "Example Subject Co"),
                            kwargs={"caller": m, "memory_key": "k1"}) for p in pays]
    for t in ths:
        t.start()
    for t in ths:
        t.join(30)
    assert len(m.prompts) == 2 and len(MM.mappings(s)) == 2
    s.close()


def test_model_calls_are_bounded_across_memories(tmp_path):
    m = Gated()
    stores, ths = [], []
    for k in range(4):
        s = SqliteLogStore(str(tmp_path / f"log{k}.sqlite"))
        s.init_schema()
        stores.append(s)
        p = _payload(_xlsx({"Pipeline": _list_sheet}))
        ths.append(threading.Thread(target=MM.ensure_payload_mappings,
                                    args=(s, p, _topo(), None),
                                    kwargs={"caller": m, "memory_key": f"mem{k}"}))
    for t in ths:
        t.start()
    time.sleep(1.0)
    assert m.peak <= MM.MAX_CONCURRENT_CALLS == 2
    m.release.set()
    for t in ths:
        t.join(30)
    assert len(m.prompts) == 4 and m.peak <= 2
    for s in stores:
        s.close()


def test_the_budget_is_shared_across_imports_of_one_memory(tmp_path, monkeypatch):
    monkeypatch.setattr(MM, "MAX_CALLS_PER_WINDOW", 3)
    s = SqliteLogStore(str(tmp_path / "log.sqlite"))
    s.init_schema()
    m = Gated(block=False)
    for k in range(2):
        p = _payload(_xlsx({f"S{k}{i}": _list_sheet for i in range(2)}))
        p["doc_id"] = f"d{k}"
        MM.ensure_payload_mappings(s, p, _topo(), None, caller=m, memory_key="k1")
    assert len(m.prompts) == 3
    other = SqliteLogStore(str(tmp_path / "other.sqlite"))
    other.init_schema()
    p = _payload(_xlsx({"Z": _list_sheet}))
    MM.ensure_payload_mappings(other, p, _topo(), None, caller=m, memory_key="k2")
    assert len(m.prompts) == 4                          # another memory has its own budget
    s.close()
    other.close()


def test_the_queue_keeps_only_the_latest_job_per_document():
    ran, gate = [], threading.Event()

    def runner(job):
        gate.wait(10)
        ran.append(job["n"])
    MQ.submit("k", {"doc_id": "x", "n": 0}, runner)       # starts, blocks
    time.sleep(0.2)
    MQ.submit("k", {"doc_id": "d", "n": 1}, runner)
    MQ.submit("k", {"doc_id": "d", "n": 2}, runner)       # replaces n=1 while it waits
    gate.set()
    assert MQ.wait_idle(10)
    assert ran == [0, 2]


# ── I3: redaction reaches the mappings ───────────────────────────────────────────────────────

@pytest.fixture
def lstore(tmp_path):
    s = SqliteLogStore(str(tmp_path / "log.sqlite"))
    s.init_schema()
    yield s
    s.close()


def _doc(doc_id, rows=5, sheet="Pipeline"):
    p = _payload(_xlsx({sheet: lambda ws: _list_sheet(ws, rows)}))
    p["doc_id"] = doc_id
    return p


def test_mapping_events_name_their_documents(lstore):
    MM.ensure_payload_mappings(lstore, _doc("A"), _topo(), None, caller=Gated(block=False))
    ev = _kinds(lstore, "table_mapping")[0]
    assert ev["doc_ids"] == ["A"]
    MM.ensure_payload_mappings(lstore, _doc("B", 7), _topo(), None, caller=Gated(block=False))
    assert [u["doc_id"] for u in _kinds(lstore, "table_mapping_used")] == ["B"]


def test_redaction_keeps_a_mapping_another_live_document_uses(lstore):
    """DELIBERATE-BREAK: redact_document deleting every mapping naming the document — B loses
    the mapping it still uses."""
    MM.ensure_payload_mappings(lstore, _doc("A"), _topo(), None, caller=Gated(block=False))
    MM.ensure_payload_mappings(lstore, _doc("B", 7), _topo(), None, caller=Gated(block=False))
    sig = next(iter(MM.mappings(lstore)))
    MM.record_person_edit(lstore, sig, dict(MM.mappings(lstore)[sig]["spec"], columns=["Account"]))
    with lstore.write_lock():
        lstore.redact_document("A")
    assert sig in MM.mappings(lstore) and MM.mappings(lstore)[sig]["source"] == "person"
    for ev in _kinds(lstore, "table_mapping"):
        assert "A" not in ev.get("doc_ids", [])
    with lstore.write_lock():
        lstore.redact_document("B")
    assert MM.mappings(lstore) == {}                     # model AND person events gone
    assert _kinds(lstore, "table_mapping") == [] and _kinds(lstore, "table_mapping_used") == []


def test_redaction_removes_a_mapping_only_its_document_used(lstore):
    MM.ensure_payload_mappings(lstore, _doc("A"), _topo(), None, caller=Gated(block=False))
    MM.ensure_payload_mappings(lstore, _doc("C", sheet="Other"), _topo(), None,
                               caller=Gated(answer={"kind": "nonsense"}, block=False))
    assert len(MM.mappings(lstore)) == 1 and _kinds(lstore, "table_mapping_failed")
    with lstore.write_lock():
        lstore.redact_document("A")
    assert MM.mappings(lstore) == {}
    with lstore.write_lock():
        lstore.redact_document("C")
    assert _kinds(lstore, "table_mapping_failed") == []


def test_the_synchronous_node_path_records_its_use(lstore):
    from canongraph.tabular.graph import dataset_events
    MM.ensure_payload_mappings(lstore, _doc("A"), _topo(), None, caller=Gated(block=False))
    used = []
    evs, _ = dataset_events(_topo(), lstore, _doc("B", 8), used=used)
    assert used == list(MM.mappings(lstore))
    assert evs[0]["payload"]["properties"]["columns"] == MAPPED


# ── persisted failures ───────────────────────────────────────────────────────────────────────

def test_an_unusable_answer_is_remembered_across_restarts_per_prompt_and_model(lstore,
                                                                                monkeypatch):
    bad = Gated(answer={"kind": "nonsense"}, block=False)
    bad.model_name = "claude-code:sonnet"
    MM.ensure_payload_mappings(lstore, _doc("A"), _topo(), None, caller=bad)
    assert len(bad.prompts) == 1
    f = _kinds(lstore, "table_mapping_failed")
    assert len(f) == 1 and f[0]["model"] == "claude-code:sonnet" and f[0]["doc_id"] == "A"
    assert f[0]["prompt_version"] == MM.PROMPT_VERSION
    MM._reset_for_tests()                               # a restart: the in-process memory is gone
    MM.ensure_payload_mappings(lstore, _doc("A"), _topo(), None, caller=bad)
    assert len(bad.prompts) == 1                        # not re-asked
    other = Gated(block=False)
    other.model_name = "claude-code:opus"
    MM.ensure_payload_mappings(lstore, _doc("A"), _topo(), None, caller=other)
    assert len(other.prompts) == 1                      # a new model retries
    lstore2_bad = Gated(answer={"kind": "nonsense"}, block=False)
    lstore2_bad.model_name = "claude-code:sonnet"
    monkeypatch.setattr(MM, "PROMPT_VERSION", MM.PROMPT_VERSION + 1)
    MM.ensure_payload_mappings(lstore, _doc("Z", sheet="Fresh"), _topo(), None, caller=lstore2_bad)
    assert len(lstore2_bad.prompts) == 1


def test_a_new_prompt_version_retries_a_failed_layout(lstore, monkeypatch):
    bad = Gated(answer={"kind": "nonsense"}, block=False)
    MM.ensure_payload_mappings(lstore, _doc("A"), _topo(), None, caller=bad)
    MM._reset_for_tests()
    monkeypatch.setattr(MM, "PROMPT_VERSION", MM.PROMPT_VERSION + 1)
    good = Gated(block=False)
    MM.ensure_payload_mappings(lstore, _doc("A"), _topo(), None, caller=good)
    assert len(good.prompts) == 1 and len(MM.mappings(lstore)) == 1


def test_an_offline_failure_is_not_persisted(lstore):
    def offline(prompt):
        raise MM.ModelFailed("Claude did not answer in 150s")
    MM.ensure_payload_mappings(lstore, _doc("A"), _topo(), None, caller=offline)
    assert _kinds(lstore, "table_mapping_failed") == []


def test_failures_are_remembered_per_memory(tmp_path):
    """M4: an offline failure in one memory does not suppress another for an hour."""
    a = SqliteLogStore(str(tmp_path / "a.sqlite"))
    b = SqliteLogStore(str(tmp_path / "b.sqlite"))
    a.init_schema()
    b.init_schema()

    def offline(prompt):
        raise MM.ModelFailed("offline")
    MM.ensure_payload_mappings(a, _doc("A"), _topo(), None, caller=offline, memory_key="a")
    good = Gated(block=False)
    MM.ensure_payload_mappings(b, _doc("A"), _topo(), None, caller=good, memory_key="b")
    assert len(good.prompts) == 1
    a.close()
    b.close()


# ── minors ───────────────────────────────────────────────────────────────────────────────────

def test_the_event_records_model_and_prompt_version(lstore):
    m = Gated(block=False)
    m.model_name = "claude-code:sonnet"
    MM.ensure_payload_mappings(lstore, _doc("A"), _topo(), None, caller=m)
    ev = _kinds(lstore, "table_mapping")[0]
    assert ev["model"] == "claude-code:sonnet" and ev["prompt_version"] == MM.PROMPT_VERSION
    assert MM.default_caller({"enabled": True, "agent": "claude-code", "model": "opus"}) is None \
        or getattr(MM.default_caller({"enabled": True, "agent": "claude-code", "model": "opus"}),
                   "model_name", "").startswith("claude-code:")


def test_claude_caller_names_its_model(monkeypatch):
    monkeypatch.setattr(MM, "_claude_program", lambda: "/x/claude")
    c = MM.default_caller({"enabled": True, "agent": "claude-code", "model": "opus"})
    assert c.model_name == "claude-code:opus"
    c = MM.default_caller({"enabled": True, "agent": "claude-code"})
    assert c.model_name.startswith("claude-code:") and c.model_name != "claude-code:"


def test_a_late_column_of_a_wide_stacked_heading_resolves_by_its_bottom_cell():
    """M1: past 40 columns the profile's heading rows are trimmed for the prompt; the tail lookup
    must use the full cells, or column 45 is read from the wrong place (or not at all).

    DELIBERATE-BREAK: the lookup indexing the trimmed `header_rows` — the answer is rejected
    ("names a column the table does not have")."""
    from canongraph.tabular import mapspec as MS
    from canongraph.tabular import profile as P
    groups = ["Name"] + [f"Group {j // 10}" for j in range(1, 50)]
    metrics = [""] + [f"Metric {j}" for j in range(1, 50)]
    labels = ["Name"] + [f"{g} {m}" for g, m in zip(groups[1:], metrics[1:])]
    t = {"header": labels, "header_cells": [groups, metrics], "header_src_rows": [1, 2],
         "sheet": "Wide", "src_rows": [3, 4, 5, 6, 7],
         "rows": [[f"Row Item {i}"] + [f"t{i}x{j}" for j in range(1, 50)] for i in range(5)]}
    prof = P.profile_table(t)
    assert len(prof["header_rows"][1]) < len(labels)        # the prompt copy IS trimmed
    det = MS.build_spec(prof, t["rows"], _topo())
    raw = dict(ANSWER, columns=[], record_column="Metric 45")
    spec, problems = MM.normalise_answer(raw, prof, det, _topo())
    assert problems == [] and spec["record_column"] == "Group 4 Metric 45"


def test_server_import_does_not_queue_without_the_curator(monkeypatch):
    import canongraph.server as srv
    monkeypatch.setattr(srv, "_table_map_settings", lambda: None)
    queued = []
    monkeypatch.setattr(MQ, "submit", lambda *a, **k: queued.append(1))
    srv._schedule_table_mapping({"doc_id": "d", "tables": [{"sql_name": "t"}]})
    assert queued == []


# ── fix round 2: N1 — nothing of a forgotten or superseded document is SENT ──────────────────

def test_a_queued_document_on_another_layout_is_never_sent_after_redaction(home, monkeypatch):
    """A is mid-call; B, on a DIFFERENT layout (no cache hit possible), is queued and redacted
    before A's answer lands. Not one prompt may hold B's table.

    DELIBERATE-BREAK: the job not checking its document before `ensure_payload_mappings` — B's
    table is sent after its redaction."""
    S, P, tmp = home
    S.use_profile("work")
    m = Gated()
    _use_caller(monkeypatch, m)
    S.ingest_file(_write_xlsx(tmp / "a.xlsx", rows=4))
    assert m.entered.wait(20)
    b = S.ingest_file(_write_xlsx(tmp / "b.xlsx", rows=5, sheet="Forgotten Ledger"))
    S.redact(b["doc_id"])
    m.release.set()
    assert MQ.wait_idle(30)
    assert len(m.prompts) == 1
    assert not any("Forgotten Ledger" in p for p in m.prompts)


def _write_two_layouts(path, first="Alpha Sheet", second="Beta Sheet", rows=5):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    _list_sheet(wb.create_sheet(first), rows)
    _list_sheet(wb.create_sheet(second), rows)
    wb.save(path)
    return str(path)


def test_a_running_job_stops_asking_once_its_document_is_redacted(home, monkeypatch):
    """The job is mid-call on the first of two layouts when its document is redacted: the second
    layout must not be sent.

    DELIBERATE-BREAK: `should_continue` checking only the memory home — the second sheet is
    sent."""
    S, P, tmp = home
    S.use_profile("work")
    m = Gated()
    _use_caller(monkeypatch, m)
    out = S.ingest_file(_write_two_layouts(tmp / "two.xlsx"))
    assert m.entered.wait(20)
    S.redact(out["doc_id"])
    m.release.set()
    assert MQ.wait_idle(30)
    assert len(m.prompts) == 1


def test_a_superseded_version_stops_asking(home, monkeypatch):
    """N6: v1 is mid-call on its first layout when v2 is imported; v1's remaining layout is not
    asked for v1 (v2's own job asks what v2 still needs)."""
    S, P, tmp = home
    S.use_profile("work")
    m = Gated()
    _use_caller(monkeypatch, m)
    S.ingest_file(_write_two_layouts(tmp / "v1.xlsx", second="Old Only"), doc_id="book.xlsx")
    assert m.entered.wait(20)
    S.ingest_file(_write_xlsx(tmp / "v2.xlsx", sheet="Alpha Sheet"), doc_id="book.xlsx")
    m.release.set()
    assert MQ.wait_idle(30)
    assert not any("Old Only" in p for p in m.prompts)


# ── fix round 2: (b) — a terminated engine takes its `claude` children with it ───────────────

_SIGTERM_CHILD = r'''
import sys, threading, time, os
sys.path.insert(0, sys.argv[1])
from canongraph.tabular import model_map as MM
prog, pidfile = sys.argv[2], sys.argv[3]
MM._claude_program = lambda: prog
assert MM.install_sigterm_handler()
threading.Thread(target=lambda: MM.claude_text("hello", timeout=60), daemon=True).start()
while not os.path.exists(pidfile):
    time.sleep(0.05)
print("ready", flush=True)
time.sleep(60)
'''


@pytest.mark.skipif(os.name == "nt", reason="no SIGTERM handler on Windows: ending a process there is a kill")
def test_sigterm_kills_running_claude_children(tmp_path):
    """DELIBERATE-BREAK: the handler not killing the children — the fake `claude` (and its
    `sleep`) outlive the engine."""
    import signal
    import subprocess
    import sys
    pidfile = tmp_path / "pids"
    prog = tmp_path / "claude"
    prog.write_text(f"#!/bin/sh\nsleep 60 &\necho $$ $! > {pidfile}.tmp\nmv {pidfile}.tmp {pidfile}\n"
                    "wait\n")
    prog.chmod(0o755)
    script = tmp_path / "child.py"
    script.write_text(_SIGTERM_CHILD)
    p = subprocess.Popen([sys.executable, str(script), os.getcwd(), str(prog), str(pidfile)],
                         stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == "ready"
        pids = [int(x) for x in pidfile.read_text().split()]
        p.send_signal(signal.SIGTERM)
        p.wait(20)
        deadline = time.time() + 10
        alive = pids
        while alive and time.time() < deadline:
            alive = []
            for pid in pids:
                try:
                    os.kill(pid, 0)
                    alive.append(pid)
                except ProcessLookupError:
                    pass
            time.sleep(0.1)
        assert alive == [], "claude children outlived the engine"
    finally:
        if p.poll() is None:
            p.kill()


def test_a_document_redacted_while_waiting_for_a_model_slot_is_not_sent(home, monkeypatch):
    """Both model slots are busy (other memories' calls) when the job reaches its table; the
    document is redacted while it waits. Nothing may be sent once the slot frees.

    DELIBERATE-BREAK: no `should_continue` check after taking the slot — the table is sent."""
    S, P, tmp = home
    S.use_profile("work")
    m = Gated(block=False)
    _use_caller(monkeypatch, m)
    for _ in range(MM.MAX_CONCURRENT_CALLS):
        MM._SLOTS.acquire()
    try:
        out = S.ingest_file(_write_xlsx(tmp / "w.xlsx", sheet="Waiting Sheet"))
        deadline = time.time() + 10
        while not any(k for k in MM._INFLIGHT) and time.time() < deadline:
            time.sleep(0.05)
        assert MM._INFLIGHT                              # the job holds the layout, waits for a slot
        S.redact(out["doc_id"])
    finally:
        for _ in range(MM.MAX_CONCURRENT_CALLS):
            MM._SLOTS.release()
    assert MQ.wait_idle(30)
    assert m.prompts == []
