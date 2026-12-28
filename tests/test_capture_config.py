"""Fable F4/P6: capture config moves out of scattered env vars into profile.json (visible,
atomic, changeable from chat), with env kept as a documented override. Precedence is resolved in
ONE place: ``profile.effective_capture_config(root, env)`` (defaults < profile < env).

CRITICAL regression guard: a profile with NO ``"capture"`` key and no relevant env var set must be
BYTE-IDENTICAL to today's hardcoded defaults."""
import pytest

from canongraph import profile as P


@pytest.fixture()
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    P.create_profile("prof", topology_src="topologies/buyout-pe.yaml")
    return P.profile_dir("prof")


# ── round-trip ───────────────────────────────────────────────────────────────────────────────

def test_capture_config_absent_by_default(root):
    assert P.capture_config(root) is None


def test_capture_config_round_trips(root):
    P.write_capture_config(root, {"auto": False, "min_turns": 5})
    assert P.capture_config(root) == {"auto": False, "min_turns": 5}
    # write_profile_meta preserves the rest of profile.json (name/backend/embedder survive).
    meta = P.read_profile_meta(root)
    assert meta["name"] == "prof"
    assert meta["capture"] == {"auto": False, "min_turns": 5}


def test_write_capture_config_preserves_other_meta_keys(root):
    P.write_embedder_meta(root, {"provider": "model2vec", "model": "m", "dim": 4})
    P.write_capture_config(root, {"stop_hook": True})
    meta = P.read_profile_meta(root)
    assert meta["embedder"] == {"provider": "model2vec", "model": "m", "dim": 4}
    assert meta["capture"] == {"stop_hook": True}


# ── precedence: defaults < profile < env ────────────────────────────────────────────────────

def test_no_profile_block_no_env_matches_defaults_exactly(root):
    """The load-bearing regression guard: nothing configured -> nothing changes."""
    assert P.effective_capture_config(root, env={}) == P.DEFAULT_CAPTURE_CONFIG


def test_no_profile_no_env_on_adhoc_root(tmp_path):
    """An ad-hoc env target has no on-disk root (ResolvedProfile.root == "") -- still resolves to
    plain defaults, never raises."""
    assert P.effective_capture_config("", env={}) == P.DEFAULT_CAPTURE_CONFIG


def test_profile_value_used_when_no_env(root):
    P.write_capture_config(root, {"min_turns": 5})
    cfg = P.effective_capture_config(root, env={})
    assert cfg["min_turns"] == 5
    # everything else stays default
    assert cfg["min_chars"] == P.DEFAULT_CAPTURE_CONFIG["min_chars"]


def test_env_overrides_profile(root):
    P.write_capture_config(root, {"min_turns": 5})
    cfg = P.effective_capture_config(root, env={"CAPTURE_MIN_TURNS": "9"})
    assert cfg["min_turns"] == 9


def test_env_overrides_default_with_no_profile(root):
    cfg = P.effective_capture_config(root, env={"CAPTURE_MIN_TURNS": "9"})
    assert cfg["min_turns"] == 9


def test_stop_hook_precedence(root):
    assert P.effective_capture_config(root, env={})["stop_hook"] is False   # default
    P.write_capture_config(root, {"stop_hook": True})
    assert P.effective_capture_config(root, env={})["stop_hook"] is True    # profile
    assert P.effective_capture_config(
        root, env={"CANONGRAPH_STOP_CAPTURE": "0"})["stop_hook"] is False  # env overrides profile


def test_auto_precedence(root):
    assert P.effective_capture_config(root, env={})["auto"] is True
    P.write_capture_config(root, {"auto": False})
    assert P.effective_capture_config(root, env={})["auto"] is False
    assert P.effective_capture_config(
        root, env={"CANONGRAPH_NO_AUTOCAPTURE": "0"})["auto"] is True


def test_structured_precedence(root):
    assert P.effective_capture_config(root, env={})["structured"] == "in-session"
    P.write_capture_config(root, {"structured": "off"})
    assert P.effective_capture_config(root, env={})["structured"] == "off"
    assert P.effective_capture_config(
        root, env={"CANONGRAPH_STRUCTURED_AUTOCAPTURE": "legacy"})["structured"] == "legacy"
    # the retired plain "1" is not a recognized override token -> profile value stands
    assert P.effective_capture_config(
        root, env={"CANONGRAPH_STRUCTURED_AUTOCAPTURE": "1"})["structured"] == "off"


def test_demote_floor_precedence(root):
    assert P.effective_capture_config(root, env={})["demote_floor"] == 0.35
    P.write_capture_config(root, {"demote_floor": 0.6})
    assert P.effective_capture_config(root, env={})["demote_floor"] == 0.6
    assert P.effective_capture_config(
        root, env={"CG_PRUNE_MIN_CONFIDENCE": "0.8"})["demote_floor"] == 0.8
    # legacy alias still honored when the primary var is unset
    assert P.effective_capture_config(
        root, env={"CANONGRAPH_DEMOTE_FLOOR": "0.7"})["demote_floor"] == 0.7


def test_min_chars_precedence(root):
    P.write_capture_config(root, {"min_chars": 50})
    assert P.effective_capture_config(root, env={})["min_chars"] == 50
    assert P.effective_capture_config(
        root, env={"CAPTURE_MIN_CHARS": "10"})["min_chars"] == 10


def test_unknown_profile_keys_ignored(root):
    P.write_capture_config(root, {"bogus_key": "x", "min_turns": 4})
    cfg = P.effective_capture_config(root, env={})
    assert "bogus_key" not in cfg
    assert cfg["min_turns"] == 4


# ── validation ───────────────────────────────────────────────────────────────────────────────

def test_validate_capture_fields_rejects_unknown_key():
    with pytest.raises(ValueError):
        P.validate_capture_fields({"bogus": "1"})


@pytest.mark.parametrize("field,value", [
    ("demote_floor", "2.0"),      # out of [0,1]
    ("demote_floor", "nope"),
    ("min_turns", "-1"),
    ("min_turns", "nope"),
    ("min_chars", "-5"),
    ("ttl_days", "-1"),
    ("structured", "bogus-mode"),
])
def test_validate_capture_fields_rejects_bad_values(field, value):
    with pytest.raises(ValueError):
        P.validate_capture_fields({field: value})


def test_validate_capture_fields_coerces_types():
    out = P.validate_capture_fields({
        "auto": "false", "stop_hook": "1", "structured": "legacy",
        "demote_floor": "0.5", "min_turns": "7", "min_chars": "100", "ttl_days": "30",
    })
    assert out == {"auto": False, "stop_hook": True, "structured": "legacy",
                   "demote_floor": 0.5, "min_turns": 7, "min_chars": 100, "ttl_days": 30.0}


def test_validate_capture_fields_only_touches_given_fields():
    out = P.validate_capture_fields({"min_turns": 5})
    assert out == {"min_turns": 5}
