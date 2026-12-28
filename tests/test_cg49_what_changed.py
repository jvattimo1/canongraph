"""cg49 — what changed when documents arrive (canongraph/changes.py), on FICTIONAL documents.

Import 1: an IT cost plan v1 (run-rate $6.4M, one-off cost $7.7M). Import 2: plan v2 (run-rate
$6.9M, one-off unchanged) and an advisor's review ($7.3M run-rate, $11.2M one-off). The import-2
digest must list exactly: v2 as a newer version of v1, the advisor review as new, the run-rate
change 6.4 -> 6.9 (both cited), the advisor's two different views (explained, not errors), one
figure that agrees — and nothing about v1's replaced values.
"""
import re
import time

import pytest
from starlette.testclient import TestClient

from canongraph import changes as CH

V1 = ("Project Kestrel - IT cost plan v1, February 2026\n\n"
      "The annual IT run-rate is $6.4M for the standalone organisation.\n\n"
      "The one-off cost is $7.7M.")
V2 = ("Project Kestrel - IT cost plan v2, March 2026\n\n"
      "The annual IT run-rate is $6.9M for the standalone organisation.\n\n"
      "The one-off cost is $7.7M.")
ADV = ("Project Kestrel - Advisor review by Brightline Advisory, March 2026\n\n"
       "Brightline Advisory prepared this review for the buyer.\n\n"
       "The single base case is $7.3 million of technology operating expense.\n\n"
       "The one-off cost is estimated at $11.2 million.")


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    import canongraph.server as Srv
    P.create_profile("wc", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("wc")
    Srv._reset_backend()
    Srv.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": n,
                 "payload": {"properties": {"name": n}}}
                for n in ("Northwind Foods", "Brightline Advisory")])
    yield Srv
    Srv._reset_backend()


@pytest.fixture()
def two_imports(S):
    from canongraph import subject_links as SL
    S.ingest_document("IT cost plan v1.md", V1, source="IT cost plan v1.md")
    SL.confirm(S, "Northwind Foods", ["Project Kestrel"], actor="joe")
    h1 = CH._head(S._store())
    time.sleep(2.1)                    # log timestamps are whole seconds
    S.ingest_document("IT cost plan v2.md", V2, source="IT cost plan v2.md")
    S.ingest_document("Advisor review.md", ADV, source="Advisor review.md")
    S.set_document_type("Advisor review.md", "advisor_analysis")
    return h1


def _by_kind(out):
    got = {}
    for line in out["lines"]:
        got.setdefault(line["kind"], []).append(line)
    return got


def test_the_second_import_lists_exactly_the_expected_changes(S, two_imports):
    """DELIBERATE-BREAK (applied, failed, restored): `_replaced` returning nothing — the advisor's
    figures were also listed against v1's replaced $6.4M / one-off values."""
    out = CH.what_changed(S, since=two_imports)
    k = _by_kind(out)
    assert sorted(k) == ["agree", "changed", "explained", "new_document", "updated_document"], k
    assert [d["name"] for d in out["documents"]] == ["IT cost plan v2", "Advisor review"]
    upd = k["updated_document"][0]
    assert upd["doc_id"] == "IT cost plan v2.md" and upd["replaces"] == "IT cost plan v1.md"
    assert "newer version of IT cost plan v1" in upd["text"]
    assert k["new_document"][0]["doc_id"] == "Advisor review.md"

    (ch,) = k["changed"]
    assert (ch["old"], ch["new"]) == (6.4e6, 6.9e6)
    assert ch["measure"] == "it_run_rate_cost"
    assert [c["doc_id"] for c in ch["citations"]] == ["IT cost plan v2.md", "IT cost plan v1.md"]
    assert ch["text"].startswith("Northwind Foods’ IT run-rate cost is now $6.9M (IT cost plan "
                                 "v2, Mar 2026, line 3), up from $6.4M (IT cost plan v1, "
                                 "Feb 2026, line 3)"), ch["text"]

    ex = sorted(k["explained"], key=lambda l: l["measure"])
    assert [(l["measure"], l["class"]) for l in ex] == [
        ("it_run_rate_cost", "different_view"), ("one_time_separation_cost", "different_view")]
    assert all(l["citations"][0]["doc_id"] == "Advisor review.md" for l in ex)
    assert all(l["citations"][1]["doc_id"] == "IT cost plan v2.md" for l in ex)
    assert "Independent analysis (advisor) says $7.3 million" in ex[0]["text"]
    assert "two views, not an error" in ex[0]["text"]
    assert out["counts"]["agree"] == 1             # the one-off cost v1 = v2
    # nothing compares a new figure with v1's REPLACED values
    for line in out["lines"]:
        if line["kind"] in ("explained", "conflict"):
            assert all(c["doc_id"] != "IT cost plan v1.md" for c in line["citations"]), line
    # ranked: the change before the explained views before the documents
    kinds = [l["kind"] for l in out["lines"]]
    assert kinds.index("changed") < kinds.index("explained") < kinds.index("updated_document")


