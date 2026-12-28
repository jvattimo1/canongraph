"""cg249 - the sample project: one click gives a first-time person a full, cited Overview of an invented
data room, with no model call, no Reading switch and no consent record; it says it is a sample; Reading
cannot be switched on for it; a document of the person's own cannot be added; deleting it is an ordinary
project delete; nothing of the evaluation's key beyond the answers is in the bundle."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time

import pytest
from starlette.testclient import TestClient

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKEN = "cg249-token"
PY = sys.executable


def _build(out):
    env = dict(os.environ, PYTHONPATH=REPO)
    p = subprocess.run([PY, "-m", "sampleroom.bundle", "--out", str(out)], cwd=REPO, env=env,
                       capture_output=True, text=True, timeout=600)
    assert p.returncode == 0, p.stderr[-2000:]
    return os.path.join(str(out), "sample-project")


def _digest(root):
    out = {}
    for d, _s, fs in os.walk(root):
        for f in fs:
            p = os.path.join(d, f)
            out[os.path.relpath(p, root)] = hashlib.sha256(open(p, "rb").read()).hexdigest()
    return out


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    return _build(tmp_path_factory.mktemp("bundle"))


# ── the bundle ────────────────────────────────────────────────────────────────────────────

def test_the_bundle_is_deterministic_and_under_two_megabytes(bundle, tmp_path):
    again = _build(tmp_path)
    assert _digest(bundle) == _digest(again)
    assert sum(os.path.getsize(os.path.join(d, f)) for d, _s, fs in os.walk(bundle) for f in fs) < 2_000_000


def test_nothing_of_the_key_beyond_the_answers_ships(bundle):
    names = sorted(os.listdir(os.path.join(bundle, "files")))
    assert "answer_key.json" not in names and len(names) >= 18
    assert sorted(os.listdir(bundle)) == ["answers.json", "files"]
    doc = json.load(open(os.path.join(bundle, "answers.json")))
    assert set(doc) == {"answers", "company", "files", "version"}
    allowed = {"id", "value", "unit", "period", "basis", "scope", "date", "name", "role", "org", "quote", "fields"}
    n = 0
    for fname, rows in doc["answers"].items():
        assert fname in names
        for a in rows:
            n += 1
            assert set(a) <= allowed and a.get("quote")
    assert n > 100
    text = open(os.path.join(bundle, "answers.json")).read()
    for word in ("must_not", "injection", "traps", "needle", "tolerated"):
        assert word not in text


# ── the click ─────────────────────────────────────────────────────────────────────────────

@pytest.fixture()
def api(tmp_path, monkeypatch, bundle):
    stage = tmp_path / "staging"
    stage.mkdir()
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    monkeypatch.setenv("CG_IMPORT_STAGING", str(stage))
    monkeypatch.setenv("CG_SAMPLE_DIR", bundle)
    monkeypatch.setenv("CG_SPOTTER", "off")
    monkeypatch.setenv("CG_AUTH_TOKEN", TOKEN)
    monkeypatch.setenv("CG_OVERVIEW_EVERY_S", "1")
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY", "CG_TOKENS",
              "CG_EXTRACTION_MODE"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph import profile as P, reading
    from canongraph.overview import factsheet as F
    sent = []

    def boom(prompt, model, budget):
        sent.append(prompt)
        raise AssertionError("a prompt was sent to a model")
    monkeypatch.setattr(F, "CALLER", boom)
    monkeypatch.setattr(reading, "CALLER", boom)
    P.create_profile("Mine")
    P.set_active_profile("Mine")
    S._reset_backend()
    client = TestClient(S.build_http_app())
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    yield client, S, sent, tmp_path
    S._reset_backend()


def _drain(S, name, timeout=120.0):
    from canongraph import import_queue as Q
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        with S._bind_profile(name):
            pending = S._job_store().imports_pending()
        if not pending and not Q.readers_alive():
            return
        time.sleep(0.05)
    raise AssertionError("the sample's import never settled")


def _click(client, S):
    r = client.post("/api/v1/sample")
    assert r.status_code == 200, r.text
    name = r.json()["name"]
    _drain(S, name)
    from canongraph import profile as P
    P.set_active_profile(name)
    S._reset_backend()
    from canongraph.overview import view
    view.build_now(S)
    return r.json(), client.get("/api/v1/overview").json()


def test_the_click_makes_a_project_imports_every_file_and_shows_a_full_cited_overview(api, bundle):
    client, S, sent, _ = api
    assert client.get("/api/v1/sample").json()["name"] is None
    made, ov = _click(client, S)
    assert made["name"] == "Sample-Linden" and made["queued"] == len(os.listdir(os.path.join(bundle, "files")))
    docs = {d["doc_id"] for d in S._store().current_documents()}
    assert docs == set(os.listdir(os.path.join(bundle, "files")))
    rows = client.get("/api/v1/profiles").json()["profiles"]
    assert [p["name"] for p in rows if p.get("sample")] == ["Sample-Linden"]
    assert client.get("/api/v1/sample").json()["name"] == "Sample-Linden"
    # no model call, no consent record, no daily-limit use
    assert sent == []
    assert ov["header"]["state"] == "ready" and ov["counts"]["calls"] == 0
    from canongraph.overview import factsheet as F
    store = F.store_of(S)
    assert F.calls_today(store) == 0
    st = client.get("/api/v1/reading/settings").json()
    assert not st["sent"], st["sent"]
    # the facts are the first room's, each cited
    counts = {k: len(ov.get(k) or []) for k in ("technology", "locations", "customers", "products", "people", "vendors")}
    print("OVERVIEW COUNTS", counts, "tiles", len(ov["tiles"]))
    assert len(ov["tiles"]) >= 6
    cited = [t for t in ov["tiles"] if t.get("fact")]
    assert len(cited) >= 4 and all(t["fact"]["source"]["quote"] and t["fact"]["source"]["document"] for t in cited)
    assert counts["technology"] == 52 and counts["vendors"] == 23 and counts["customers"] >= 15
    assert "Linden" in (ov["at_a_glance"].get("name") or "") and ov["one_line"]


def test_the_overview_is_labelled_a_sample(api):
    client, S, _sent, _ = api
    _made, ov = _click(client, S)
    assert ov["header"]["sample"] is True
    assert ov["header"]["sample_note"] == ("A sample project with invented data. Its facts were prepared in advance; "
                                           "on your own projects they are read from your documents once you switch on Reading.")
    assert ov["header"]["reading"] == "sample"   # cg265: the facts are shown, but the header never says Reading is "on"


def test_the_call_transcript_is_an_imported_call_and_asking_works(api):
    client, S, _sent, _ = api
    _click(client, S)
    calls = client.get("/api/v1/calls").json()
    items = calls.get("calls") if isinstance(calls, dict) else calls
    assert any("sync" in json.dumps(c) for c in items)
    r = client.post("/api/v1/search", json={"query": "Alderline ERP"})
    assert r.status_code == 200 and "Alderline" in r.text


def test_reading_stays_off_and_cannot_be_switched_on(api):
    client, S, sent, _ = api
    _click(client, S)
    assert client.get("/api/v1/reading/settings").json()["settings"]["engine"] == "off"
    r = client.post("/api/v1/reading/settings", json={"engine": "claude"})
    assert r.status_code >= 400 and "sample" in r.text.lower()
    assert client.get("/api/v1/reading/settings").json()["settings"]["engine"] == "off"
    assert sent == []


def test_a_document_of_the_persons_own_is_refused(api):
    client, S, _sent, tmp = api
    _click(client, S)
    mine = tmp / "mine.txt"
    mine.write_text("My own notes about a real client.")
    r = client.post("/api/v1/imports", json={"paths": [str(mine)]})
    assert r.status_code == 200
    assert r.json()["queued"] == 0 and r.json()["refused"] == 1
    rows = client.get("/api/v1/imports").json()
    assert "Make a project of your own for your documents." in json.dumps(rows)
    r = client.post("/api/v1/ingest_document", json={"doc_id": "x", "text": "hello there"})
    assert r.status_code >= 400 and "Make a project of your own" in r.text
    assert "mine.txt" not in {d["doc_id"] for d in S._store().current_documents()}


def test_an_answer_that_fails_the_checks_is_dropped_and_counted_never_forced(api, bundle, tmp_path, monkeypatch):
    root = tmp_path / "tampered"
    shutil.copytree(bundle, root)
    p = root / "answers.json"
    doc = json.loads(p.read_text())
    row = next(a for rows in doc["answers"].values() for a in rows if a.get("unit") and a["value"][:1].isdigit())
    row["value"] = "98765"                       # a number the quote does not hold
    p.write_text(json.dumps(doc))
    monkeypatch.setenv("CG_SAMPLE_DIR", str(root))
    client, S, _sent, _ = api
    _made, ov = _click(client, S)
    assert ov["counts"]["dropped"].get("number_not_in_quote", 0) >= 1


def test_deleting_it_is_an_ordinary_project_delete_and_it_can_be_made_again(api):
    client, S, _sent, _ = api
    _click(client, S)
    from canongraph import profile as P
    P.set_active_profile("Mine")
    S._reset_backend()
    r = client.post("/api/v1/profiles/delete", json={"name": "Sample-Linden", "confirm": True})
    assert r.status_code == 200, r.text
    assert "Sample-Linden" not in [p["name"] for p in client.get("/api/v1/profiles").json()["profiles"]]
    assert client.get("/api/v1/sample").json()["name"] is None
    assert client.post("/api/v1/sample").status_code == 200


def test_a_second_click_returns_the_project_it_made(api):
    client, S, _sent, _ = api
    _click(client, S)
    r = client.post("/api/v1/sample")
    assert r.status_code == 200 and r.json()["existing"] is True and r.json()["queued"] == 0


def test_a_build_without_the_bundle_says_so(api, monkeypatch, tmp_path):
    client, S, _sent, _ = api
    monkeypatch.setenv("CG_SAMPLE_DIR", str(tmp_path / "nowhere"))
    assert client.get("/api/v1/sample").json()["available"] is False
    r = client.post("/api/v1/sample")
    assert r.status_code == 404 and "sample" in r.text.lower()


def test_the_sample_import_folder_is_one_the_app_may_read(monkeypatch):
    import canongraph.server as S
    from canongraph import sample
    monkeypatch.delenv("CG_IMPORT_STAGING", raising=False)
    assert os.path.realpath(sample.staging_dir()) in S._app_data_allowed()
