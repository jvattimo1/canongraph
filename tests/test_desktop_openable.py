"""`openable`: the desktop apps Claude Desktop / Codex Desktop, found on disk and nowhere else."""
import plistlib

import pytest

from canongraph import desktop_clients as DC


@pytest.fixture()
def apps(tmp_path, monkeypatch):
    system, user = tmp_path / "Applications", tmp_path / "home" / "Applications"
    system.mkdir()
    user.mkdir(parents=True)
    monkeypatch.setattr(DC, "_APP_DIRS", (str(system), str(user)))
    monkeypatch.setattr(DC, "_EXTRA_BIN_DIRS", ())
    monkeypatch.setenv("PATH", str(tmp_path / "nowhere"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return system, user


def _bundle(parent, name, bundle_id=None, raw=None):
    contents = parent / name / "Contents"
    contents.mkdir(parents=True)
    if raw is not None:
        (contents / "Info.plist").write_bytes(raw)
    elif bundle_id is not None:
        (contents / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": bundle_id}))


def _roster():
    return {a["id"]: a for a in DC.detect_agents()}


def test_nothing_installed_means_nothing_openable(apps):
    r = _roster()
    assert {k: v["openable"] for k, v in r.items()} == {
        "claude-code": False, "claude-desktop": False, "cursor": False, "codex": False,
        "codex-desktop": False}


def test_claude_desktop_found_by_name_in_either_applications_folder(apps):
    system, user = apps
    _bundle(user, "Claude.app")
    assert _roster()["claude-desktop"]["openable"] is True
    assert _roster()["claude-desktop"]["launchable"] is False  # a different fact


def test_codex_desktop_found_by_bundle_id_not_by_name(apps):
    system, _ = apps
    _bundle(system, "ChatGPT.app", "com.openai.codex")
    r = _roster()
    assert r["codex-desktop"]["openable"] is True
    assert r["codex"]["openable"] is False  # the CLI row never becomes openable


def test_a_bundle_with_another_id_or_a_bad_plist_is_not_codex(apps):
    system, user = apps
    _bundle(system, "Codex.app", "com.example.other")      # right-sounding name, wrong id
    _bundle(user, "Broken.app", raw=b"not a plist at all")  # malformed
    _bundle(user, "NoPlist.app")                           # no Info.plist
    (system / "stray.txt").write_text("x")
    assert _roster()["codex-desktop"]["openable"] is False


def test_a_file_named_claude_app_is_not_a_bundle(apps):
    system, _ = apps
    (system / "Claude.app").write_text("not a directory")
    assert _roster()["claude-desktop"]["openable"] is False


def test_missing_applications_folders_do_not_raise(tmp_path, monkeypatch):
    monkeypatch.setattr(DC, "_APP_DIRS", (str(tmp_path / "gone"),))
    assert DC.find_app_bundle(bundle_id="com.openai.codex") is None
    assert DC.find_app_bundle(name="Claude.app") is None
