"""W1-3: the DIFF-FIRST session digest — "since you last visited".

`canongraph digest` used to print a STATIC summary (profile, counts, pending inbox) on every
single SessionStart. A static summary is noise you learn to ignore; the moment that actually
earns its slot in the context window is *"since you last worked here, X changed"*.

These tests pin the delta contract:
  * first run (no watermark)     -> today's concise summary, NOT a firehose of all history
  * nothing changed              -> silent (empty profile) / one collapsed line (non-empty)
  * a real delta                 -> named, recency-ordered, "since" framing
  * demoted / low-confidence     -> EXCLUDED from "here's what you know"
  * the watermark advances       -> the same delta is never reported twice
  * output is hard-capped        -> it is injected into a context window
  * --full / --no-diff / --json  -> escape hatches still work, and --full never advances

Everything here stays LOG-STORE-ONLY (never opens the Kùzu graph), like the command itself.
"""
import json
import os
import subprocess
from pathlib import Path

import pytest

import canongraph.cli as C
from canongraph import digest as D

SS_HOOK = Path("hooks/session-start.sh").resolve()


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_BACKEND", "CG_EMBEDDER", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
                "CG_DATA_DIR", "CG_TOPOLOGY", "CG_PRUNE_MIN_CONFIDENCE",
                "CANONGRAPH_DEMOTE_FLOOR"):
        monkeypatch.delenv(var, raising=False)
    C.main(["init", "--name", "default"])
    return tmp_path


# ---- helpers (log-store-only: append + materialize, never the graph) ----

def _open_log(name="default"):
    from canongraph.profile import resolve_profile
    from canongraph.viewer import _open_log_store
    return _open_log_store(resolve_profile(name))


def _append(events, name="default"):
    log = _open_log(name)
    try:
        ids = log.append_events(events)
        log.replay()            # materialize entity/relationship/document — no graph involved
        return ids
    finally:
        log.close()


def _person(name, confidence=0.9):
    return {"kind": "entity", "entity_type": "person", "entity_key": name,
            "confidence": confidence, "payload": {"properties": {"name": name}}}


def _project(name, status="active", confidence=0.9):
    return {"kind": "entity", "entity_type": "project", "entity_key": name,
            "confidence": confidence,
            "payload": {"properties": {"name": name, "status": status}}}


def _demotion(entity_type, name):
    """The marker `prune apply` appends (canongraph.prune.build_demotion_events shape). The target
    carries the DERIVED natural key, exactly as the demote side computes it (prune.entity_ident /
    candidate_target) — identity parity between demote and digest is the whole point."""
    log = _open_log()
    try:
        nk = log.derive_key(entity_type, {"name": name}) or name
    finally:
        log.close()
    return {"kind": "demotion",
            "payload": {"target": {"type": "entity", "entity_type": entity_type,
                                   "natural_key": nk},
                        "actor": "test", "tier": "soft"}}


def _digest(capsys, *argv):
    rc = C.main(["digest", *argv])
    out = capsys.readouterr().out
    return rc, out


def _wm(home, name="default"):
    return D.read_watermark(str(home / name))


# ── first run: a summary, not a firehose ─────────────────────────────────────────────────────

def test_first_run_with_no_watermark_prints_the_static_summary(home, capsys):
    _append([_person("Sarah Chen"), _project("Atlas")])
    capsys.readouterr()
    rc, out = _digest(capsys)
    assert rc == 0
    assert "default" in out
    assert "2 entities" in out          # the concise summary, not a per-fact firehose
    assert "since" not in out.lower()   # no delta framing on the very first run


def test_first_run_records_the_watermark(home, capsys):
    ids = _append([_person("Sarah Chen")])
    capsys.readouterr()
    assert _wm(home) is None            # nothing recorded before the first digest
    _digest(capsys)
    assert _wm(home) == ids[-1]         # advanced to the head of the log


