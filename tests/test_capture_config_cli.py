"""Fable F4/P6: `canongraph capture config` CLI -- show effective config (with per-field source),
`--set key=value` writes to profile.json, and `--effective --json` is a log-free, NO-BACKEND-OPEN
dump for the hooks to consume (poison the backend factory to prove it never opens one).
"""
import contextlib
import io
import json

import pytest

import canongraph.cli as C
from canongraph import profile as P


def _run(argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = C.main(argv)
    return code, buf.getvalue()


@pytest.fixture()
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY"):
        monkeypatch.delenv(var, raising=False)
    return str(tmp_path)


def test_capture_config_show_defaults(home):
    code, out = _run(["capture", "config"])
    assert code == 0
    assert "capture config (profile 'default'):" in out
    assert "auto = True  [default]" in out
    assert "demote_floor = 0.35  [default]" in out


def test_capture_config_set_writes_profile_json(home):
    code, out = _run(["capture", "config", "--set", "min_turns=5", "--set", "stop_hook=true"])
    assert code == 0
    assert "capture config updated" in out
    root = P.profile_dir("default")
    assert P.capture_config(root) == {"min_turns": 5, "stop_hook": True}

    code, out = _run(["capture", "config"])
    assert "min_turns = 5  [profile]" in out
    assert "stop_hook = True  [profile]" in out


def test_capture_config_set_rejects_bad_value(home):
    code, out = _run(["capture", "config", "--set", "demote_floor=nope"])
    assert code == 2
    root = P.profile_dir("default")
    assert P.capture_config(root) is None   # nothing persisted


def test_capture_config_set_refused_under_read_only(home, monkeypatch):
    monkeypatch.setenv("CG_READ_ONLY", "1")
    code, out = _run(["capture", "config", "--set", "min_turns=5"])
    assert code == 3
    root = P.profile_dir("default")
    assert P.capture_config(root) is None


def test_capture_config_effective_text(home):
    code, out = _run(["capture", "config", "--set", "min_turns=5", "--effective"])
    assert code == 0
    assert "min_turns: 5" in out


def test_capture_config_effective_json_valid_and_merged(home, monkeypatch):
    monkeypatch.setenv("CAPTURE_MIN_CHARS", "77")
    _run(["capture", "config", "--set", "min_turns=5"])
    code, out = _run(["capture", "config", "--effective", "--json"])
    assert code == 0
    cfg = json.loads(out.strip())
    assert cfg["min_turns"] == 5           # from the profile
    assert cfg["min_chars"] == 77          # from env
    assert cfg["demote_floor"] == 0.35     # default


def test_capture_config_effective_json_opens_no_backend(home, monkeypatch):
    """Hook-safety contract: `capture config --effective --json` must NEVER open a backend (no
    Kùzu/log-store open) -- poison the backend factory so any attempt raises loudly."""
    import canongraph.backends.factory as factory

    def _boom(*a, **k):
        raise AssertionError("capture config --effective --json must not open a backend")

    monkeypatch.setattr(factory, "make_backend", _boom)
    code, out = _run(["capture", "config", "--effective", "--json"])
    assert code == 0
    json.loads(out.strip())   # still valid JSON


def test_capture_config_effective_reflects_a_named_profile(home):
    P.create_profile("work", topology_src="topologies/buyout-pe.yaml")
    _run(["--profile", "work", "capture", "config", "--set", "demote_floor=0.6"])
    # the default profile is untouched
    assert P.capture_config(P.profile_dir("default")) is None
    assert P.capture_config(P.profile_dir("work")) == {"demote_floor": 0.6}
    code, out = _run(["--profile", "work", "capture", "config", "--effective", "--json"])
    cfg = json.loads(out.strip())
    assert cfg["demote_floor"] == 0.6
