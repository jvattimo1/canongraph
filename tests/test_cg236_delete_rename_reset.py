"""cg236 — after deleting or renaming the open project, nothing in the engine points at its old folder.

`delete_profile` and `rename_profile` reset the engine BEFORE the change on disk and never after.
Anything that resolved or opened the project in between (a warm-up, a status poll, the Overview's
next read) stayed cached: after a rename the next note opened `embed_cache.sqlite` in a folder that
no longer existed ("unable to open database file", the cg234 symptom); after deleting the open
project the next note was written into the deleted one. They now reset again after the change.
"""
import os
import threading

import pytest
from starlette.testclient import TestClient

TOKEN = "cg236-token"


@pytest.fixture()
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    monkeypatch.setenv("CG_SPOTTER", "off")
    monkeypatch.setenv("CG_AUTH_TOKEN", TOKEN)
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_EXTRACTION_MODE"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("Larch")
    P.create_profile("Alder")
    P.set_active_profile("Larch")
    S._reset_backend()
    client = TestClient(S.build_http_app())
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    yield client, S, None
    S._reset_backend()


def _run_bg(fn):
    out = {}

    def run():
        try:
            out["value"] = fn()
        except Exception as e:  # noqa: BLE001
            out["error"] = e
    t = threading.Thread(target=run, name="cg236-background", daemon=True)
    t.start()
    return t, out


def _data_dir(name):
    from canongraph.profile import resolve_read_profile
    return resolve_read_profile(name).data_dir


def _a_background_open_lands_during(monkeypatch, S, verb):
    """Whatever opens the project between `delete_profile`/`rename_profile`'s reset and the change
    on disk (a warm-up, a status poll, the Overview's next read): run one to completion there."""
    from canongraph import profile as P
    real = getattr(P, verb)

    def wrapped(*a, **kw):
        t, out = _run_bg(lambda: (S._resolved(), S._store(), S._embed_cache()))
        t.join(20)
        assert not t.is_alive() and "error" not in out, out
        return real(*a, **kw)
    monkeypatch.setattr(P, verb, wrapped)


def test_after_renaming_the_open_project_nothing_points_at_its_old_folder(api, monkeypatch):
    client, S, docs = api
    S._store()                                              # Larch is open
    _a_background_open_lands_during(monkeypatch, S, "rename_profile")
    r = client.post("/api/v1/profiles/rename", json={"old": "Larch", "new": "Rowan"})
    assert r.status_code == 200, r.text
    assert S._resolved().name == "Rowan"
    r = client.post("/api/v1/ingest_document",
                    json={"doc_id": "note-1", "text": "Note: Birchwood Ltd moved to Linz."})
    assert r.status_code == 200, r.text
    assert S._profile_counts("Rowan")["documents"] == 1
    assert os.path.realpath(os.path.dirname(S._embed_cache().path)) == \
        os.path.realpath(_data_dir("Rowan"))


def test_after_deleting_the_open_project_a_note_is_not_written_into_the_deleted_one(api, monkeypatch):
    client, S, docs = api
    from canongraph import profile as P
    S._store()                                              # Larch is open
    _a_background_open_lands_during(monkeypatch, S, "delete_profile")
    r = client.post("/api/v1/profiles/delete", json={"name": "Larch", "confirm": True})
    assert r.status_code == 200, r.text
    assert "Larch" not in P.list_profiles()
    active = P.read_active_profile() or "default"
    assert S._resolved().name == active
    r = client.post("/api/v1/ingest_document",
                    json={"doc_id": "note-1", "text": "Note: Birchwood Ltd moved to Linz."})
    assert r.status_code == 200, r.text
    assert S._profile_counts(active)["documents"] == 1      # in a project that exists
