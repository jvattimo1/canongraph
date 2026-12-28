"""Eval-runner OCR plumbing: the helper is located (env, app, cache) and the coverage report counts."""
import json
import os
import sqlite3
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "scripts", "eval"))

import ocr_coverage as COV  # noqa: E402
import ocr_helper as H  # noqa: E402


def _exe(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n")
    path.chmod(0o755)
    return str(path)


def test_explicit_env_wins_and_off_is_loud(tmp_path, monkeypatch):
    exe = _exe(tmp_path / "x" / "cg-ocr")
    monkeypatch.setenv("CG_OCR_HELPER", exe)
    assert H.find_helper() == (exe, "CG_OCR_HELPER")
    monkeypatch.setenv("CG_OCR_HELPER", "off")
    path, how = H.find_helper()
    assert path is None and "OFF" in how


def test_installed_app_then_build_cache(tmp_path, monkeypatch):
    monkeypatch.delenv("CG_OCR_HELPER", raising=False)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(H, "SWIFT_SRC", str(tmp_path / "nope.swift"))
    real = os.path.isfile
    monkeypatch.setattr(os.path, "isfile", lambda p: not str(p).startswith("/Applications/") and real(p))
    cache = _exe(tmp_path / "Library/Caches/CanonGraph/build/ocr/abc/cg-ocr")
    p, how = H.find_helper(compile_if_missing=False)
    assert p == cache and "cache" in how
    app = _exe(tmp_path / "Applications" / H.APP_REL)
    assert H.find_helper(compile_if_missing=False)[0] == app


def test_ensure_env_exports_the_helper(tmp_path, monkeypatch):
    exe = _exe(tmp_path / "cg-ocr")
    monkeypatch.setenv("CG_OCR_HELPER", exe)
    assert H.ensure_env()[0] == exe and os.environ["CG_OCR_HELPER"] == exe


def test_coverage_counts_only(tmp_path):
    d = tmp_path / "home"
    d.mkdir()
    conn = sqlite3.connect(d / "log.sqlite")
    conn.execute("CREATE TABLE document (doc_id TEXT, extraction_meta TEXT)")
    rows = [("a", {"ocr": {"status": "ok", "pages_ocr": 3, "garbled_replaced": 1}}),
            ("b", {"ocr": {"status": "unavailable"}}), ("c", {"pages": 2})]
    conn.executemany("INSERT INTO document VALUES (?, ?)", [(i, json.dumps(m)) for i, m in rows])
    conn.commit()
    conn.close()
    c = COV.coverage(str(d), {"not_added": {"no_text": 2, "ocr_unavailable": 1}})
    assert c["documents"] == 3 and c["ocr_files"] == 1 and c["ocr_pages"] == 3
    assert c["ocr_garbled_replaced_pages"] == 1 and c["ocr_attempted_unavailable"] == 1
    assert c["no_text_files"] == 3 and c["no_text_reasons"]["no_text"] == 2
    assert "a.pdf" not in COV.render(c)
