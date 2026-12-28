"""No account is needed: the frozen engine's MCP and CLI launcher modes start with no
entitlement file, no verifier and no Keychain read. Invented data only."""
import importlib.util
import os
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _sidecar():
    spec = importlib.util.spec_from_file_location("cg_sidecar_under_test", os.path.join(REPO, "desktop", "sidecar.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_the_account_module_and_gate_are_gone():
    assert not os.path.exists(os.path.join(REPO, "canongraph", "account.py"))
    assert not hasattr(_sidecar(), "_account_gate")


def test_the_mcp_launcher_starts_with_no_entitlement(monkeypatch, tmp_path):
    sc = _sidecar()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CG_REQUIRE_ENTITLEMENT", "1")          # the old switch means nothing now
    monkeypatch.setattr(sc, "_point_hf_at_the_bundle", lambda: None)
    monkeypatch.setattr(sc, "_zero_config_default", lambda: None)
    started = []
    import canongraph.server as server
    monkeypatch.setattr(server, "serve", lambda profile=None: started.append(profile))
    sc._mcp_main(["--profile", "demo"])
    assert started == ["demo"]


def test_the_cli_launcher_starts_with_no_entitlement(monkeypatch, tmp_path):
    sc = _sidecar()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CG_REQUIRE_ENTITLEMENT", "1")          # the old switch means nothing now
    monkeypatch.setattr(sc, "_point_hf_at_the_bundle", lambda: None)
    monkeypatch.setattr(sc, "_zero_config_default", lambda: None)
    import canongraph.cli as cli
    monkeypatch.setattr(cli, "main", lambda argv: 0)
    assert sc._cli_main(["version"]) == 0
    assert not (tmp_path / "Library" / "Application Support" / "CanonGraph" / "entitlement.json").exists()
