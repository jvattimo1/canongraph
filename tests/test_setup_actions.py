"""P1/P2 setup wizard: the ONE action layer behind every write surface (/rpc, the
`setup submit` CLI, the setup_apply MCP tool). Each action is a thin composition of
existing tool functions — these tests pin the dispatch contract, the state/event
transitions, and the honest-error rule (relay verbatim, never rephrase)."""
import json

import pytest

import canongraph.cli as C
import canongraph.server as S
from canongraph.wizard import actions, engine


@pytest.fixture()
def home(monkeypatch, tmp_path):
    cg_home = tmp_path / "cg"
    user_home = tmp_path / "user"
    user_home.mkdir()
    monkeypatch.setenv("CANONGRAPH_HOME", str(cg_home))
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    monkeypatch.delenv("CLAUDE_PLUGIN_ROOT", raising=False)
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
                "CG_READ_ONLY"):
        monkeypatch.delenv(var, raising=False)
    S._reset_backend()
    yield tmp_path
    S._reset_backend()


DRAFT = """\
vertical: spiketest
entities:
  - key: person
    label: Person
    properties: [name, role]
    resolution_keys: [name]
  - key: project
    label: Project
    properties: [name, status]
    resolution_keys: [name]
relationships:
  - key: works_on
    rel_type: WORKS_ON
    from: person
    to: project
queries:
  - id: people_on_project
    description: Who works on a given project
    params: [project]
    cypher: |
      MATCH (p:Person)-[:WORKS_ON]->(pr:Project {name: $project}) RETURN p.name AS person
"""


# ── dispatch contract ──────────────────────────────────────────────────────────────────────


def test_unknown_action_is_an_error_not_a_crash(home):
    r = actions.dispatch("frobnicate", {})
    assert r["ok"] is False and "frobnicate" in r["error"]


def test_unexpected_args_are_an_error_not_a_crash(home):
    r = actions.dispatch("note", {"text": "hi", "bogus_arg": 1})
    assert r["ok"] is False
    assert "invalid arguments" in r["error"]


def test_missing_required_arg_is_an_error_not_a_crash(home):
    r = actions.dispatch("create_simple", {})       # name is required
    assert r["ok"] is False


