"""scripts/make_release.py verifies the updater signature it just made against tauri.conf.json's
public key before writing latest.json — the same minisign check the installed app performs.
Checked here against the Rust updater tests' fixtures (a throwaway test key, not the release key)."""
import importlib.util
import json
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
FIX = ROOT / "desktop" / "src-tauri" / "tests" / "fixtures" / "updater"
spec = importlib.util.spec_from_file_location("make_release", ROOT / "scripts" / "make_release.py")
MR = importlib.util.module_from_spec(spec)
spec.loader.exec_module(MR)


def test_a_valid_signature_verifies_and_a_tampered_payload_does_not():
    data = (FIX / "payload.tar.gz").read_bytes()
    sig = (FIX / "payload.tar.gz.sig").read_text().strip()
    pub = (FIX / "test.key.pub").read_text().strip()
    assert "file:payload.tar.gz" in MR.verify_minisign(data, sig, pub)
    with pytest.raises(Exception):
        MR.verify_minisign(data[:-1] + bytes([data[-1] ^ 0xFF]), sig, pub)


def test_a_signature_from_another_key_is_named_as_such():
    data = (FIX / "payload.tar.gz").read_bytes()
    sig = (FIX / "payload.tar.gz.sig").read_text().strip()
    release_pub = json.loads((ROOT / "desktop" / "src-tauri" / "tauri.conf.json").read_text())[
        "plugins"]["updater"]["pubkey"]
    with pytest.raises(ValueError, match="DIFFERENT key"):
        MR.verify_minisign(data, sig, release_pub)


def test_release_notes_come_from_the_changelog():
    notes = MR.notes_for(MR.version())
    assert notes and "CanonGraph" in notes