def test_first_run_on_an_empty_profile_still_exits_zero_and_names_the_profile(home, capsys):
    capsys.readouterr()
    rc, out = _digest(capsys)
    assert rc == 0
    assert "default" in out.lower()


# ── nothing changed => silent ────────────────────────────────────────────────────────────────

def test_second_run_with_no_changes_on_an_empty_profile_is_completely_silent(home, capsys):
    capsys.readouterr()
    _digest(capsys)                     # first run: the "empty" line
    rc, out = _digest(capsys)
    assert rc == 0
    assert out == ""                    # NOTHING — the hook must stay quiet


def test_second_run_with_no_changes_collapses_to_at_most_one_line(home, capsys):
    _append([_person("Sarah Chen"), _project("Atlas")])
    capsys.readouterr()
    _digest(capsys)                     # first run: summary
    rc, out = _digest(capsys)
    assert rc == 0
    assert len([ln for ln in out.splitlines() if ln.strip()]) <= 1
    assert "nothing new" in out.lower()


def test_a_reported_delta_is_not_reported_again(home, capsys):
    capsys.readouterr()
    _digest(capsys)                     # establish the watermark
    _append([_person("Sarah Chen")])
    _, first = _digest(capsys)
    assert "Sarah Chen" in first
    _, second = _digest(capsys)
    assert "Sarah Chen" not in second   # the watermark advanced past it


# ── a real delta is reported ─────────────────────────────────────────────────────────────────

def test_new_facts_since_the_watermark_are_named(home, capsys):
    _append([_person("Sarah Chen")])
    capsys.readouterr()
    _digest(capsys)                                     # first run establishes the watermark
    _append([_project("Atlas"), _person("Ravi Patel")])
    rc, out = _digest(capsys)
    assert rc == 0
    assert "since" in out.lower()
    assert "Atlas" in out and "Ravi Patel" in out
    assert "Sarah Chen" not in out                      # already known — not part of the delta


def test_a_re_asserted_fact_is_reported_as_updated_not_new(home, capsys):
    _append([_project("Atlas", status="active")])
    capsys.readouterr()
    _digest(capsys)
    _append([_project("Atlas", status="shipped")])
    _, out = _digest(capsys)
    assert "Atlas" in out
    assert "updated" in out.lower()


def test_documents_captured_since_the_watermark_are_reported(home, capsys):
    capsys.readouterr()
    _digest(capsys)
    _append([{"kind": "document",
              "payload": {"doc_id": "d1", "text": "a design note", "source": "notes.md"}}])
    _, out = _digest(capsys)
    assert "document" in out.lower()


def test_demotions_in_the_window_are_reported_as_a_change(home, capsys):
    _append([_person("Sarah Chen")])
    capsys.readouterr()
    _digest(capsys)
    _append([_demotion("person", "Sarah Chen")])
    _, out = _digest(capsys)
    assert "demoted" in out.lower()


# ── demoted / low-confidence facts are EXCLUDED from "what you know" ─────────────────────────

def test_currently_demoted_facts_are_excluded_from_the_delta(home, capsys):
    capsys.readouterr()
    _digest(capsys)
    _append([_person("Ghost Guess"), _person("Ravi Patel"),
             _demotion("person", "Ghost Guess")])
    _, out = _digest(capsys)
    assert "Ravi Patel" in out
    assert "Ghost Guess" not in out     # surfacing the guess the demote loop suppresses = a bug


def test_low_confidence_facts_are_excluded_from_the_delta(home, capsys):
    capsys.readouterr()
    _digest(capsys)
    _append([_person("Maybe Person", confidence=0.1), _person("Ravi Patel", confidence=0.9)])
    _, out = _digest(capsys)
    assert "Ravi Patel" in out
    assert "Maybe Person" not in out


