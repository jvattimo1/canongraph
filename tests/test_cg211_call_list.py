"""cg211 — the running list of every call on this Mac, filing several at once, the served summary and
the person's own ticks. Every name is invented."""
import json
import os
import sqlite3
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from canongraph.calls import calllist, importer, jobs, sorting, summary
from tests.test_cg154_calls_to_sort import S  # noqa: F401  (the fixture: two projects, a queue folder)


def _call(title, started, project=None, speaker="Mara Lind", extra=None, **kw):
    args = {"title": title, "started": started, "source": {"platform": "Larch Meet"},
            "participants": [{"name": speaker}, {"name": "Pat Okoro"}],
            "segments": [{"speaker": speaker, "start_s": 1, "text": f"We will ship the {title} plan on Friday and Pat Okoro owns the budget."},
                         {"speaker": "Pat Okoro", "start_s": 20, "text": "Revenue grew eight percent over the prior quarter, which is a good result."},
                         {"speaker": speaker, "start_s": 60, "text": "I will send the revised forecast to the board by Monday."}]}
    if project:
        args["project"] = project
    args.update(kw)
    args.update(extra or {})
    out = importer.import_call(None, args) if project is None else importer.import_call(_S[0], args)
    assert out.get("added") or out.get("already_imported"), out
    return out


_S = [None]


@pytest.fixture()
def Sx(S):
    _S[0] = S
    calllist.reset()
    yield S
    calllist.reset()


