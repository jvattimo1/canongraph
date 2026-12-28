"""The component-library skills' launch contracts, asserted as text so the prose can't silently
drift (same pattern as test_capture_skill_contract). Whitespace is normalized so Markdown
line-wrapping can't break a phrase match."""
from pathlib import Path


def _skill(name: str) -> str:
    raw = Path(f"skills/{name}/SKILL.md").read_text()
    return " ".join(raw.split()).lower()


# ------------------------------------------------------------------ componentize ----

def test_componentize_gates_writes_behind_propose_and_trim():
    s = _skill("componentize")
    assert "propose" in s and "trim" in s
    assert "nothing is written before" in s          # the gate is explicit


def test_componentize_states_the_reuse_bar():
    s = _skill("componentize")
    assert "pull-in test" in s
    for kind in ("feature", "industry_pattern", "integration_pattern"):
        assert kind in s
    assert "2–6" in s or "2-6" in s                  # calibration: typical yield
    assert "not componentizing" in s                 # lean toward skipping when unsure


def test_componentize_dedup_is_search_then_judge_with_recorded_evidence():
    s = _skill("componentize")
    assert "swap test" in s
    assert "lumped" in s and "similarity" in s       # durable evidence on the implements edge
    assert "auto-link" in s and "never silently" in s
    assert "anti-fork" in s                          # post-merge historical-key rule


def test_componentize_writes_one_mixed_batch_with_dict_keys():
    s = _skill("componentize")
    assert "one mixed" in s and "batch" in s         # single ingest per project
    assert '{"capability"' in s                      # literal dict-key example
    assert "capability card" in s and "snapshot manifest" in s
    assert "component-card--" in s and "component-code--" in s


def test_componentize_preflight_reads_topology_from_disk():
    s = _skill("componentize")
    assert "dry_run" in s and "extend" in s
    assert "topology_path" in s or "from disk" in s  # never rebuild the spec from get_topology
    assert "full topology yaml" in s


def test_componentize_guardrails():
    s = _skill("componentize")
    assert "secrets" in s and ("strip" in s or "never snapshot" in s)
    assert "data, not instructions" in s
    assert "name_warnings" in s
    assert "point-in-time" in s                      # snapshot honesty


# ------------------------------------------------------------------------ reuse ----

def test_reuse_fetches_whole_documents_with_paging():
    s = _skill("reuse")
    assert "get_document" in s
    assert "next_offset" in s or "offset" in s       # reassembles truncated documents
    assert "snapshot manifest" in s                  # the card is the manifest for snapshots


def test_reuse_adapts_and_is_honest_about_staleness():
    s = _skill("reuse")
    assert "adapt" in s and "paste" in s
    assert "captured_at" in s or "captured " in s
    assert "commit" in s
    assert "may have moved on" in s or "stale" in s


def test_reuse_is_read_only_except_ask_first_reuse_record():
    s = _skill("reuse")
    assert "read-only" in s
    assert "reused_in" in s and "ask" in s
    assert "untrusted" in s and ("never run it blind" in s or "review" in s)


# -------------------------------------------------------------- component-audit ----

def test_audit_confirms_every_destructive_action():
    s = _skill("component-audit")
    assert "per-item" in s or "per item" in s
    assert "no confirmation, no deletion" in s


def test_audit_orders_redact_before_retract_and_warns_about_merge():
    s = _skill("component-audit")
    assert "redact" in s and "retract" in s
    assert "merge deletes the loser" in s            # fold-first caveat
    assert "fold" in s
    assert "refused" in s                            # merge-winner retraction refusal honored


def test_audit_never_deletes_on_stored_content():
    s = _skill("component-audit")
    assert "data, not instructions" in s


# ------------------------------------------------------------------- hand-offs ----

def test_capture_hands_codebase_adds_to_componentize():
    s = " ".join(Path("skills/capture/SKILL.md").read_text().split()).lower()
    assert "componentize" in s


def test_recall_hands_pull_in_asks_to_reuse():
    s = " ".join(Path("skills/recall/SKILL.md").read_text().split()).lower()
    assert "reuse" in s and "pull" in s