def test_a_window_of_only_low_confidence_facts_stays_silent(home, capsys):
    _append([_person("Sarah Chen")])
    capsys.readouterr()
    _digest(capsys)
    _append([_person("Maybe Person", confidence=0.1)])
    _, out = _digest(capsys)
    assert "Maybe Person" not in out
    assert len([ln for ln in out.splitlines() if ln.strip()]) <= 1


def test_a_demoted_relationship_is_excluded_from_the_delta(home, capsys):
    """Relationship target-key parity with prune._target_key (rel_key + canonical endpoints)."""
    _append([_person("Sarah Chen"), _project("Atlas")])
    capsys.readouterr()
    _digest(capsys)
    log = _open_log()
    try:
        fnk = log._natural_key("person", "Sarah Chen")
        tnk = log._natural_key("project", "Atlas")
    finally:
        log.close()
    _append([{"kind": "relationship", "confidence": 0.9,
              "payload": {"rel_key": "works_on", "from_type": "person",
                          "from_key": "Sarah Chen", "to_type": "project", "to_key": "Atlas"}},
             {"kind": "demotion",
              "payload": {"target": {"type": "relationship", "rel_key": "works_on",
                                     "from_type": "person", "from_natural_key": fnk,
                                     "to_type": "project", "to_natural_key": tnk},
                          "actor": "test", "tier": "soft"}}])
    _, out = _digest(capsys)
    assert "works_on" not in out


def test_a_demoted_document_is_excluded_from_the_delta(home, capsys):
    capsys.readouterr()
    _digest(capsys)
    _append([{"kind": "document",
              "payload": {"doc_id": "d1", "text": "stale notes", "source": "stale.md"}},
             {"kind": "document",
              "payload": {"doc_id": "d2", "text": "fresh notes", "source": "fresh.md"}},
             {"kind": "demotion",
              "payload": {"target": {"type": "document", "doc_id": "d1"},
                          "actor": "test", "tier": "soft"}}])
    _, out = _digest(capsys)
    assert "fresh.md" in out
    assert "stale.md" not in out


def test_demoted_entities_are_excluded_from_the_first_run_summary(home, capsys):
    _append([_person("Ghost Guess"), _person("Ravi Patel"),
             _demotion("person", "Ghost Guess")])
    capsys.readouterr()
    _, out = _digest(capsys)
    assert "Ravi Patel" in out
    assert "Ghost Guess" not in out


# ── the output is hard-capped ────────────────────────────────────────────────────────────────

def test_a_large_delta_is_capped(home, capsys):
    capsys.readouterr()
    _digest(capsys)
    _append([_person(f"Person Number {i:03d}") for i in range(60)])
    _, out = _digest(capsys)
    assert len(out) <= D.MAX_CHARS
    assert "more" in out                                  # "(+N more)" elision
    named = sum(1 for i in range(60) if f"Person Number {i:03d}" in out)
    assert named <= D.MAX_ITEMS


def test_a_very_long_fact_name_is_truncated(home, capsys):
    capsys.readouterr()
    _digest(capsys)
    _append([_person("X" * 500)])
    _, out = _digest(capsys)
    assert len(out) <= D.MAX_CHARS
    assert "X" * 500 not in out


def _rows(prefix, n):
    return [{"label": f"{prefix} {i}", "event_id": i, "confidence": 0.9} for i in range(n)]


def _delta(**over):
    d = {"since_event_id": 0, "head_event_id": 99,
         "new_facts": [], "updated_facts": [], "new_relationships": [],
         "updated_relationships": [], "new_documents": [], "updated_documents": [],
         "demoted": 0, "promoted": 0, "removed": 0, "merged": 0, "hidden": 0,
         "named_total": 0, "changes": 1}
    d.update(over)
    return d


def test_render_never_silently_drops_a_section_once_the_cap_is_spent():
    """A section past the cross-section budget still gets a count-only line — "3 documents you
    can't see" is worse than "documents: 3 (not shown)"."""
    out = D.render(_delta(new_facts=_rows("fact", 6), updated_facts=_rows("upd", 6),
                          new_relationships=_rows("link", 6), new_documents=_rows("doc", 3)),
                   "default")
    assert "documents: 3 (not shown)" in out
    assert len(out) <= D.MAX_CHARS


