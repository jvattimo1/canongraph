"""The repository is MIT-licensed: LICENSE is the standard MIT text and the package metadata agrees."""
import os
import re

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as fh:
        return fh.read()


def test_license_file_is_the_mit_text():
    text = _read("LICENSE")
    assert text.startswith("MIT License\n")
    assert "Copyright (c) 2026 The CanonGraph Authors" in text
    assert "Permission is hereby granted, free of charge" in text
    assert "THE SOFTWARE IS PROVIDED \"AS IS\"" in text
    assert "proprietary" not in text.lower()


def test_package_metadata_says_mit():
    assert re.search(r'^license = "MIT"$', _read("pyproject.toml"), re.M)
    assert re.search(r'^license = "MIT"$', _read("desktop/src-tauri/Cargo.toml"), re.M)
    for rel in ("desktop/app/package.json", "site/package.json"):
        assert re.search(r'"license":\s*"MIT"', _read(rel)), rel


def test_notice_keeps_the_apache_history_and_the_trademark_line():
    notice = _read("NOTICE")
    assert "MIT licence" in notice
    assert "Apache-2.0" in notice and "@samjatkinson1" in notice and "@mistakeknot" in notice
    assert "not the name or the logos" in notice
