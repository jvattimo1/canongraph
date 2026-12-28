"""Preflight's private-name check reads memory NAMES — never a hidden folder or a backup copy."""
import importlib.util
import os

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _preflight():
    spec = importlib.util.spec_from_file_location(
        "cg_preflight", os.path.join(_ROOT, "scripts", "gate", "preflight.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_hidden_and_backup_folders_are_not_memory_names(tmp_path, monkeypatch):
    home = tmp_path / "home"
    for name in (".backup", ".cache", "Harborview", "Harborview.pre-abc123-20261111",
                 "Harborview.backup", "Harborview.bak", "__pycache__", "models", "logs"):
        (home / name).mkdir(parents=True)
    monkeypatch.setenv("CG_GATE_CANONGRAPH_HOME", str(home))
    monkeypatch.setenv("CG_GATE_DENYLIST", str(tmp_path / "none.txt"))
    monkeypatch.setenv("USER", "dev")
    terms = {t for t, why in _preflight().denylist_terms() if why == "memory name"}
    assert terms == {"Harborview"}
