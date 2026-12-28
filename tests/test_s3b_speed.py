"""s3b: speed changes on the engine routes. Each one must return exactly what the old code did,
and must follow the data when the data changes."""
import pytest


CSV_A = ("Customer,Segment,ARR\nLarch Co,Gold,1200\nAlder Co,Silver,85\nSorrel Co,Gold,900\n")
CSV_B = ("Region,Units\nNorth,10\nSouth,20\n")


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("CG_TOPOLOGY", "topologies/universal.yaml")
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_READ_ONLY", "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    S._reset_backend()
    (tmp_path / "larch.csv").write_text(CSV_A)
    (tmp_path / "birch.csv").write_text(CSV_B)
    yield S, tmp_path
    S._reset_backend()


# ── item 1: /tables ──────────────────────────────────────────────────────────────────────────

def test_tables_one_document_lists_the_catalogue_once_and_matches_the_old_answer(mem, monkeypatch):
    from canongraph.tabular import rest, service
    S, d = mem
    S.ingest_file(str(d / "larch.csv"))
    S.ingest_file(str(d / "birch.csv"))
    st = S._store()
    docs = sorted({t["doc_id"] for t in service.list_tables(st)})
    assert len(docs) == 2
    calls = []
    real = service.list_tables
    monkeypatch.setattr(service, "list_tables", lambda s, doc_id=None: (calls.append(doc_id),
                                                                       real(s, doc_id))[1])
    for doc in docs:
        calls.clear()
        new = rest.list_catalogue(st, doc)
        assert calls == [doc], "only this document's tables are read"
        calls.clear()
        old = rest.list_catalogue_uncached(st, doc)
        assert calls == [doc, None]
        assert new == old and new["tables"]


def test_tables_whole_catalogue_equals_old_and_is_reused_until_the_data_moves(mem, monkeypatch):
    from canongraph.tabular import rest, service
    S, d = mem
    S.ingest_file(str(d / "larch.csv"))
    st = S._store()
    assert rest.list_catalogue(st) == rest.list_catalogue_uncached(st)
    n = []
    real = service.preview_rows
    monkeypatch.setattr(service, "preview_rows", lambda *a, **k: (n.append(1), real(*a, **k))[1])
    again = rest.list_catalogue(st)
    assert n == [], "same signature: served from the kept answer, no preview read"
    # the data changes: a second file
    S.ingest_file(str(d / "birch.csv"))
    after = rest.list_catalogue(st)
    assert n, "the signature moved: read again"
    assert len(after["tables"]) == len(again["tables"]) + 1
    assert after == rest.list_catalogue_uncached(st)
    # a rewrite (redaction) removes a document's tables from the answer
    doc = after["tables"][0]["doc_id"]
    S.redact(doc_id=doc)
    gone = rest.list_catalogue(st)
    assert all(t["doc_id"] != doc for t in gone["tables"])
    assert gone == rest.list_catalogue_uncached(st)


def test_tables_route_matches_the_old_listing(mem, monkeypatch):
    from starlette.testclient import TestClient
    from canongraph.tabular import rest
    S, d = mem
    S.ingest_file(str(d / "larch.csv"))
    monkeypatch.setenv("CG_AUTH_TOKEN", "tok")
    h = {"Authorization": "Bearer tok"}
    c = TestClient(S.build_http_app())
    body = c.get("/api/v1/tables", headers=h).json()
    assert body == rest.list_catalogue_uncached(S._store())
    doc = body["tables"][0]["doc_id"]
    assert c.get("/api/v1/tables", params={"doc_id": doc}, headers=h).json() == \
        rest.list_catalogue_uncached(S._store(), doc)


# ── item 2: /imports ─────────────────────────────────────────────────────────────────────────

_REPORTS = [
    ("d01", {"proposals": 4, "auto_accepted": 2, "extra": {"big": list(range(50))}}),
    ("d02", {"proposals": 0, "auto_accepted": 0}),
    ("d03", {"proposals": True, "auto_accepted": False}),
    ("d04", {"proposals": None, "auto_accepted": None}),
    ("d05", {"proposals": "many", "auto_accepted": "a \"quoted\" é text"}),
    ("d06", {"proposals": {"n": 3}, "auto_accepted": [1, 2]}),
    ("d07", {"proposals": 2.5, "auto_accepted": 1.0}),
    ("d08", {"proposals": 12345678901234567890, "auto_accepted": 1}),
    ("d09", {"other": 1}),
    ("d10", [1, 2, 3]),
    ("d11", "just text"),
    ("d12", None),
    ("d13", {"proposals": 7}),
    ("d14", {"auto_accepted": 9}),
]