def test_imports_are_runs_of_arrivals_and_each_has_its_own_change_set(S, two_imports):
    got = CH.list_imports(S, gap_s=1)
    assert [[d["name"] for d in i["documents"]] for i in got["imports"]] == [
        ["IT cost plan v2", "Advisor review"], ["IT cost plan v1"]]
    first = got["imports"][1]
    assert [l["kind"] for l in first["lines"]] == ["new_document"]
    one = CH.what_changed(S, import_id=got["imports"][0]["import_id"], gap_s=1)
    assert [l["text"] for l in one["lines"]] == [
        l["text"] for l in CH.what_changed(S, since=two_imports)["lines"]]
    assert CH.what_changed(S, import_id="imp:999999")["code"] == "not_found"
    assert CH.what_changed(S, since=CH._head(S._store()))["nothing_new"] is True


def test_the_change_set_is_the_same_after_a_rebuild(S, two_imports):
    """Replay == incremental: the digest reads projections only."""
    before = CH.what_changed(S, since=two_imports)
    S._projector().rebuild_from_log(floor=S._demote_floor())
    S._reset_backend()
    after = CH.what_changed(S, since=two_imports)
    assert [l["text"] for l in after["lines"]] == [l["text"] for l in before["lines"]]
    assert after["counts"] == before["counts"]


def test_wording_is_plain_and_every_figure_is_cited(S, two_imports):
    out = CH.what_changed(S, since=two_imports)
    for line in out["lines"]:
        low = line["text"].lower()
        for word in CH._JARGON:
            assert not re.search(rf"\b{re.escape(word)}\b", low), (word, line["text"])
        if line["kind"] in ("changed", "conflict", "explained", "new_figure"):
            assert line["citations"], line
            for c in line["citations"]:
                assert c["document"] and c["locator"] and c["date"], c
                assert CH.cite_text(c) in line["text"], (c, line["text"])
    assert out["text"].startswith("What changed with 2 documents (IT cost plan v2, Advisor review)")


def test_table_figures_changed_and_new(S):
    """An UPDATED file (the same document, version 2) whose table restates a figure: the new
    version's row retires the old one -> "now X, up from Y"; a figure the memory never held -> a
    new figure.

    DELIBERATE-BREAK (applied, failed, restored): `change_set` not reading `superseded_by` — the
    ARR change was missing."""
    from canongraph.observations import service as OS
    s = S._store()
    sid = s.find_endpoint_id("organization", "Northwind Foods")

    def put(text, rows):
        S.ingest_document("Metrics pack.md", text, source="Metrics pack.md")
        ver = s.document_versions("Metrics pack.md")[-1]["document_version_id"]
        with s.write_lock():
            for measure, value, cell, extra in rows:
                OS.record_observation(s, sid, measure, "FY2025", "actual", value,
                                      source={"doc_id": "Metrics pack.md", "cell": cell,
                                              "quote": f"{measure} {value}",
                                              "document_version_id": ver},
                                      extractor="table", **extra)
    put("Northwind Metrics pack, January 2026\n\nARR table.",
        [("ARR", 12.0, "Summary!C4", {"scale": "m", "currency": "USD"})])
    h = CH._head(s)
    put("Northwind Metrics pack, February 2026\n\nARR table, restated.",
        [("ARR", 13.5, "Summary!C4", {"scale": "m", "currency": "USD"}),
         ("headcount", 140, "Summary!C9", {})])
    out = CH.what_changed(S, since=h)
    k = _by_kind(out)
    assert [l["text"] for l in k["updated_document"]] == ["New version of Metrics pack (Feb 2026)."]
    (ch,) = k["changed"]
    assert (ch["old"], ch["new"]) == (12.0, 13.5)
    assert ch["text"].startswith("Northwind Foods’ ARR for FY2025 is now $13.5M (Metrics pack, "
                                 "Feb 2026, Summary!C4), up from $12M (Metrics pack, Jan 2026, "
                                 "Summary!C4)"), ch["text"]
    (nf,) = k["new_figure"]
    assert "headcount for FY2025 is 140 (Metrics pack, Feb 2026, Summary!C9)" in nf["text"], nf
    assert out["counts"]["new_figures"] == 1
    assert "conflict" not in k


def test_rest_and_mcp(S, two_imports):
    client = TestClient(S.build_rest_app())
    r = client.get(f"/v1/what-changed?since={two_imports}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert {l["kind"] for l in body["lines"]} >= {"changed", "explained"}
    assert body["head_event_id"] >= two_imports
    r = client.get("/v1/what-changed/imports?limit=5")
    assert r.status_code == 200 and r.json()["imports"], r.text
    assert client.get("/v1/what-changed?import=imp:999999").status_code == 404
    assert client.get("/v1/what-changed?since=not-a-date").status_code == 400
    from canongraph import lanes
    assert lanes.is_heavy("GET", "/api/v1/what-changed")
    assert lanes.is_heavy("GET", "/api/v1/what-changed/imports")
    out = S.what_changed(since=str(two_imports))
    assert "is now $6.9M (IT cost plan v2" in out["text"] and out["notice"]
    assert S.what_changed(since="garbage")["code"] == "invalid_request"
