"""The "build the graph from this document" handoff.

THE BUG THIS EXISTS FOR. A user drops a PDF on the desktop app. It ingests perfectly — chunks,
searchable, citable — and then Graph shows ONE node and Review is empty, so the app looks broken.
It is not: the engine contains NO LLM, `ingest_file` makes ZERO proposals, and turning text into
entities and relationships is a SEPARATE pass an agent performs over MCP, proposing facts a human
accepts in Review. The app never said any of that, and it had no way to.

Three things are tested here, all engine-side:
  1. client detection tells the truth about CLAUDE CODE (it lives in ~/.claude.json and was the
     one client silently omitted from the rail);
  2. WIRED and LAUNCHABLE are separate facts, exposed separately, and only agents with a real
     prompt-taking CLI can ever be launch targets;
  3. an extraction request is RECORDED, as a non-materializing event on the source-of-truth log,
     and surfaced on the documents listing.

Every test below carries the VERBATIM mutation that was applied to production code to confirm it
fails, then reverted to confirm it passes.
"""
import json
import os
import stat

import pytest
from starlette.testclient import TestClient

import canongraph.server as S
from canongraph import desktop_clients as DC


# ---------------------------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------------------------

@pytest.fixture()
def fake_home(tmp_path, monkeypatch):
    """An isolated HOME so the client probes read OUR config files, not the developer's.

    `cli._client_config_path` builds every path from `os.path.expanduser("~")`, which reads
    $HOME on posix — so setting it redirects all four probes at once, with no path duplication
    here."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    # Also isolate CLI resolution from the DEVELOPER's machine. `_EXTRA_BIN_DIRS` names real
    # absolute prefixes (/opt/homebrew/bin, /usr/local/bin, ...) where a real `claude`/`codex`
    # may well be installed — this test file's first run found the host's own
    # /opt/homebrew/bin/codex and reported launchable=True for a fixture that had deliberately
    # installed no such binary. Keep only the HOME-relative entries, which the fake HOME
    # redirects; the absolute ones are pinned separately, by
    # test_extra_bin_dirs_covers_the_verified_install_locations.
    monkeypatch.setattr(DC, "_EXTRA_BIN_DIRS",
                        tuple(d for d in DC._EXTRA_BIN_DIRS if d.startswith("~")))
    return home


def _write_claude_json(home, servers):
    """Write ~/.claude.json in Claude Code's real shape: a top-level `mcpServers` map. (Verified
    against the live file on the machine this was built for: `canongraph` sits at top level, not
    under `projects.<path>.mcpServers`.)"""
    (home / ".claude.json").write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")


def _make_executable(directory, name):
    """Create `directory/name` as a real executable file and return its absolute path."""
    directory.mkdir(parents=True, exist_ok=True)
    p = directory / name
    p.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    p.chmod(p.stat().st_mode | stat.S_IXUSR)
    return str(p)


@pytest.fixture()
def rest(tmp_path, monkeypatch):
    """A REST client over a real SQLite-backed memory (the desktop app's own transport)."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_AUTH_TOKEN", "CG_TOKENS"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    P.create_profile("handoff", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("handoff")
    S._reset_backend()
    yield TestClient(S.build_rest_app())
    S._reset_backend()


def _ingest_doc(doc_id="q3-memo", text="Acme Corp closed a Series B in March."):
    S.ingest_document(doc_id=doc_id, text=text, source="q3-memo.pdf")
    return doc_id


# ---------------------------------------------------------------------------------------------
# TASK 1 — Claude Code detection
# ---------------------------------------------------------------------------------------------

def test_rail_reports_claude_code_wired_from_dot_claude_json(fake_home):
    """The rail omitted Claude Code entirely, so it said "Claude Desktop: not wired" while the
    ONE agent that was actually wired went unmentioned. Claude Code registers canongraph in
    ~/.claude.json; that must reach the rail as a client named "Claude Code".

    DELIBERATE BREAK (applied, confirmed failing, reverted) — canongraph/desktop_clients.py,
    restoring the pre-fix roster:

        _RAIL_CLIENTS = [
            ("claude-desktop", "Claude Desktop", "claude-desktop"),
            ("cursor", "Cursor", "cursor"),
            ("codex", "Codex", "codex"),
        ]

    => FAILED: KeyError 'Claude Code' — no such row in the rail.
    """
    _write_claude_json(fake_home, {"canongraph": {"command": "canongraph"}})

    rows = {r["client"]: r for r in DC.detect_clients()}

    assert rows["Claude Code"]["wired"] is True
    assert rows["Claude Code"]["path"] == str(fake_home / ".claude.json")
    # The rail gains a ROW, not a key: the existing shape contract
    # (tests/test_rest_desktop_routes.py) must keep holding.
    assert set(rows["Claude Code"]) == {"client", "wired", "path"}
    # Do not widen: the three clients that were already on the rail keep reporting exactly what
    # they reported before, and an unwired one is False rather than "unknown".
    assert rows["Claude Desktop"]["wired"] is False
    assert rows["Cursor"]["wired"] is False
    assert rows["Codex"]["wired"] is False


def test_claude_code_is_not_wired_when_its_config_names_other_servers(fake_home):
    """The other half of the fix: a ~/.claude.json that exists and has MCP servers but no
    canongraph must report wired=False. A detector that reported "wired" for the file's mere
    existence would be a different lie in the same place.

    DELIBERATE BREAK (applied, confirmed failing, reverted) — canongraph/desktop_clients.py:

        "wired": wiring[probe_key]["wired"] is not None,

    => FAILED: assert True is False — an unwired-but-present config reported as connected.
    """
    _write_claude_json(fake_home, {"some-other-server": {"command": "other"}})

    rows = {r["client"]: r for r in DC.detect_clients()}
    assert rows["Claude Code"]["wired"] is False


def test_unreadable_claude_json_collapses_to_not_wired_never_raises(fake_home):
    """`client_wiring()`'s probes are three-state (True/False/None-for-unknown). The rail has a
    two-state pip, so None must collapse to False — never a guess, never surfaced as connected,
    and never an exception on exactly the broken machine this detection exists for.

    DELIBERATE BREAK (applied, confirmed failing, reverted) — canongraph/desktop_clients.py:

        "wired": bool(wiring[probe_key]["wired"] is not False),

    => FAILED: assert True is False — a corrupt config rendered as a connected client.
    """
    (fake_home / ".claude.json").write_text("{not: valid json", encoding="utf-8")

    rows = {r["client"]: r for r in DC.detect_clients()}
    assert rows["Claude Code"]["wired"] is False


# ---------------------------------------------------------------------------------------------
# TASK 2 — wired vs launchable
# ---------------------------------------------------------------------------------------------

def test_wired_and_launchable_are_independent_facts(fake_home, monkeypatch):
    """The two facts must not be collapsed. Claude Code here is WIRED but has no CLI on the
    machine; Codex here has a CLI but is NOT wired. Both combinations are real, and the UI has
    to be able to tell them apart because they need different fixes.

    DELIBERATE BREAK (applied, confirmed failing, reverted) — canongraph/desktop_clients.py in
    detect_agents(), the "available means both" collapse this test exists to forbid:

            "launchable": cli_path is not None and wiring[probe_key]["wired"] is True,

    => FAILED: assert False is True — Codex reported not-launchable purely because it was
       unwired, hiding the fact that its CLI is sitting right there.
    """
    _write_claude_json(fake_home, {"canongraph": {"command": "canongraph"}})
    bindir = fake_home / "tools"
    codex_path = _make_executable(bindir, "codex")
    monkeypatch.setenv("PATH", str(bindir))

    agents = {a["id"]: a for a in DC.detect_agents()}

    assert agents["claude-code"]["wired"] is True
    assert agents["claude-code"]["launchable"] is False
    assert agents["claude-code"]["cli_path"] is None

    assert agents["codex"]["wired"] is False
    assert agents["codex"]["launchable"] is True
    assert agents["codex"]["cli_path"] == codex_path


def test_cli_is_found_without_a_shell_path_the_gui_launch_case(fake_home, monkeypatch):
    """`server._write_canongraph_bin_marker` documents the caveat that applies directly here: a
    GUI-launched app does NOT inherit your shell's PATH. A Tauri bundle starts with roughly
    /usr/bin:/bin, so a bare shutil.which("claude") returns None for a `claude` that lives in
    ~/.local/bin — and the app would report "not launchable" about the agent the user runs every
    day. Resolution must look past the process PATH.

    DELIBERATE BREAK (applied, confirmed failing, reverted) — canongraph/desktop_clients.py in
    resolve_agent_cli, returning after the PATH lookup so the _EXTRA_BIN_DIRS fallback is never
    reached (the naive lookup this fallback exists to replace):

        found = shutil.which(binary)
        return os.path.abspath(found) if found else None
        for raw in _EXTRA_BIN_DIRS:

    => FAILED: assert False is True — the GUI-launched app could not see ~/.local/bin/claude.
    """
    claude_path = _make_executable(fake_home / ".local" / "bin", "claude")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")   # what a macOS GUI launch actually hands you

    agents = {a["id"]: a for a in DC.detect_agents()}
    assert agents["claude-code"]["launchable"] is True
    assert agents["claude-code"]["cli_path"] == claude_path


def test_claude_desktop_and_cursor_are_never_offered_as_launch_targets(fake_home, monkeypatch):
    """This app has shipped a false affordance three times. Neither Claude Desktop nor Cursor
    has a prompt-taking CLI, so neither may EVER report launchable — not even when a binary of
    that name is on PATH and the client is fully wired.

    DELIBERATE BREAK (applied, confirmed failing, reverted) — canongraph/desktop_clients.py:

        _AGENT_CLI = {
            "claude-code": "claude",
            "codex": "codex",
            "cursor": "cursor",
            "claude-desktop": "claude-desktop",
        }

    => FAILED: assert True is False — Cursor offered as a launch target it cannot honor.
    """
    bindir = fake_home / "tools"
    _make_executable(bindir, "cursor")
    _make_executable(bindir, "claude-desktop")
    monkeypatch.setenv("PATH", str(bindir))
    (fake_home / ".cursor").mkdir()
    (fake_home / ".cursor" / "mcp.json").write_text(
        json.dumps({"mcpServers": {"canongraph": {"command": "canongraph"}}}), encoding="utf-8")

    agents = {a["id"]: a for a in DC.detect_agents()}

    assert agents["cursor"]["wired"] is True          # wired, and STILL not launchable
    assert agents["cursor"]["launchable"] is False
    assert agents["cursor"]["cli_path"] is None
    assert agents["claude-desktop"]["launchable"] is False
    assert agents["claude-desktop"]["cli_path"] is None


def test_a_non_executable_file_named_claude_is_not_launchable(fake_home, monkeypatch):
    """A README, a directory, or a downloaded-but-not-chmod'ed file named `claude` is not a
    thing we can start. Offering it produces the same broken handoff as offering nothing, minus
    the honesty.

    The non-executable file is planted in ~/.local/bin, NOT on PATH, on purpose: the PATH arm is
    `shutil.which`, which already applies both conditions itself, so a PATH-based fixture would
    exercise the standard library instead of the FALLBACK loop this repo owns. (It did exactly
    that on the first pass — the mutation below did not break the test, so the test was moved to
    the fallback path rather than the mutation being weakened.) The `codex` DIRECTORY on PATH
    keeps the shutil.which arm covered alongside it.

    DELIBERATE BREAK (applied, confirmed failing, reverted) — canongraph/desktop_clients.py in
    resolve_agent_cli's _EXTRA_BIN_DIRS loop, dropping the file+executable conditions:

            if os.path.exists(candidate):

    => FAILED: assert True is False — a plain non-executable file offered as a launch target.
    """
    bindir = fake_home / "tools"
    bindir.mkdir()
    (bindir / "codex").mkdir()                                # a DIRECTORY named codex, ON PATH
    monkeypatch.setenv("PATH", str(bindir))

    localbin = fake_home / ".local" / "bin"                   # a fallback dir, NOT on PATH
    localbin.mkdir(parents=True)
    (localbin / "claude").write_text("not a program\n", encoding="utf-8")
    (localbin / "claude").chmod(stat.S_IRUSR | stat.S_IWUSR)  # readable, NOT executable

    agents = {a["id"]: a for a in DC.detect_agents()}
    assert agents["claude-code"]["launchable"] is False
    assert agents["claude-code"]["cli_path"] is None
    assert agents["codex"]["launchable"] is False
    assert agents["codex"]["cli_path"] is None


def test_extra_bin_dirs_covers_the_verified_install_locations():
    """The fake-HOME fixture above strips the ABSOLUTE prefixes so the other tests cannot read
    the developer's machine — which would leave nothing checking that those prefixes are still in
    the list. Pin them here, against the two locations verified on the machine this shipped for:
    `claude` 2.1.235 at ~/.local/bin/claude, `codex` 0.146.0 at /opt/homebrew/bin/codex.

    DELIBERATE BREAK (applied, confirmed failing, reverted) — canongraph/desktop_clients.py:

        _EXTRA_BIN_DIRS = (
            "~/bin",
            "/usr/local/bin",
            "/usr/bin",
        )

    => FAILED: assert '~/.local/bin' in ('~/bin', '/usr/local/bin', '/usr/bin') — the two
       locations the two real agent CLIs actually live in, dropped.
    """
    assert "~/.local/bin" in DC._EXTRA_BIN_DIRS       # verified: `claude` installs here
    assert "/opt/homebrew/bin" in DC._EXTRA_BIN_DIRS  # verified: `codex` installs here


def test_agents_route_serves_the_roster(rest, fake_home, monkeypatch):
    """The REST surface the desktop UI reads. Pin the BODY, not the status: a handler returning
    {"agents": []} would pass a status check and leave the UI with nothing to offer.

    DELIBERATE BREAK (applied, confirmed failing, reverted) — canongraph/server.py, removing the
    route registration from build_rest_app:

        # Route("/v1/agents", _rest_agents, methods=["GET"]),

    => FAILED: assert 404 == 200.
    """
    _write_claude_json(fake_home, {"canongraph": {"command": "canongraph"}})
    claude_path = _make_executable(fake_home / "tools", "claude")
    monkeypatch.setenv("PATH", str(fake_home / "tools"))

    resp = rest.get("/v1/agents")
    assert resp.status_code == 200
    agents = {a["id"]: a for a in resp.json()["agents"]}

    assert agents["claude-code"] == {
        "id": "claude-code",
        "name": "Claude Code",
        "wired": True,
        "launchable": True,
        "openable": False,
        "cli_path": claude_path,
        "config_path": str(fake_home / ".claude.json"),
    }
    assert agents["claude-desktop"]["launchable"] is False
    assert agents["cursor"]["launchable"] is False


# ---------------------------------------------------------------------------------------------
# TASK 3 — recording that extraction was requested
# ---------------------------------------------------------------------------------------------

def test_request_extraction_records_a_marker_and_the_listing_reports_it(rest):
    """The whole point: after a request, the documents listing can say "waiting for an agent to
    read this" instead of showing an empty Review queue that reads as a broken app.

    DELIBERATE BREAK (applied, confirmed failing, reverted) — canongraph/server.py in
    _list_documents_impl, dropping the exposure:

            "extraction_requested_at": None,
            "extraction_requested_agent": None,

    => FAILED: assert None is not None — the request was recorded but invisible to the UI, which
       is exactly the state this feature exists to end.
    """
    doc_id = _ingest_doc()

    before = {d["doc_id"]: d for d in rest.get("/v1/documents").json()["documents"]}
    assert before[doc_id]["extraction_requested_at"] is None
    assert before[doc_id]["extraction_requested_agent"] is None

    resp = rest.post("/v1/documents/request_extraction",
                     json={"doc_id": doc_id, "agent": "claude-code"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["doc_id"] == doc_id
    assert body["agent"] == "claude-code"
    requested_at = body["requested_at"]
    assert requested_at.endswith("+00:00")   # UTC, ISO-8601 — not a naive local timestamp

    after = {d["doc_id"]: d for d in rest.get("/v1/documents").json()["documents"]}
    assert after[doc_id]["extraction_requested_at"] == requested_at
    assert after[doc_id]["extraction_requested_agent"] == "claude-code"

    # It is on the LOG, as a contentless marker — no document text travelled with it.
    events = [e for e in S._store().read_events() if e["kind"] == "extraction_requested"]
    assert len(events) == 1
    assert events[0]["payload"]["target"] == {"type": "document", "doc_id": doc_id}
    assert events[0]["payload"]["requested_at"] == requested_at
    assert "Acme Corp closed a Series B" not in json.dumps(events[0]["payload"])


def test_the_marker_materializes_nothing_and_a_full_rebuild_is_unchanged(rest):
    """Replay determinism is the core invariant. This kind's `apply` is None, so neither
    backend's materialization loop touches state on its account — a full rebuild_from_log must
    reproduce byte-identical materialized state, and the request must still be readable off the
    log afterwards.

    DELIBERATE BREAK (applied, confirmed failing, reverted) — canongraph/backends/kinds.py,
    giving the kind a materialization body (the shape a "just flip a column on the document"
    mechanism would take):

        def _apply_extraction_requested(store, cursor, ev, ctx) -> None:
            store._apply_demotion(cursor, ev["payload"], True)


        register(KindHandler("extraction_requested", _validate_extraction_requested,
                              is_marker=True, forces_full_replay=False, materializes=True,
                              apply=_apply_extraction_requested))

    => FAILED: assert s.current_documents() == docs_before — the rebuild produced materialized
       state the incremental path never produced, which is replay divergence exactly.

    A SECOND, weaker mutation (also applied, confirmed failing, reverted) — the same registration
    with `materializes=True` and NO apply — does not reach this test at all; it is caught upstream
    by tests/test_kind_registry.py (test_every_materializing_kind_has_an_apply_callable and both
    parametrizations of test_materializing_kinds_actually_dispatch_through_the_registry, 3 failed),
    which refuses the dishonest declaration before it can diverge between the two stores.
    """
    doc_id = _ingest_doc()
    s = S._store()

    docs_before = s.current_documents()
    entities_before = s.current_entities()

    rest.post("/v1/documents/request_extraction", json={"doc_id": doc_id})
    listed_before = {d["doc_id"]: d for d in rest.get("/v1/documents").json()["documents"]}
    requested_at = listed_before[doc_id]["extraction_requested_at"]
    assert requested_at is not None

    with s.write_lock():
        s.replay()

    assert s.current_documents() == docs_before
    assert s.current_entities() == entities_before
    listed_after = {d["doc_id"]: d for d in rest.get("/v1/documents").json()["documents"]}
    assert listed_after[doc_id]["extraction_requested_at"] == requested_at


def test_requested_at_comes_from_the_payload_not_the_rows_insert_clock(rest):
    """"Identical bytes must mean the identical thing." The timestamp lives IN the payload, so an
    event exported to a teammate and imported there reports the same requested_at as the log it
    came from — the row's `ts` column is the local database's insert clock and would not.

    DELIBERATE BREAK (applied, confirmed failing, reverted) — canongraph/server.py in
    _extraction_requests, reading the arrival time instead of the payload:

        latest[doc_id] = {"requested_at": ev["ts"],
                          "actor": p.get("actor"),
                          "agent": p.get("agent")}

    => FAILED: assert '2019-01-02T03:04:05+00:00' == '2026-08-19 ...' — the same bytes reported a
       different meaning depending on when they arrived.
    """
    doc_id = _ingest_doc()
    s = S._store()
    with s.write_lock():
        s.append_events([{"kind": "extraction_requested", "payload": {
            "target": {"type": "document", "doc_id": doc_id},
            "actor": "joe",
            "requested_at": "2019-01-02T03:04:05+00:00",
        }}])

    listed = {d["doc_id"]: d for d in rest.get("/v1/documents").json()["documents"]}
    assert listed[doc_id]["extraction_requested_at"] == "2019-01-02T03:04:05+00:00"


def test_the_latest_request_wins(rest):
    """Asking again after an agent failed to finish is a real thing a user does. The fold takes
    the latest marker per document, exactly as prune.current_verifications does.

    DELIBERATE BREAK (applied, confirmed failing, reverted) — canongraph/server.py in
    _extraction_requests, keeping the FIRST marker instead of the latest:

        latest.setdefault(doc_id, {"requested_at": p.get("requested_at"),
                                   "actor": p.get("actor"),
                                   "agent": p.get("agent")})

    => FAILED: assert 'codex' == 'claude-code' — a stale first request shown forever.
    """
    doc_id = _ingest_doc()
    first = rest.post("/v1/documents/request_extraction",
                      json={"doc_id": doc_id, "agent": "claude-code"}).json()
    second = rest.post("/v1/documents/request_extraction",
                       json={"doc_id": doc_id, "agent": "codex"}).json()
    assert first["requested_at"] != second["requested_at"]

    listed = {d["doc_id"]: d for d in rest.get("/v1/documents").json()["documents"]}
    assert listed[doc_id]["extraction_requested_agent"] == "codex"
    assert listed[doc_id]["extraction_requested_at"] == second["requested_at"]


def test_request_for_an_unknown_document_is_404_with_a_structural_reason(rest):
    """A request pointing at nothing would produce exactly the confusion this feature removes.
    Refuse it — with a machine-readable `reason`, so the UI branches on structure rather than
    parsing prose, and without echoing the caller's own doc_id back at it.

    DELIBERATE BREAK (applied, confirmed failing, reverted) — canongraph/server.py in
    record_extraction_request, dropping the existence check:

        # if s.get_document(doc_id) is None:
        #     raise KeyError(doc_id)

    => FAILED: assert 200 == 404 — a request recorded against a document that does not exist.
    """
    _ingest_doc()
    resp = rest.post("/v1/documents/request_extraction", json={"doc_id": "no-such-doc"})
    assert resp.status_code == 404
    assert resp.json()["reason"] == "unknown_document"
    assert "no-such-doc" not in resp.json()["error"]
    assert [e for e in S._store().read_events() if e["kind"] == "extraction_requested"] == []


def test_a_non_document_target_is_refused_at_append(rest):
    """Validation runs on APPEND, never on replay. There is nothing to extract from an entity or
    an edge, so a marker aimed at one is a caller bug that must never enter the log — once it is
    in there, every future replay carries it and no rebuild-based tool can reach in and remove it.

    DELIBERATE BREAK (applied, confirmed failing, reverted) —
    canongraph/backends/kinds.py in _validate_extraction_requested, reusing the looser pruning
    marker validator:

        _validate_pruning_marker("extraction_requested", payload)

    => FAILED: DID NOT RAISE — an entity-targeted extraction request accepted into the log.
    """
    s = S._store()
    with pytest.raises(ValueError) as exc:
        with s.write_lock():
            s.append_events([{"kind": "extraction_requested", "payload": {
                "target": {"type": "entity", "entity_type": "company", "key": "acme"},
                "actor": "joe", "requested_at": "2026-08-19T00:00:00+00:00"}}])
    assert "must be 'document'" in str(exc.value)
    assert [e for e in s.read_events() if e["kind"] == "extraction_requested"] == []


def test_a_marker_with_no_requested_at_is_refused_at_append(rest):
    """`requested_at` is what the listing renders, so it is required rather than optional-with-a-
    fallback: a fallback to the row's `ts` is precisely the "identical bytes, different meaning"
    mechanism the payload-carried timestamp exists to avoid.

    DELIBERATE BREAK (applied, confirmed failing, reverted) —
    canongraph/backends/kinds.py in _validate_extraction_requested, dropping the last check:

        # if not isinstance(payload.get("requested_at"), str) or not payload["requested_at"]:
        #     raise ValueError("extraction_requested event requires a payload.requested_at string")

    => FAILED: DID NOT RAISE — a timestampless marker accepted, and the listing would then have
       shown extraction_requested_at: null for a document that HAD been requested.
    """
    s = S._store()
    with pytest.raises(ValueError) as exc:
        with s.write_lock():
            s.append_events([{"kind": "extraction_requested", "payload": {
                "target": {"type": "document", "doc_id": "q3-memo"}, "actor": "joe"}}])
    assert "requested_at" in str(exc.value)


def test_request_extraction_is_blocked_in_read_only_mode(rest, monkeypatch):
    """It appends to the source-of-truth log, so it is a WRITE and carries the same blast-radius
    control every other write route does.

    DELIBERATE BREAK (applied, confirmed failing, reverted) — canongraph/server.py in
    _rest_request_extraction:

        # if _read_only():
        #     raise _RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")

    => FAILED: assert 200 == 403, and an event landed on a log that was supposed to be frozen.
    """
    doc_id = _ingest_doc()
    monkeypatch.setenv("CG_READ_ONLY", "1")

    resp = rest.post("/v1/documents/request_extraction", json={"doc_id": doc_id})
    assert resp.status_code == 403
    assert resp.json()["error"] == "read-only mode (CG_READ_ONLY=1): writes are disabled"
    assert [e for e in S._store().read_events() if e["kind"] == "extraction_requested"] == []


def test_agent_label_must_be_a_string_and_is_capped(rest):
    """The `agent` label reaches the log from an HTTP body — untrusted input that gets STORED. A
    non-string is refused; an absurdly long one is truncated rather than appended whole.

    DELIBERATE BREAK (applied, confirmed failing, reverted) — canongraph/server.py in
    record_extraction_request:

        agent = agent.strip()

    => FAILED: assert 5000 == 64 — an unbounded caller-supplied string written into the
       source-of-truth log.
    """
    doc_id = _ingest_doc()

    bad = rest.post("/v1/documents/request_extraction", json={"doc_id": doc_id, "agent": 7})
    assert bad.status_code == 400
    assert bad.json()["error"] == "'agent' must be a string"

    ok = rest.post("/v1/documents/request_extraction",
                   json={"doc_id": doc_id, "agent": "x" * 5000})
    assert ok.status_code == 200
    assert len(ok.json()["agent"]) == 64
    listed = {d["doc_id"]: d for d in rest.get("/v1/documents").json()["documents"]}
    assert len(listed[doc_id]["extraction_requested_agent"]) == 64


def test_listing_still_reports_every_pre_existing_field(rest):
    """Do not widen a fix. The two new keys are additive; nothing the desktop app already reads
    off this listing may have changed shape.

    DELIBERATE BREAK (applied, confirmed failing, reverted) — canongraph/server.py in
    _list_documents_impl, renaming an existing key while adding the new ones:

            "doc": doc_id,

    => FAILED: KeyError 'doc_id' — an additive change that silently broke the existing contract.
    """
    doc_id = _ingest_doc()
    row = {d["doc_id"]: d for d in rest.get("/v1/documents").json()["documents"]}[doc_id]
    for key in ("doc_id", "source", "byte_size", "demoted", "document_version_id",
                "asset_id", "chunk_count", "observed_at"):
        assert key in row, key
    assert row["source"] == "q3-memo.pdf"
    assert row["chunk_count"] is not None and row["chunk_count"] > 0