def _jobs_with_raw(tmp_path):
    from canongraph.extraction_jobs import JobStore
    js = JobStore(str(tmp_path / "jobs.sqlite"))
    for i, (doc, rep) in enumerate(_REPORTS):
        js.mark(doc, "v1", ["done", "failed", "done", "running"][i % 4],
                reason=None if i % 3 else "Read in part: Larch", report=rep)
    # reports that are not valid JSON, empty, or absent are written raw
    for doc, raw in (("d15", "{not json"), ("d16", ""), ("d17", None)):
        js.mark(doc, "v1", "done")
        js._exec("UPDATE extraction_job SET report=? WHERE doc_id=?", (raw, doc))
    return js


def test_imports_job_view_gives_the_same_item_as_the_full_decode(tmp_path):
    from canongraph import import_queue as IQ
    js = _jobs_with_raw(tmp_path)
    docs = [d for d, _ in _REPORTS] + ["d15", "d16", "d17", "d99-no-job"]
    old = {j["doc_id"]: j for j in js.jobs_for(docs)}
    new = {j["doc_id"]: j for j in js.jobs_view(docs)}
    assert set(old) == set(new) == set(docs) - {"d99-no-job"}
    for on in (True, False):
        for st in ("searchable", "unchanged"):
            for d in docs:
                row = {"import_id": 1, "path": "p", "name": "n", "doc_id": d, "state": st}
                assert IQ.item_view(row, new, on) == IQ.item_view(row, old, on), d


def test_imports_job_view_follows_the_data(tmp_path):
    js = _jobs_with_raw(tmp_path)
    first = {j["doc_id"]: j for j in js.jobs_view(["d01"])}["d01"]
    assert first["report"]["proposals"] == 4
    js.mark("d01", "v2", "done", report={"proposals": 11, "auto_accepted": 5})
    again = {j["doc_id"]: j for j in js.jobs_view(["d01"])}["d01"]
    assert (again["report"]["proposals"], again["report"]["auto_accepted"]) == (11, 5)


def test_imports_snapshot_matches_the_old_snapshot_and_the_route_uses_the_light_lane(mem, monkeypatch):
    from starlette.testclient import TestClient
    from canongraph import import_queue as IQ, lanes
    S, d = mem
    S.ingest_file(str(d / "larch.csv"))
    js = S._job_store()
    js.add_imports([str(d / "larch.csv"), str(d / "birch.csv")])
    rows = js.imports(0)
    ids = [r["import_id"] for r in rows]
    new = IQ.snapshot(S, 0, None, None)
    # the old answer: the same snapshot with the whole-job read
    monkeypatch.setattr(type(js), "jobs_view", lambda self, ids_: self.jobs_for(ids_))
    old = IQ.snapshot(S, 0, None, None)
    monkeypatch.undo()
    for k in ("items", "counts", "total"):
        assert new[k] == old[k]
    assert ids
    seen = []
    real = lanes.light

    async def spy(fn, *a, **k):
        seen.append(fn.__name__)
        return await real(fn, *a, **k)
    monkeypatch.setattr(lanes, "light", spy)
    monkeypatch.setenv("CG_AUTH_TOKEN", "tok")
    c = TestClient(S.build_http_app())
    r = c.get("/api/v1/imports", headers={"Authorization": "Bearer tok"})
    assert r.status_code == 200 and r.json()["items"] == new["items"]
    assert "snapshot" in seen


# ── item 3: the documents page ───────────────────────────────────────────────────────────────

def _old_findings(s, ids):
    """The findings count exactly as documents_page computed it before s3b."""
    import json
    findings = {d: {"pending": 0, "accepted": 0, "rejected": 0} for d in ids}
    want = set(ids)
    for r in s.query("SELECT status, evidence FROM proposal"):
        ev = r["evidence"]
        if isinstance(ev, str):
            try:
                ev = json.loads(ev)
            except ValueError:
                ev = []
        for did in {e.get("doc_id") for e in ev or [] if isinstance(e, dict)} & want:
            st = r["status"] if r["status"] in ("pending", "accepted", "rejected") else "pending"
            findings[did][st] += 1
    return findings