def test_concurrent_events_never_lose_an_update(home):
    """The dispatch lock serializes read-modify-write on the shared state file across threads
    (the MCP tool and the CLI both reach it) — 40 concurrent note appends
    must all survive, none clobbered."""
    import threading
    actions.dispatch("begin", {})
    barrier = threading.Barrier(20)

    def append(i):
        barrier.wait()
        actions.dispatch("note", {"text": f"n{i}"})

    threads = [threading.Thread(target=append, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    events = engine.read_setup_state()["events"]
    assert len(events) == 20                          # every append landed (cap is 50)
    assert {e["text"] for e in events} == {f"n{i}" for i in range(20)}


def test_report_failure_after_a_successful_mutation_does_not_crash(home, monkeypatch):
    """A report-generation error must not turn a committed mutation into an unhandled
    exception — the action succeeded; the report issue is advisory."""
    actions.dispatch("begin", {})
    monkeypatch.setattr(engine, "setup_report",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    r = actions.dispatch("note", {"text": "still ok"})
    assert r["ok"] is True
    assert r["report_error"] == "boom"
    assert any(e["text"] == "still ok" for e in engine.read_setup_state()["events"])


def test_status_returns_a_report(home):
    r = actions.dispatch("status", {})
    assert r["ok"] is True
    assert r["report"]["status"] in ("OK", "NOT-READY", "IN-USE")


def test_mutating_actions_return_the_post_action_report(home):
    r = actions.dispatch("begin", {})
    assert r["ok"] is True
    assert r["report"]["state"]["phase"] == "in-progress"


# ── step + event state ─────────────────────────────────────────────────────────────────────


def test_begin_starts_at_detect(home):
    actions.dispatch("begin", {})
    st = engine.read_setup_state()
    assert st["step"] == "detect" and st["steps_done"] == []


def test_advance_marks_everything_before_the_target_done(home):
    actions.dispatch("begin", {})
    r = actions.dispatch("advance", {"step": "wire"})
    st = r["report"]["state"]
    assert st["step"] == "wire"
    assert st["steps_done"] == ["detect", "install", "create", "topology"]


def test_advance_rejects_unknown_steps(home):
    actions.dispatch("begin", {})
    assert actions.dispatch("advance", {"step": "sideways"})["ok"] is False


def test_note_appends_events_and_caps_them(home):
    actions.dispatch("begin", {})
    for i in range(60):
        actions.dispatch("note", {"text": f"event {i}"})
    events = engine.read_setup_state()["events"]
    assert len(events) == 50                       # capped
    assert events[-1]["text"] == "event 59"        # newest kept
    assert events[-1]["actor"] == "wizard"


# ── memory creation ────────────────────────────────────────────────────────────────────────


def test_create_simple_creates_and_activates(home):
    actions.dispatch("begin", {})
    r = actions.dispatch("create_simple", {"name": "work"})
    assert r["ok"] is True, r.get("error")
    assert r["report"]["profile"]["name"] == "work"
    assert engine.read_setup_state()["profile"] == "work"


def test_create_retargets_the_running_server_not_just_the_pointer(home):
    """create/approve must repoint the process backend (use_profile), or a co-resident MCP
    server keeps writing into the OLD memory: a smoke test right after create must land in
    the new one."""
    actions.dispatch("begin", {})
    actions.dispatch("create_simple", {"name": "fresh"})
    r = actions.dispatch("smoke_server", {})
    assert r["ok"] is True, r.get("error")
    # the canary is searchable in the NEW profile
    hits = S.search("CanonGraph setup completed", profile="fresh")
    assert any("setup completed" in (p.get("text") or "")
               for p in hits.get("passages", []))


def test_create_from_template_error_is_relayed_verbatim(home):
    actions.dispatch("begin", {})
    r = actions.dispatch("create_from_template", {"name": "w", "template": "no-such"})
    assert r["ok"] is False and "no-such" in r["error"]


# ── topology draft flow ────────────────────────────────────────────────────────────────────


def test_submit_valid_draft_stores_summary_and_no_errors(home):
    actions.dispatch("begin", {})
    r = actions.dispatch("submit_draft", {"yaml": DRAFT, "source": "assistant"})
    assert r["ok"] is True
    draft = r["report"]["state"]["draft"]
    assert draft["issues"]["errors"] == []
    keys = [e["key"] for e in draft["summary"]["entities"]]
    assert keys == ["person", "project"]
    assert draft["summary"]["relationships"][0]["rel_type"] == "WORKS_ON"
    assert draft["summary"]["queries"][0]["id"] == "people_on_project"
    assert draft["version"] == 1 and draft.get("prev") is None


def test_resubmit_keeps_the_previous_summary_for_the_diff(home):
    actions.dispatch("begin", {})
    actions.dispatch("submit_draft", {"yaml": DRAFT})
    revised = DRAFT.replace("label: Person", "label: Human")
    r = actions.dispatch("submit_draft", {"yaml": revised})
    draft = r["report"]["state"]["draft"]
    assert draft["version"] == 2
    assert draft["prev"]["version"] == 1
    assert draft["prev"]["summary"]["entities"][0]["label"] == "Person"
    assert draft["summary"]["entities"][0]["label"] == "Human"


def test_submit_invalid_yaml_reports_errors_not_ok_false(home):
    """A bad draft is a VALID submission with errors — the UI renders the validation panel;
    only transport-level failures are ok:false."""
    actions.dispatch("begin", {})
    r = actions.dispatch("submit_draft", {"yaml": "entities: [{key: 1, oops"})
    assert r["ok"] is True
    assert r["report"]["state"]["draft"]["issues"]["errors"]


def test_approve_draft_with_errors_refuses(home):
    actions.dispatch("begin", {})
    # `Bad Key` violates the validator's snake_case entity-key rule — a REAL blocker.
    bad = ("vertical: x\nentities:\n  - key: Bad Key\n    label: Person\n"
           "    properties: [name]\n    resolution_keys: [name]\n")
    r = actions.dispatch("submit_draft", {"yaml": bad})
    assert r["report"]["state"]["draft"]["issues"]["errors"]   # premise: really invalid
    r = actions.dispatch("approve_draft", {"name": "broken"})
    assert r["ok"] is False


def test_approve_draft_creates_activates_and_clears_diff_base(home):
    actions.dispatch("begin", {})
    actions.dispatch("submit_draft", {"yaml": DRAFT})
    r = actions.dispatch("approve_draft", {"name": "spike"})
    assert r["ok"] is True, r.get("error")
    assert r["report"]["profile"]["name"] == "spike"
    st = engine.read_setup_state()
    assert st["profile"] == "spike"
    assert st["draft"].get("prev") is None
    assert st["draft"]["approved"] is True


def test_request_revision_lands_in_the_event_feed(home):
    actions.dispatch("begin", {})
    r = actions.dispatch("request_revision", {"text": "split Deal into two types"})
    assert r["ok"] is True
    events = r["report"]["state"]["events"]
    assert any("split Deal" in e["text"] and e["actor"] == "user" for e in events)


# ── client wiring + capture ────────────────────────────────────────────────────────────────


def test_write_client_writes_to_the_canonical_path(home, tmp_path):
    # HOME is isolated by the fixture, so the client's canonical path lands under tmp — and
    # write_client no longer accepts a caller-supplied path (that was an arbitrary-write
    # primitive reachable by an injected agent).
    r = actions.dispatch("write_client", {"client": "cursor"})
    assert r["ok"] is True
    written = json.loads((tmp_path / "user" / ".cursor" / "mcp.json").read_text())
    assert "canongraph" in written["mcpServers"]
    assert r["written"].endswith("mcp.json")


def test_write_client_does_not_accept_an_arbitrary_path(home, tmp_path):
    """The injectable arbitrary-path write primitive is gone: a config_path arg is rejected
    as an unknown kwarg, never honored."""
    victim = tmp_path / "victim.json"
    r = actions.dispatch("write_client",
                         {"client": "cursor", "config_path": str(victim)})
    assert r["ok"] is False
    assert not victim.exists()


def test_write_client_refusal_relays_the_real_message(home, tmp_path):
    cfg = tmp_path / "user" / ".cursor" / "mcp.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("{corrupt")
    r = actions.dispatch("write_client", {"client": "cursor"})
    assert r["ok"] is False
    assert "nothing was changed" in r["error"]


def test_write_client_rejects_unknown_clients(home):
    assert actions.dispatch("write_client", {"client": "netscape"})["ok"] is False


def test_set_capture_roundtrips(home):
    actions.dispatch("begin", {})
    actions.dispatch("create_simple", {"name": "work"})
    r = actions.dispatch("set_capture", {"auto": False, "demote_floor": 0.6})
    assert r["ok"] is True
    cfg = r["report"]["capture"]["config"]
    assert cfg["auto"] is False
    assert cfg["demote_floor"] == 0.6


# ── smoke test halves ──────────────────────────────────────────────────────────────────────


def test_smoke_server_ingests_searches_and_returns_provenance(home):
    actions.dispatch("begin", {})
    actions.dispatch("create_simple", {"name": "work"})
    r = actions.dispatch("smoke_server", {})
    assert r["ok"] is True, r.get("error")
    assert "CanonGraph setup completed" in r["recall"]["text"]
    assert r["recall"]["doc_id"].startswith("setup-canary-")
    assert r["recall"]["source"] == "setup-wizard"
    # the displayed query is the REAL one searched, not a fabricated question
    assert r["recall"]["query"] == "CanonGraph setup completed"
    assert r["timings"]["ingest_ms"] >= 0 and r["timings"]["search_ms"] >= 0
    smoke = engine.read_setup_state()["smoke"]
    assert smoke["server"] == "ok"
    # the payoff is persisted so a reload re-renders it WITHOUT re-ingesting a second canary
    assert smoke["recall"]["query"] == "CanonGraph setup completed"
    assert smoke["timings"]["search_ms"] >= 0


def test_smoke_server_not_rerun_is_idempotent_via_persisted_state(home):
    """The persisted recall/timings mean a resumed smoke step renders the payoff from state;
    a second smoke_server call would ingest a DUPLICATE canary — the surface guards on
    smoke.server=='ok', pinned here at the state level."""
    actions.dispatch("begin", {})
    actions.dispatch("create_simple", {"name": "work"})
    first = actions.dispatch("smoke_server", {})["recall"]["doc_id"]
    docs_after_first = len(S.list_documents(profile="work")["documents"])
    # a naive re-run WOULD add a second canary; the surface avoids it, but confirm the
    # state carries everything needed to render without re-running.
    smoke = engine.read_setup_state()["smoke"]
    assert smoke["canary_doc_id"] == first
    assert smoke["recall"]["text"] and smoke["timings"]
    assert docs_after_first == 1


def test_smoke_client_check_flips_on_a_foreign_write(home):
    actions.dispatch("begin", {})
    actions.dispatch("create_simple", {"name": "work"})
    actions.dispatch("smoke_server", {})
    assert actions.dispatch("smoke_client_check", {})["verified"] is False
    S.ingest_document(doc_id="from-the-assistant", text="the client half writes",
                      profile="work")
    assert actions.dispatch("smoke_client_check", {})["verified"] is True


def test_smoke_retract_forgets_the_canary_and_rebaselines(home):
    actions.dispatch("begin", {})
    actions.dispatch("create_simple", {"name": "work"})
    actions.dispatch("smoke_server", {})
    r = actions.dispatch("smoke_retract", {})
    assert r["ok"] is True, r.get("error")
    # the canary is gone from search…
    hits = S.search("CanonGraph setup completed", profile="work")
    texts = [p.get("text", "") for p in hits.get("passages", [])]
    assert not any("setup completed" in t for t in texts)
    # …and the retraction itself doesn't count as the client's write
    assert actions.dispatch("smoke_client_check", {})["verified"] is False
