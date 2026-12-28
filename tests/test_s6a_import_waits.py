"""s6a - less work during an import, same answers. Invented data only (Larch, Alder, Birch...).

(F1 - stopping a refresher nobody reads - was dropped after review: the first read after a stop got an old value.)
F5  what-changed and what-changed-imports read the arrivals and the context once per log state
F8  the recall-check fingerprint is read once per log state
O3  the calls list reads the titles file once per list, not once per row
(F11 - the families compute inside the import's write transaction - is NOT changed; see the report.)

Every speed change is checked against the old computation, kept reachable: `_reuse=False`,
`fingerprint_uncached`, `_title_of` without `titles`.
"""
import json
import threading
import time

import pytest

from canongraph import lastgood


# ── real store helpers ───────────────────────────────────────────────────────────────────────

DOC_A = ("Larch plan v1, February 2026\n\nThe annual IT run-rate is $6.4M for the standalone "
         "organisation.\n\nThe one-off cost is $7.7M.")
DOC_B = ("Larch plan v2, March 2026\n\nThe annual IT run-rate is $6.9M for the standalone "
         "organisation.\n\nThe one-off cost is $7.7M.")
DOC_C = ("Alder review, March 2026\n\nThe single base case is $7.3 million of technology "
         "operating expense.\n\nThe one-off cost is estimated at $11.2 million.")


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    import canongraph.server as Srv
    P.create_profile("s6a", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("s6a")
    Srv._reset_backend()
    yield Srv
    Srv._reset_backend()


# ── F5 ───────────────────────────────────────────────────────────────────────────────────────

def _same_digests(S, CH):
    a = CH.list_imports(S, 10)
    b = CH.list_imports(S, 10, _reuse=False)
    assert json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)
    c = CH.what_changed(S, None, None, 25, False)
    d = CH.what_changed(S, None, None, 25, False, _reuse=False)
    assert json.dumps(c, sort_keys=True, default=str) == json.dumps(d, sort_keys=True, default=str)
    return a


def test_f5_digests_equal_the_old_computation_across_import_delete_reimport(S):
    from canongraph import changes as CH
    assert _same_digests(S, CH)["imports"] == []
    S.ingest_document("plan v1.md", DOC_A, source="plan v1.md")
    first = _same_digests(S, CH)
    assert [d["name"] for d in first["imports"][0]["documents"]] == ["plan v1"]
    S.ingest_document("plan v2.md", DOC_B, source="plan v2.md")
    S.ingest_document("review.md", DOC_C, source="review.md")
    _same_digests(S, CH)
    S.forget_document("review.md")
    gone = _same_digests(S, CH)
    assert "review" not in [d["name"] for i in gone["imports"] for d in i["documents"]]
    S.ingest_document("review.md", DOC_C, source="review.md")
    back = _same_digests(S, CH)
    assert "review" in [d["name"] for i in back["imports"] for d in i["documents"]]


def test_f5_the_arrivals_and_context_are_read_once_per_log_state(S, monkeypatch):
    from canongraph import changes as CH
    S.ingest_document("plan v1.md", DOC_A, source="plan v1.md")
    S.ingest_document("plan v2.md", DOC_B, source="plan v2.md")
    seen = {"arrivals": 0, "ctx": 0}
    real_arr, real_init = CH.arrivals, CH._Ctx.__init__

    def arr(store):
        seen["arrivals"] += 1
        return real_arr(store)

    def init(self, *a, **k):
        seen["ctx"] += 1
        return real_init(self, *a, **k)
    monkeypatch.setattr(CH, "arrivals", arr)
    monkeypatch.setattr(CH._Ctx, "__init__", init)

    def both(**kw):
        CH.list_imports(S, 10, **kw)
        CH.what_changed(S, None, None, 25, False, **kw)
    both(_reuse=False)
    before = dict(seen)
    seen.update(arrivals=0, ctx=0)
    both()
    both()                                       # a second round at the same log state
    assert before == {"arrivals": 2, "ctx": 2}
    assert seen == {"arrivals": 1, "ctx": 1}, seen
    S.ingest_document("review.md", DOC_C, source="review.md")     # the log moved: read anew
    both()
    assert seen == {"arrivals": 2, "ctx": 2}, seen


# ── F8 ───────────────────────────────────────────────────────────────────────────────────────

def test_f8_the_fingerprint_equals_the_old_one_and_is_computed_once_per_log_state(S, monkeypatch):
    from canongraph import recallcheck as RC
    store = S._store()
    n = [0]
    real = RC.fingerprint_uncached

    def counted(st):
        n[0] += 1
        return real(st)
    monkeypatch.setattr(RC, "fingerprint_uncached", counted)

    def check():
        got = RC.fingerprint(S._store())
        assert got == real(S._store())
        return got
    seen = [check()]
    S.ingest_document("plan v1.md", DOC_A, source="plan v1.md")
    seen.append(check())
    S.ingest_document("review.md", DOC_C, source="review.md")
    seen.append(check())
    S.forget_document("review.md")
    seen.append(check())
    S.ingest_document("review.md", DOC_C, source="review.md")
    seen.append(check())
    assert seen[1] != seen[0] and seen[2] != seen[1] and seen[3] == seen[1]
    n[0] = 0
    for _ in range(20):                          # nothing moved: 20 GET /recall_check, 0 recomputes
        RC.fingerprint(S._store())
    assert n[0] == 0
    # the old way did the whole read every time
    for _ in range(20):
        RC.fingerprint_uncached(store)
    assert n[0] == 20


# ── O3 ───────────────────────────────────────────────────────────────────────────────────────

class _Res:
    data_dir = "unused"
    name = "s6a"


class _FakeS:
    def __init__(self, docs):
        self.docs = docs

    def _store(self):
        return object()

    def _resolved(self):
        return _Res()

    def _link_dictionary(self):
        return {}


def test_o3_the_titles_file_is_read_once_per_list(monkeypatch):
    from canongraph.calls import calllist, service
    docs = [{"doc_id": f"call-{i}", "source": f"call-{i}.vtt",
             "extraction_meta": {"call": {"title": f"Alder sync {i}", "participants": [],
                                          "format": "vtt"}}}
            for i in range(40)]
    monkeypatch.setattr(service, "person_call_documents", lambda store, name: docs)
    monkeypatch.setattr(service, "_dates", lambda store: {})
    reads = [0]

    def titles_of(data_dir):
        reads[0] += 1
        return {"call-3": "Birch, renamed"}
    monkeypatch.setattr(calllist, "titles_of", titles_of)
    S = _FakeS(docs)
    new = service.list_calls(S, None, 100)
    assert reads[0] == 1                                  # was one read per row: 40
    reads[0] = 0
    old = [service._row(S, None, d, {}, {}) for d in docs]        # the old per-row path
    assert reads[0] == len(docs)
    assert [r["title"] for r in old] == [r["title"] for r in sorted(
        new["calls"], key=lambda r: docs.index(next(d for d in docs if d["doc_id"] == r["doc_id"])))]
    assert {r["doc_id"]: r["title"] for r in new["calls"]}["call-3"] == "Birch, renamed"
    assert new["total"] == 40
