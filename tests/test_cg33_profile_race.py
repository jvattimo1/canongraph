"""cg33 — a fresh engine's first concurrent requests all create `default`; none may 500.

Found by the extract-perf work: concurrent first requests raced in `create_profile` — every writer
used the same "profile.json.tmp", so one writer's os.replace() moved the file another was still
writing, and the loser raised FileNotFoundError (a 500).

Deliberate break (applied, seen to fail, reverted): `tmp = path + ".tmp"` back in
`_atomic_write_json` and the `_creation_lock` removed -> the thread and process tests raise
FileNotFoundError on most runs.
"""
import concurrent.futures as cf
import json
import multiprocessing
import os

import pytest

from canongraph import profile as PR


def _create(home):
    os.environ["CANONGRAPH_HOME"] = home
    for _ in range(20):
        PR.create_profile("default")
        PR.write_profile_meta(PR.profile_dir("default"),
                              {**PR.read_profile_meta(PR.profile_dir("default")), "x": os.getpid()})
    return True


def test_concurrent_creators_threads(tmp_path, monkeypatch):
    home = str(tmp_path / "home")
    monkeypatch.setenv("CANONGRAPH_HOME", home)
    with cf.ThreadPoolExecutor(16) as ex:
        assert all(ex.map(lambda _i: _create(home), range(32)))
    root = PR.profile_dir("default")
    assert json.load(open(os.path.join(root, "profile.json")))["name"] == "default"
    assert os.path.getsize(os.path.join(root, "topology.yaml")) > 0
    assert not [f for f in os.listdir(root) if f.endswith(".tmp")]


def test_concurrent_creators_processes(tmp_path):
    home = str(tmp_path / "home")
    ctx = multiprocessing.get_context("spawn")
    with ctx.Pool(6) as pool:
        assert all(pool.map(_create, [home] * 12))
    root = os.path.join(home, "default")
    assert json.load(open(os.path.join(root, "profile.json")))["name"] == "default"


def test_a_fresh_engines_concurrent_first_requests_all_answer(tmp_path, monkeypatch):
    from canongraph import server as S
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "fresh"))
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    for k in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_TOKENS",
              "CG_READ_ONLY"):
        monkeypatch.delenv(k, raising=False)
    S._reset_backend()
    from starlette.testclient import TestClient
    client = TestClient(S.build_http_app())
    client.headers["Authorization"] = "Bearer t"
    paths = ["/api/v1/memory_status", "/api/v1/documents?limit=5", "/api/v1/imports",
             "/api/v1/profiles"] * 6
    try:
        with cf.ThreadPoolExecutor(12) as ex:
            codes = list(ex.map(lambda p: client.get(p).status_code, paths))
        assert all(c < 500 for c in codes), codes
    finally:
        S._reset_backend()
