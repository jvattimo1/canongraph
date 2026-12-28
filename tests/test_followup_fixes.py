"""Follow-up fixes carried out of the graph-quality cycle.

Two unrelated defects, both found by using the tool rather than by reading it:

* `describe_entity` returned edge properties UNBOUNDED, reintroducing exactly the response
  blow-up its neighbour cap exists to prevent;
* a mistyped CLI subcommand silently started the MCP server and exited 0 — a silent success,
  which is the worst possible outcome for a step someone is using to verify something.
"""
import subprocess
import sys

import pytest

from canongraph.server import _edge_properties


# ── bounded edge properties ──────────────────────────────────────────────────────────────


def test_edge_properties_are_capped_by_count():
    """Name-sorted so truncation is deterministic rather than dict-insertion-dependent — two
    identical graphs must not return different subsets."""
    props = {f"k{i}": i for i in range(20)}
    out, truncated = _edge_properties(props, cap=8, value_chars=160)
    assert len(out) == 8 and truncated
    assert list(out) == sorted(props)[:8]


def test_edge_property_values_are_clipped():
    out, truncated = _edge_properties({"note": "x" * 500}, cap=8, value_chars=160)
    assert len(out["note"]) == 161 and out["note"].endswith("…")
    assert not truncated                      # clipped a value, dropped no key


def test_scalars_ride_through_natively():
    """property_types keeps numerics typed; stringifying them here would undo that."""
    out, _ = _edge_properties({"since": 2021, "lead": True, "score": 0.5, "n": None},
                              cap=8, value_chars=160)
    assert out == {"since": 2021, "lead": True, "score": 0.5, "n": None}


def test_non_scalars_are_rendered_compactly_and_clipped():
    out, _ = _edge_properties({"tags": ["a"] * 200}, cap=8, value_chars=40)
    assert isinstance(out["tags"], str) and len(out["tags"]) == 41


def test_empty_and_non_dict_are_passthrough():
    assert _edge_properties({}, 8, 160) == ({}, False)
    assert _edge_properties(None, 8, 160) == ({}, False)
    assert _edge_properties("nope", 8, 160) == ({}, False)


def test_under_the_cap_nothing_is_marked_truncated():
    """The flag must mean something — always-on would make it noise."""
    out, truncated = _edge_properties({"since": 2021}, cap=8, value_chars=160)
    assert out == {"since": 2021} and not truncated


# ── the CLI no longer succeeds silently on a typo ────────────────────────────────────────


def _cli(*args):
    return subprocess.run([sys.executable, "-m", "canongraph.cli", *args],
                          capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize("word", ["query", "notasubcommand", "ingset"])
def test_unknown_bare_word_fails_loudly(word):
    """REGRESSION. `canongraph query ...` used to fall through to the backward-compat route,
    silently start the MCP server, print nothing and exit 0. Someone using it to check their
    install would read that as a pass."""
    r = _cli(word)
    assert r.returncode == 2
    assert f"unknown command {word!r}" in r.stderr


def test_a_near_miss_gets_a_suggestion():
    r = _cli("doctorr")
    assert "Did you mean 'doctor'?" in r.stderr


def test_the_error_says_where_the_missing_verbs_actually_live():
    """`query` is not a typo — it is an MCP tool that takes a named query_id, not Cypher. Saying
    only 'unknown command' would send someone hunting for a CLI flag that does not exist."""
    assert "MCP tools" in _cli("query").stderr


def test_help_and_real_commands_are_unaffected():
    assert _cli("--help").returncode == 0
    assert _cli("--version").returncode == 0
    assert _cli("doctor", "--help").returncode == 0