def _docs_project(S, d, n=5):
    for i in range(n):
        (d / f"note{i}.md").write_text(f"# Larch note {i}\n\nAlder owns piece {i}. " + ("Sorrel. " * 300 * (i + 1)))
        S.ingest_file(str(d / f"note{i}.md"))
    ids = [x["doc_id"] for x in S.list_documents(limit=50)["documents"]]
    assert len(ids) == n
    return sorted(ids)


def _propose(S, ids, name, conf=0.3):
    return S.propose(origin="document_extraction",
                     change={"kind": "entity", "entity_type": "organization",
                             "properties": {"name": name}},
                     evidence=[{"doc_id": i, "chunk_id": "c-" + i} for i in ids], confidence=conf)


def test_documents_page_rows_equal_the_per_row_reads(mem):
    S, d = mem
    ids = _docs_project(S, d)
    s = S._store()
    p1 = _propose(S, [ids[0], ids[1], ids[0]], "Birch One")["proposal_id"]
    _propose(S, [ids[1]], "Birch Two")
    p3 = _propose(S, [ids[2]], "Birch Three")["proposal_id"]
    S.reject_proposal(p3, reason="no")
    # unusual evidence shapes written straight into the projection
    for pid, ev, st in (("w1", "{not json", "pending"), ("w2", '{"doc_id": "%s"}' % ids[3], "pending"),
                        ("w3", '[{"doc_id": "%s"}, 5, "x", {"doc_id": 7}]' % ids[3], "weird"),
                        ("w4", "[]", "pending")):
        with s._lock:
            s._conn.execute("INSERT INTO proposal (proposal_id, origin, status, change, evidence) "
                            "VALUES (?, 'drift', ?, '{}', ?)", (pid, st, ev))
    page = S.documents_page(None, None, 50, None)
    got = {x["doc_id"]: x["findings"] for x in page["documents"]}
    exp = _old_findings(s, [x["doc_id"] for x in page["documents"]])
    assert {k: {a: b for a, b in v.items() if a != "total"} for k, v in got.items()} == exp
    assert sum(sum(v.values()) for v in exp.values()) >= 5 and exp[ids[3]]["pending"] == 1
    # the rest of each row equals the per-row reads the old code made
    for x in page["documents"]:
        vs = s.document_versions(x["doc_id"])
        assert x["document_version_id"] == vs[-1]["document_version_id"]
        assert x["chunk_count"] == len(s.document_chunks(x["document_version_id"])) > 0
        row = s.query("SELECT parser, page_count FROM document_version WHERE document_version_id=%s",
                      (x["document_version_id"],))[0]
        assert (x["parser"], x["page_count"]) == (row["parser"], row["page_count"])
    assert p1


def test_documents_page_findings_follow_new_proposals_and_verdicts(mem):
    S, d = mem
    ids = _docs_project(S, d, 3)
    s = S._store()
    before = {x["doc_id"]: x["findings"]["total"] for x in S.documents_page(None, None, 50, None)["documents"]}
    assert set(before.values()) == {0}
    pid = _propose(S, [ids[0]], "Rowan One")["proposal_id"]
    mid = {x["doc_id"]: x["findings"] for x in S.documents_page(None, None, 50, None)["documents"]}
    assert mid[ids[0]]["pending"] == 1 and mid[ids[1]]["total"] == 0
    S.reject_proposal(pid, reason="no")
    after = {x["doc_id"]: x["findings"] for x in S.documents_page(None, None, 50, None)["documents"]}
    assert after[ids[0]]["rejected"] == 1 and after[ids[0]]["pending"] == 0
    S.redact(doc_id=ids[1])
    gone = {x["doc_id"] for x in S.documents_page(None, None, 50, None)["documents"]}
    assert ids[1] not in gone
    assert {k: {a: b for a, b in v["findings"].items() if a != "total"} for k, v in
            ((x["doc_id"], x) for x in S.documents_page(None, None, 50, None)["documents"])} == \
        _old_findings(s, sorted(gone))


def test_documents_page_reads_do_not_grow_with_the_page(mem):
    S, d = mem
    _docs_project(S, d, 6)
    s = S._store()
    counts = []
    real = type(s).query

    def run(limit):
        n = []

        def spy(self, sql, params=()):
            n.append(sql.split("FROM")[-1].strip()[:30] if "FROM" in sql else sql[:20])
            return real(self, sql, params)
        type(s).query = spy
        try:
            S.documents_page(None, None, limit, None)
        finally:
            type(s).query = real
        return len(n)
    counts = [run(1), run(6)]
    assert counts[1] - counts[0] <= 1, counts          # no read per extra row