def _clone_rows(project, n, tag):
    """n more call documents in a project's store, made by copying a call row (a bulk fixture)."""
    from canongraph.profile import resolve_read_profile
    path = os.path.join(resolve_read_profile(project).data_dir, "log.sqlite")
    con = sqlite3.connect(path)
    cols = [r[1] for r in con.execute("PRAGMA table_info(document)")]
    base = con.execute("SELECT * FROM document WHERE extraction_meta LIKE '%\"call\"%' LIMIT 1").fetchone()
    assert base is not None
    d = dict(zip(cols, base))
    em = json.loads(d["extraction_meta"])
    for i in range(n):
        d2 = dict(d)
        d2["doc_id"] = f"{tag}-{project}-{i:03d}"
        e2 = json.loads(json.dumps(em))
        e2["call"]["title"] = f"{tag} call {i} in {project}"
        e2["call"]["started_at"] = f"2026-10-{1 + i % 28:02d}T09:00:00Z"
        d2["extraction_meta"] = json.dumps(e2)
        con.execute(f"INSERT INTO document ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                    [d2[c] for c in cols])
    con.commit()
    con.close()


def _titles(out):
    return [c["title"] for c in out["calls"]]


# ── the list across projects ─────────────────────────────────────────────────────────────────

def test_the_list_holds_every_call_newest_first_with_what_the_row_says(Sx):
    _call("Alder sync", "2026-11-02T10:00:00Z", "tidewater")
    _call("Birch review", "2026-11-05T10:00:00Z", "copperline")
    _call("Cedar intro", "2026-11-09T10:00:00Z")                       # on no project
    out = calllist.list_all(Sx)
    assert _titles(out) == ["Cedar intro", "Birch review", "Alder sync"]
    assert out["total"] == 3 and out["not_filed"] == 1
    cedar, birch, alder = out["calls"]
    assert cedar["project"] is None and cedar["filed"] is False and cedar["state"] == "ready"
    assert birch["project"] == "copperline" and alder["project"] == "tidewater"
    assert alder["source"] == "Larch Meet" and "Mara Lind" in alder["participants"]
    assert set(alder) >= {"id", "key", "title", "started", "duration_s", "source", "participants",
                          "participants_total", "project", "state", "has_summary", "action_items_open"}
    assert alder["has_summary"] is False and alder["action_items_open"] is None


def test_the_list_pages_by_fifty_and_filters(Sx):
    _call("Alder sync", "2026-11-02T10:00:00Z", "tidewater")
    _call("Cedar intro", "2026-11-09T10:00:00Z")
    _clone_rows("tidewater", 70, "bulk")
    first = calllist.list_all(Sx)
    assert len(first["calls"]) == 50 and first["total"] == 72 and first["limit"] == 50
    rest = calllist.list_all(Sx, offset=50)
    assert len(rest["calls"]) == 22
    assert not {c["key"] for c in first["calls"]} & {c["key"] for c in rest["calls"]}
    assert _titles(calllist.list_all(Sx, filed="not")) == ["Cedar intro"]
    assert calllist.list_all(Sx, project="tidewater")["total"] == 71
    assert _titles(calllist.list_all(Sx, query="alder")) == ["Alder sync"]
    assert _titles(calllist.list_all(Sx, query="pat okoro", filed="not")) == ["Cedar intro"]   # a person
    assert _titles(calllist.list_all(Sx, since="2026-11-01", until="2026-11-05")) == ["Alder sync"]
    assert calllist.list_all(Sx, since="2026-11-10")["total"] == 0


def test_a_recording_in_progress_and_a_failure_are_rows_too(Sx):
    now = time.time()
    with jobs._LOCK:
        jobs._JOBS["aaaaaaaaaaaa"] = {"id": "aaaaaaaaaaaa", "name": "Weekly", "state": "transcribing",
                                      "progress": 0.4, "created_at": now, "unsorted": True, "call_title": "Weekly"}
        jobs._JOBS["bbbbbbbbbbbb"] = {"id": "bbbbbbbbbbbb", "name": "Old", "state": "failed", "error": "no audio",
                                      "created_at": now - 5, "unsorted": True, "call_title": "Old"}
    rows = {c["title"]: c for c in calllist.list_all(Sx)["calls"]}
    assert rows["Weekly"]["state"] == "transcribing" and rows["Weekly"]["progress"] == 0.4
    assert rows["Old"]["state"] == "failed" and rows["Old"]["error"] == "no audio"
    assert calllist.list_all(Sx)["not_filed"] == 0                  # only a finished call counts as waiting


def test_the_cost_no_transcript_no_summary_no_store_per_call(Sx, monkeypatch):
    from canongraph.calls import render as R
    from canongraph.profile import create_profile
    for i in range(4):
        create_profile(f"extra{i}", topology_src="canongraph/topologies/universal.yaml")
    _call("Alder sync", "2026-11-02T10:00:00Z", "tidewater")
    _call("Birch review", "2026-11-05T10:00:00Z", "copperline")
    for p in ("tidewater", "copperline"):
        _clone_rows(p, 200, "bulk")
    # the four extra projects hold calls too
    for i in range(4):
        _call(f"Extra {i}", "2026-10-01T10:00:00Z", f"extra{i}")
        _clone_rows(f"extra{i}", 25, "x")
    calllist.reset()
    for name in ("parse_rendered", "parse_notes"):
        monkeypatch.setattr(R, name, lambda *a, **k: (_ for _ in ()).throw(AssertionError("a transcript was read")))
    monkeypatch.setattr(summary, "rules_summary", lambda *a, **k: (_ for _ in ()).throw(AssertionError("a summary was built")))
    monkeypatch.setattr(summary, "generate", lambda *a, **k: (_ for _ in ()).throw(AssertionError("a summary was built")))
    t0 = time.perf_counter()
    cold = calllist.list_all(Sx)
    cold_s = time.perf_counter() - t0
    assert cold["total"] >= 500
    n_proj = len(calllist.visible_projects()[0])                     # six hold calls; the seventh is empty
    assert calllist.STATS["project_reads"] == n_proj                  # one keyed read per project, once
    t0 = time.perf_counter()
    for _ in range(5):
        warm = calllist.list_all(Sx)
    warm_s = (time.perf_counter() - t0) / 5
    assert calllist.STATS["project_reads"] == n_proj                  # nothing opened again
    assert warm["total"] == cold["total"]
    print(f"\ncg211 cost: {cold['total']} calls over 6 projects: cold {cold_s*1000:.0f} ms, warm {warm_s*1000:.0f} ms")
    # a change in one project re-reads that project only
    _call("Late addition", "2026-11-20T10:00:00Z", "tidewater")
    calllist.list_all(Sx)
    assert n_proj < calllist.STATS["project_reads"] <= n_proj + 2     # the changed project(s), never all six


def test_a_project_the_caller_may_not_read_is_never_opened(Sx, monkeypatch):
    _call("Alder sync", "2026-11-02T10:00:00Z", "tidewater")
    _call("Birch review", "2026-11-05T10:00:00Z", "copperline")
    _call("Cedar intro", "2026-11-09T10:00:00Z")
    from canongraph.curator import tokens as CT
    grant = CT.Grant(*[None] * len(CT.Grant._fields))._replace(profile="tidewater")
    tok = CT.CURRENT.set(grant)
    opened = []
    real = calllist._read_project
    monkeypatch.setattr(calllist, "_read_project", lambda n, d: (opened.append(n), real(n, d))[1])
    calllist.reset()
    try:
        out = calllist.list_all(Sx)
    finally:
        CT.CURRENT.reset(tok)
    assert _titles(out) == ["Alder sync"] and out["not_filed"] == 0
    assert opened == ["tidewater"]


# ── filing several, unfiling ─────────────────────────────────────────────────────────────────

def test_filing_several_reports_each_and_a_failure_undoes_nothing(Sx):
    a = _call("Alder sync", "2026-11-02T10:00:00Z")["id"]
    b = _call("Birch review", "2026-11-05T10:00:00Z")["id"]
    res = calllist.file_many(Sx, [a, "not-an-id", b, "cccccccccccc"], "tidewater")
    by = {r["id"]: r for r in res["results"]}
    assert by[a]["ok"] and by[b]["ok"] and by[a]["doc_id"]
    assert by["not-an-id"]["code"] == "bad_id" and by["cccccccccccc"]["code"] == "not_found"
    assert res["filed"] == 2 and res["failed"] == 2
    out = calllist.list_all(Sx)
    assert out["not_filed"] == 0 and {c["project"] for c in out["calls"]} == {"tidewater"}
    again = calllist.file_many(Sx, [a], "tidewater")
    assert again["results"][0]["ok"] and again["results"][0].get("already")
    assert calllist.file_many(Sx, [a], "no-such")["results"][0]["code"] == "no_such_project"


def _files_with(root, needle):
    hits = []
    for dp, _dn, fn in os.walk(root):
        for f in fn:
            p = os.path.join(dp, f)
            try:
                if needle.encode() in Path(p).read_bytes():
                    hits.append(os.path.relpath(p, root))
            except OSError:
                pass
    return hits


def test_unfile_a_filed_call_puts_it_back_and_leaves_nothing_in_the_project(Sx):
    from canongraph.profile import resolve_read_profile
    cid = _call("Alder sync", "2026-11-02T10:00:00Z")["id"]
    res = calllist.file_many(Sx, [cid], "tidewater")
    doc_id = res["results"][0]["doc_id"]
    summary_dir = Path(resolve_read_profile("tidewater").data_dir)
    with Sx._bind_profile("tidewater"):
        summary.generate(Sx, doc_id, None, "rules")
    assert any((summary_dir / "call-summaries").iterdir())
    out = calllist.unfile(Sx, cid, "tidewater")
    assert out["ok"] and out["job_id"] == cid
    row = calllist.list_all(Sx)["calls"][0]
    assert row["project"] is None and row["id"] == cid and calllist.list_all(Sx)["not_filed"] == 1
    left = [p.name for p in (summary_dir / "call-summaries").iterdir()] if (summary_dir / "call-summaries").exists() else []
    assert left in ([], ["_counts.json"]) and doc_id not in summary.counts_of(str(summary_dir))
    assert doc_id not in [d["doc_id"] for d in Sx.list_documents(profile="tidewater", limit=500)["documents"]]
    assert not _files_with(summary_dir, "revised forecast to the board")


def test_unfile_a_call_that_was_never_on_the_list_keeps_it_and_leaves_nothing(Sx):
    from canongraph.profile import resolve_read_profile
    out = _call("Birch review", "2026-11-05T10:00:00Z", "copperline")
    doc_id = out["doc_id"]
    # as if it had been read from a file straight into the project: forget the job that filed it
    with jobs._LOCK:
        jobs.remove(out["id"])
    calllist.reset()
    assert calllist.list_all(Sx)["calls"][0]["project"] == "copperline"
    root = resolve_read_profile("copperline").data_dir
    res = calllist.unfile(Sx, doc_id, "copperline")
    assert res["ok"] and res["job_id"] != doc_id
    row = calllist.list_all(Sx)["calls"][0]
    assert row["project"] is None and row["title"] == "Birch review" and row["source"] == "Larch Meet"
    assert doc_id not in [d["doc_id"] for d in Sx.list_documents(profile="copperline", limit=500)["documents"]]
    assert not _files_with(root, "revised forecast to the board"), _files_with(root, "revised forecast to the board")
    # and it can be filed again
    assert calllist.file_many(Sx, [res["job_id"]], "tidewater")["results"][0]["ok"]
    with pytest.raises(sorting.SortError):
        calllist.unfile(Sx, "no-such-call", "tidewater")


# ── the served summary ───────────────────────────────────────────────────────────────────────

def _filed(Sx, title="Alder sync"):
    cid = _call(title, "2026-11-02T10:00:00Z")["id"]
    return calllist.file_many(Sx, [cid], "tidewater")["results"][0]["doc_id"]


def test_the_served_shape_for_a_rules_summary(Sx):
    doc = _filed(Sx)
    with Sx._bind_profile("tidewater"):
        v = summary.view(Sx, doc)
    assert v["kind"] == "rules" and v["written_by"] == "Written on this Mac by plain rules"
    assert set(v) >= {"what", "decisions", "action_items", "open_questions", "figures", "topics", "attendees"}
    assert len(v["what"]["lines"]) <= 2 and v["what"]["lines"][0].startswith("Alder sync")
    assert any("forecast" in a["text"] for a in v["action_items"])
    a = v["action_items"][0]
    assert set(a) == {"id", "text", "owner", "due", "due_said", "done", "minute"} and a["done"] is False and a["minute"]
    names = {x["name"]: x for x in v["attendees"]}
    assert {"Mara Lind", "Pat Okoro"} <= set(names) and names["Mara Lind"]["share"] is not None
    assert sum(x["share"] or 0 for x in v["attendees"]) in range(98, 103)


def test_the_served_shape_for_a_claude_summary(Sx):
    doc = _filed(Sx)
    rec = {"doc_id": doc, "engine": "claude", "model": "m", "created_at": 1, "stored": True, "summary": {
        "title": "Alder sync", "overview": [{"text": "Ship on Friday.", "ts": "00:01"}, {"text": "Budget with Pat.", "ts": "00:01"},
                                            {"text": "third", "ts": "00:01"}],
        "highlights": [], "decisions": [{"text": "Ship Friday", "ts": "00:01", "speaker": "Mara Lind"}],
        "action_items": [{"text": "Send the forecast", "ts": "01:00", "owner": "Mara Lind", "due": "Monday"}],
        "figures": [{"measure": "Revenue growth", "value": "8%", "ts": "00:20", "speaker": "Pat Okoro", "text": ""}],
        "open_questions": [{"text": "Who owns the budget?", "ts": "00:01"}],
        "topics": [{"heading": "Plan", "points": [{"text": "Friday ship", "ts": "00:01"}]}]}}
    with Sx._bind_profile("tidewater"):
        summary._store(Sx, rec)
        v = summary.view(Sx, doc)
    assert v["kind"] == "claude" and v["written_by"] == "Written by Claude from the transcript"
    assert [(h["text"], h["minute"]) for h in v["what"]["highlights"]] == [("Ship on Friday.", "00:01"), ("Budget with Pat.", "00:01")]
    assert v["figures"] == [{"number": "8%", "what": "Revenue growth", "who": "Pat Okoro", "period": None, "minute": "00:20"}]
    assert v["topics"][0]["points"][0] == {"text": "Friday ship", "minute": "00:01"}
    assert v["action_items"][0]["owner"] == "Mara Lind" and v["action_items"][0]["due"] == "Monday"


def test_the_served_shape_for_a_summary_from_another_platform(Sx):
    cid = _call("Cedar intro", "2026-11-09T10:00:00Z", summary="Larch agreed the pilot. Pat takes the budget.",
                action_items=[{"text": "Send the pilot plan", "owner": "Pat Okoro"}])["id"]
    v = calllist.view_unfiled(Sx, cid)                               # in no project yet
    assert v["kind"] == "platform" and v["written_by"] == "Summary from Larch Meet, not checked by CanonGraph"
    assert v["what"]["lines"][0].startswith("Larch agreed the pilot")
    assert v["action_items"][0]["text"] == "Send the pilot plan" and v["action_items"][0]["minute"] is None
    doc = calllist.file_many(Sx, [cid], "tidewater")["results"][0]["doc_id"]
    with Sx._bind_profile("tidewater"):
        assert summary.view(Sx, doc)["kind"] == "platform"           # still theirs once filed
        summary.generate(Sx, doc, None, "rules")                       # until the person has one written here
        assert summary.view(Sx, doc)["kind"] == "rules"


def test_a_tick_survives_a_rebuilt_summary_and_feeds_the_list_count(Sx):
    doc = _filed(Sx)
    with Sx._bind_profile("tidewater"):
        v = summary.view(Sx, doc)
        item = v["action_items"][0]["id"]
        summary.tick(Sx, doc, item, True)
        assert summary.view(Sx, doc)["action_items"][0]["done"] is True
        summary.generate(Sx, doc, None, "rules")                     # rebuilt
        again = summary.view(Sx, doc)["action_items"]
        assert next(a for a in again if a["id"] == item)["done"] is True
        with pytest.raises(ValueError):
            summary.tick(Sx, doc, "000000000000", True)
        summary.tick(Sx, doc, item, False)
        assert summary.view(Sx, doc)["action_items"][0]["done"] is False
    row = calllist.list_all(Sx)["calls"][0]
    assert row["has_summary"] is True and row["action_items_open"] == len(v["action_items"])
    with Sx._bind_profile("tidewater"):
        summary.tick(Sx, doc, item, True)
    assert calllist.list_all(Sx)["calls"][0]["action_items_open"] == len(v["action_items"]) - 1


def test_a_tick_on_an_unfiled_call_follows_it_into_the_project(Sx):
    cid = _call("Cedar intro", "2026-11-09T10:00:00Z")["id"]
    v = calllist.view_unfiled(Sx, cid)
    item = v["action_items"][0]["id"]
    calllist.tick_unfiled(Sx, cid, item, True)
    assert calllist.view_unfiled(Sx, cid)["action_items"][0]["done"] is True
    doc = calllist.file_many(Sx, [cid], "tidewater")["results"][0]["doc_id"]
    with Sx._bind_profile("tidewater"):
        got = summary.view(Sx, doc)["action_items"]
    assert next(a for a in got if a["id"] == item)["done"] is True


def test_an_unfiled_call_reads_like_a_filed_one(Sx):
    cid = _call("Cedar intro", "2026-11-09T10:00:00Z")["id"]
    from canongraph.calls import service
    got = service.get_call(Sx, "@" + cid, None, 200, False)
    assert got["title"] == "Cedar intro" and got["turns_total"] == 3 and got["lines"][0]["ts"]
    assert got["project"] is None and got["imported_from"]["platform"] == "Larch Meet"


# ── REST: the routes and their guards ────────────────────────────────────────────────────────

@pytest.fixture()
def client(Sx, monkeypatch):
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    c = TestClient(Sx.build_http_app())
    c.headers.update({"Authorization": "Bearer t"})
    return c


def test_the_routes_serve_the_list_file_unfile_and_tick(Sx, client):
    a = _call("Alder sync", "2026-11-02T10:00:00Z")["id"]
    r = client.get("/api/v1/calls/all?filed=not&limit=10")
    assert r.status_code == 200 and r.json()["total"] == 1 and r.json()["calls"][0]["id"] == a
    assert client.get("/api/v1/calls/all?filed=maybe").status_code == 400
    assert client.get("/api/v1/calls/all?since=yesterday").status_code == 400
    g = client.get("/api/v1/calls/get", params={"id": "@" + a})
    assert g.status_code == 200 and g.json()["title"] == "Alder sync"
    s = client.get("/api/v1/calls/summary", params={"id": "@" + a}).json()
    assert s["view"]["action_items"] and s["unfiled"] is True
    t = client.post("/api/v1/calls/summary/tick", json={"id": "@" + a, "item": s["view"]["action_items"][0]["id"], "done": True})
    assert t.status_code == 200
    assert client.post("/api/v1/calls/summary/tick", json={"id": "@" + a, "item": "x", "done": "yes"}).status_code == 400
    assert client.post("/api/v1/calls/file", json={"ids": [], "project": "tidewater"}).status_code == 400
    assert client.post("/api/v1/calls/file", json={"ids": [a]}).status_code == 400
    f = client.post("/api/v1/calls/file", json={"ids": [a, "dddddddddddd"], "project": "tidewater"})
    assert f.status_code == 200 and [x["ok"] for x in f.json()["results"]] == [True, False]
    doc = f.json()["results"][0]["doc_id"]
    sf = client.get("/api/v1/calls/summary", params={"id": doc, "project": "tidewater"}).json()
    assert sf["view"]["action_items"][0]["done"] is True              # the tick came along
    assert client.get("/api/v1/calls/get", params={"id": doc, "project": "nowhere"}).status_code == 404
    assert client.post("/api/v1/calls/unfile", json={"id": a}).status_code == 400
    u = client.post("/api/v1/calls/unfile", json={"id": a, "project": "tidewater"})
    assert u.status_code == 200 and u.json()["ok"]
    assert client.get("/api/v1/calls/all?filed=not").json()["total"] == 1


def test_the_new_writes_are_guarded_like_the_other_calls_posts(Sx, client, monkeypatch):
    monkeypatch.setenv("CG_READ_ONLY", "1")
    for path, body in (("/api/v1/calls/file", {"ids": ["aaaaaaaaaaaa"], "project": "tidewater"}),
                       ("/api/v1/calls/unfile", {"id": "aaaaaaaaaaaa", "project": "tidewater"}),
                       ("/api/v1/calls/summary/tick", {"id": "x", "item": "y", "done": True})):
        assert client.post(path, json=body).status_code == 403, path
    assert client.get("/api/v1/calls/all").status_code == 200


def test_manage_calls_serves_the_same_list(Sx):
    _call("Alder sync", "2026-11-02T10:00:00Z", "tidewater")
    _call("Cedar intro", "2026-11-09T10:00:00Z")
    got = importer.list_calls(Sx, None, None, 50)
    # cg216: the same list, kept to the projects an AI app may open from the open one
    assert [c["title"] for c in got["calls"]] == _titles(calllist.list_all(Sx, scope=calllist.projects_for_ai(Sx)))
    assert got["not_filed"] == 1


# ── a title the person typed ─────────────────────────────────────────────────────────────────

def test_the_person_can_retitle_a_call_in_a_project_and_one_that_waits(Sx):
    from canongraph.calls import service
    cid = _call("Cedar intro", "2026-11-09T10:00:00Z")["id"]
    calllist.set_title(Sx, "@" + cid, None, "  Cedar   intro, with the board ")
    assert calllist.list_all(Sx)["calls"][0]["title"] == "Cedar intro, with the board"
    assert service.get_call(Sx, "@" + cid, None, 5, False)["title"] == "Cedar intro, with the board"
    doc = calllist.file_many(Sx, [cid], "tidewater")["results"][0]["doc_id"]        # the title follows the call
    assert calllist.list_all(Sx)["calls"][0]["title"] == "Cedar intro, with the board"
    with Sx._bind_profile("tidewater"):
        assert service.get_call(Sx, doc, None, 5, False)["title"] == "Cedar intro, with the board"
    calllist.set_title(Sx, doc, "tidewater", "Board call")
    assert calllist.list_all(Sx)["calls"][0]["title"] == "Board call"
    calllist.set_title(Sx, doc, "tidewater", "")                                  # back to the call's own
    assert calllist.list_all(Sx)["calls"][0]["title"] == "Cedar intro"
    with pytest.raises(sorting.SortError):
        calllist.set_title(Sx, doc, "tidewater", "x" * 141)


def test_the_title_route_is_guarded(Sx, client, monkeypatch):
    cid = _call("Cedar intro", "2026-11-09T10:00:00Z")["id"]
    assert client.post("/api/v1/calls/title", json={"id": "@" + cid, "title": "New name"}).status_code == 200
    assert client.get("/api/v1/calls/all").json()["calls"][0]["title"] == "New name"
    assert client.post("/api/v1/calls/title", json={"id": "@" + cid}).status_code == 400
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert client.post("/api/v1/calls/title", json={"id": "@" + cid, "title": "x"}).status_code == 403


def test_failed_calls_of_one_project_each_have_their_own_key(Sx):
    # cg365: every call with no document yet, in a project, had the key "<project>/None"; several of
    # them under one key stopped the Calls screen from drawing.
    now = time.time()
    with jobs._LOCK:
        for n, jid in enumerate(("cccccccccccc", "dddddddddddd", "eeeeeeeeeeee")):
            jobs._JOBS[jid] = {"id": jid, "name": f"Larch {n}", "state": "failed", "error": "no audio",
                               "created_at": now - n, "profile": "tidewater", "call_title": f"Larch {n}", "origin": "calls"}
        jobs._JOBS["ffffffffffff"] = {"id": "ffffffffffff", "name": "Alder live", "state": "transcribing",
                                      "created_at": now, "profile": "tidewater", "call_title": "Alder live", "origin": "calls"}
    calls = calllist.list_all(Sx)["calls"]
    keys = [c["key"] for c in calls]
    assert len(keys) == len(set(keys))
    mine = [c for c in calls if c["title"].startswith(("Larch", "Alder live"))]
    assert len(mine) == 4 and all(c["key"] == "@" + c["id"] and c["project"] == "tidewater" for c in mine)
    assert not any(k.endswith("/None") for k in keys)