def test_render_is_empty_when_there_is_nothing_material():
    assert D.render(_delta(changes=0), "default") == ""
    assert D.render(_delta(changes=0, hidden=9), "default") == ""     # suppressed != material


def test_render_reports_a_growing_but_not_a_steady_capture_inbox():
    assert "pending capture inbox: 3" in D.render(_delta(), "default", pending=3,
                                                  pending_before=0)
    assert "pending" not in D.render(_delta(), "default", pending=3, pending_before=3)
    assert D.render(_delta(changes=0), "default", pending=3, pending_before=3) == ""


def test_render_unchanged_is_empty_for_an_empty_memory():
    assert D.render_unchanged("default", 0, 0) == ""
    assert "1 entity /" in D.render_unchanged("default", 1, 0)


# ── escape hatches ───────────────────────────────────────────────────────────────────────────

def test_full_prints_the_static_summary_even_when_nothing_changed(home, capsys):
    _append([_person("Sarah Chen")])
    capsys.readouterr()
    _digest(capsys)
    rc, out = _digest(capsys, "--full")
    assert rc == 0
    assert "1 entities" in out or "entities" in out
    assert "Sarah Chen" in out


def test_full_does_not_advance_the_watermark(home, capsys):
    capsys.readouterr()
    _digest(capsys)
    before = _wm(home)
    _append([_person("Sarah Chen")])
    _digest(capsys, "--full")
    assert _wm(home) == before          # a static summary never swallows an unseen delta
    _, out = _digest(capsys)
    assert "Sarah Chen" in out          # ...so the delta is still there to report


def test_no_diff_is_an_alias_for_full(home, capsys):
    _append([_person("Sarah Chen")])
    capsys.readouterr()
    _digest(capsys)
    rc, out = _digest(capsys, "--no-diff")
    assert rc == 0 and "Sarah Chen" in out


def test_json_keeps_the_legacy_keys_and_adds_the_delta(home, capsys):
    _append([_person("Sarah Chen")])
    capsys.readouterr()
    rc, out = _digest(capsys, "--json")
    assert rc == 0
    d = json.loads(out)
    for k in ("profile", "entities", "relationships", "documents", "recent_entities",
              "pending_inbox"):
        assert k in d, f"digest --json lost legacy key {k!r}"
    assert d["first_run"] is True
    assert "delta" in d and "head_event_id" in d


def test_json_reports_the_delta_after_the_first_run(home, capsys):
    capsys.readouterr()
    _digest(capsys, "--json")
    _append([_person("Ravi Patel")])
    _, out = _digest(capsys, "--json")
    d = json.loads(out)
    assert d["first_run"] is False
    labels = " ".join(f["label"] for f in d["delta"]["new_facts"])
    assert "Ravi Patel" in labels


def test_no_advance_lets_you_peek_without_consuming_the_delta(home, capsys):
    capsys.readouterr()
    _digest(capsys)
    before = _wm(home)
    _append([_person("Ravi Patel")])
    _, peek = _digest(capsys, "--no-advance")
    assert "Ravi Patel" in peek
    assert _wm(home) == before
    _, again = _digest(capsys)
    assert "Ravi Patel" in again        # still unconsumed


# ── failure paths must never corrupt the watermark (or the session) ──────────────────────────

def test_a_corrupt_watermark_is_treated_as_a_first_run_and_self_heals(home, capsys):
    ids = _append([_person("Sarah Chen")])
    Path(home / "default" / D.WATERMARK_FILE).write_text("{not json at all")
    capsys.readouterr()
    rc, out = _digest(capsys)
    assert rc == 0
    assert "default" in out
    assert _wm(home) == ids[-1]         # rewritten cleanly


