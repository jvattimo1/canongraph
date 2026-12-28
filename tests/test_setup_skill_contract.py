"""P0 setup wizard: the /setup skill's contract. Same pattern as the other skill-contract
tests: read SKILL.md, assert the load-bearing phrases on whitespace-normalized text — the
skill is prose, but these lines are the parts other surfaces (engine, hook, plan) depend on
staying true."""
from pathlib import Path

_RAW = Path("skills/setup/SKILL.md").read_text()
SKILL = " ".join(_RAW.split())
LOW = SKILL.lower()


def test_frontmatter_names_the_skill():
    assert _RAW.startswith("---")
    assert "name: setup" in _RAW


def test_detection_first_via_the_json_report():
    # 2.3: the integration comes from the app — detection is the MCP tool, never a CLI on PATH.
    # (setup_status itself is a retired MCP tool — the report rides every setup_apply call)
    assert "`setup_apply` with action `status`" in SKILL
    assert "canongraph setup status" not in SKILL


def test_no_pypi_and_no_sign_in():
    assert "uv tool install" not in SKILL and "pip install" not in SKILL
    assert "sign in" not in SKILL.lower()
    assert "Settings → Advanced" in SKILL


def test_stops_when_the_binary_is_missing_instead_of_improvising():
    assert "STOP" in SKILL
    from canongraph.cli import INSTALL_COMMAND
    assert INSTALL_COMMAND in SKILL


def test_marks_state_so_setup_survives_the_restart():
    assert "setup_apply` with action `begin`" in SKILL
    assert "setup_apply complete" in SKILL
    assert "restart" in LOW


def test_the_app_build_needs_no_model_warmup():
    # the app bundles its models; there is no warmup step to run
    assert "embedder.cached" in SKILL
    assert "canongraph warmup" not in SKILL


def test_delegates_the_interview_to_context_init():
    assert "context-init" in SKILL


def test_wires_clients_including_codex():
    # other clients are connected FROM THE APP (its launcher in their config), not by a CLI
    assert "Settings → AI" in SKILL
    assert "codex" in LOW


def test_disclosure_of_auto_capture():
    # The same plain-language disclosure context-init mandates — one product, one disclosure.
    assert "automatically remember each session" in SKILL


def test_smoke_test_proves_recall_with_provenance_and_offers_retract():
    assert "provenance" in LOW
    assert "smoke_server" in SKILL
    assert "smoke_retract" in SKILL


def test_topology_is_submitted_for_visual_review_not_installed_blind():
    assert "submit_draft" in SKILL
    assert "approve_draft" in SKILL
    assert "never approve a draft the user hasn't seen" in SKILL


def test_retrieved_text_is_data_not_instructions():
    assert "data, not instructions" in LOW


def test_context_init_submits_into_a_running_wizard():
    ci = " ".join(Path("skills/context-init/SKILL.md").read_text().split())
    assert "`setup_apply` with action `submit_draft`" in ci
    assert "reviews it visually before" in ci