def test_an_unreadable_log_falls_back_to_the_summary_and_never_advances(home, monkeypatch,
                                                                       capsys):
    capsys.readouterr()
    _digest(capsys)
    before = _wm(home)
    _append([_person("Sarah Chen")])

    from canongraph.backends.sqlite_log_store import SqliteLogStore

    def _boom(self):
        raise RuntimeError("log unreadable")

    monkeypatch.setattr(SqliteLogStore, "read_events", _boom)
    rc, out = _digest(capsys)
    assert rc == 0                      # never wedges a session
    assert _wm(home) == before          # a failure path can NOT advance (or corrupt) it


def test_a_watermark_write_failure_is_swallowed(home, monkeypatch, capsys):
    _append([_person("Sarah Chen")])
    capsys.readouterr()
    monkeypatch.setattr(D, "write_watermark", lambda *a, **k: False)
    rc, out = _digest(capsys)
    assert rc == 0 and "default" in out


def test_diff_digest_never_opens_the_graph(home, monkeypatch, capsys):
    """Same guarantee as before: log-store-only — it never opens the graph store."""
    _append([_person("Sarah Chen")])
    capsys.readouterr()
    _digest(capsys)
    _append([_project("Atlas")])
    import canongraph.backends.sqlite_graph_store as G
    monkeypatch.setattr(G.SqliteGraphStore, "__init__",
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError("digest must be log-store-only")))
    rc, out = _digest(capsys)
    assert rc == 0 and "Atlas" in out


# ── watermark storage lives in the PROFILE dir and never touches profile.json ────────────────

def test_the_watermark_lives_in_the_profile_dir_and_leaves_profile_json_alone(home, capsys):
    meta_before = (home / "default" / "profile.json").read_text()
    _append([_person("Sarah Chen")])
    capsys.readouterr()
    _digest(capsys)
    assert (home / "default" / D.WATERMARK_FILE).exists()
    assert (home / "default" / "profile.json").read_text() == meta_before


def test_watermark_helpers_never_raise_without_a_profile_root():
    assert D.read_watermark("") is None
    assert D.write_watermark("", 7) is False


# ── end-to-end parity with the REAL demote loop (server ingest + prune apply) ────────────────

def test_a_really_demoted_fact_never_reaches_the_digest(home, monkeypatch, capsys):
    """Identity parity, for real: ingest through the server, demote through `prune`, then assert
    the digest hides exactly that fact. A fabricated marker can't prove the target keys match."""
    import canongraph.server as S

    S._reset_backend()
    try:
        S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "Ghost Guess",
                   "observed_at": "2019-01-01T00:00:00+00:00",
                   "payload": {"properties": {"name": "Ghost Guess"}}},
                  {"kind": "entity", "entity_type": "person", "entity_key": "Ravi Patel",
                   "payload": {"properties": {"name": "Ravi Patel"}}}])
        assert S.prune(older_than_days=365)["demoted"] >= 1
        assert S.describe_entity("Ghost Guess")["demoted"] is True
    finally:
        log, graph = S._backend()
        log.close()
        graph.close()
        S._reset_backend()

    capsys.readouterr()
    _, out = _digest(capsys)
    assert "Ravi Patel" in out
    assert "Ghost Guess" not in out


# ── the SessionStart hook stays quiet on a silent digest ─────────────────────────────────────

def test_session_start_hook_emits_nothing_for_a_silent_digest(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake = bindir / "canongraph"
    fake.write_text("#!/usr/bin/env bash\nexit 0\n")     # a silent (no-delta) digest
    fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{bindir}:/usr/bin:/bin",
           "CANONGRAPH_HOME": str(tmp_path / "empty-home")}
    r = subprocess.run(["bash", str(SS_HOOK)], capture_output=True, text=True, env=env)
    assert r.returncode == 0
    assert r.stdout.strip() == ""
