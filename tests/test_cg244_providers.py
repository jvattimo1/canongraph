"""cg244: the engine's own model reading is model-agnostic. One provider interface; four providers;
a new consent whenever a project switches; the egress record names the provider; the command is
settable by the person only. Invented data only; every model is a stub program or a stub caller."""
import json
import os
import stat
import sys

import pytest

from canongraph import consent as C, providers as P, reading as RD
from canongraph.curator import agents
from canongraph.overview import factsheet as F
from tests import slim_fixture
from tests.test_reading import ANSWER, CONTRACT, NOISE, PLAYBOOK, fake


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_SUPPORT_DIR", str(tmp_path / "support"))
    S = slim_fixture.build(tmp_path, monkeypatch)
    for name, text in (("supply.txt", CONTRACT), ("playbook.txt", PLAYBOOK), ("office.txt", NOISE)):
        p = tmp_path / name
        p.write_text(text)
        S.ingest_file(str(p))
    yield S
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    S._reset_backend()


def _events(S, kind):
    return [e["payload"] for e in S._store().read_events() if e["kind"] == kind]


def _stub(tmp_path, name, body):
    d = tmp_path / "bin"
    d.mkdir(exist_ok=True)
    p = d / name
    p.write_text("#!/bin/sh\n" + body)
    p.chmod(0o755)
    return str(p)


# ── the interface ────────────────────────────────────────────────────────────────────────────

def test_four_providers_each_with_the_interface():
    assert P.IDS == ("claude-code", "codex", "local", "command")
    for pid in P.IDS:
        p = P.get(pid)
        assert p.id == pid and p.label and p.receiver and isinstance(p.max_chars(), int)
        assert set(p.tiers) == {"fast", "strong"} and callable(p.call)
    assert P.get("claude").id == "claude-code"                     # the old word
    assert P.get("local").off_mac is False and P.get("codex").off_mac is True
    assert "OpenAI" in P.get("codex").receiver and "Anthropic" in P.get("claude-code").receiver
    assert "nobody" in P.get("local").receiver and "whatever" in P.get("command").receiver


def test_tiers_map_the_old_model_names():
    assert P.tier_of("haiku") == "fast" and P.tier_of("sonnet") == "strong" and P.tier_of("opus") == "strong"
    assert P.get("claude-code").model_for("haiku") == "haiku" and P.get("claude-code").model_for("opus") == "opus"
    assert P.get("claude-code").model_for("fast") == "haiku"


def test_claude_code_is_the_old_call_unchanged(monkeypatch):
    from canongraph.tabular import model_map
    seen = {}

    def fake_result(prompt, model, timeout=0, prefix="", max_budget_usd=None):
        seen.update(prompt=prompt, model=model, timeout=timeout, prefix=prefix, budget=max_budget_usd)
        return "{}", {"cost_usd": 0.1}
    monkeypatch.setattr(model_map, "claude_result", fake_result)
    assert RD._call_claude("hello", "sonnet", 0.7) == ("{}", {"cost_usd": 0.1})
    assert seen == {"prompt": "hello", "model": "sonnet", "timeout": RD.TIMEOUT_S, "prefix": "cg-read-", "budget": 0.7}


def test_detection_never_starts_a_model(monkeypatch):
    rows = {"claude-code": {"ready": True}, "codex": {"installed": True, "ready": False, "why": "not signed in"}}
    monkeypatch.setattr(agents, "detect_for_display", lambda: rows)
    assert P.get("claude-code").detect()["ready"] is True
    d = P.get("codex").detect()
    assert d == {"ready": False, "state": "not_signed_in", "why": "not signed in"}
    rows["codex"] = {"installed": False, "ready": False}
    assert P.get("codex").detect()["state"] == "not_installed"
    assert P.get("command").detect()["state"] == "not_configured"
    from canongraph import llm
    monkeypatch.setattr(llm, "configured", lambda: False)
    assert P.get("local").detect()["state"] == "no_model"
    states = {r["id"]: r["state"] for r in P.roster()}
    assert states["local"] == "no_model" and states["command"] == "not_configured"


# ── codex ────────────────────────────────────────────────────────────────────────────────────

def _codex_stub(tmp_path, body):
    """A stub `codex` in its own install folder (tmp_path/install/bin), so the sandbox lets it read
    only that folder; it writes what it saw to the -o file, which is the reply."""
    d = tmp_path / "install" / "bin"
    d.mkdir(parents=True, exist_ok=True)
    p = d / "codex"
    p.write_text("#!/bin/sh\n" + 'out=""; prev=""\nfor a in "$@"; do [ "$prev" = "-o" ] && out="$a"; prev="$a"; done\n' + body)
    p.chmod(0o755)
    return str(p)


def test_codex_argv_and_hardening_with_a_stub_program(tmp_path, monkeypatch):
    prog = _codex_stub(tmp_path, '''
{ printf 'ARGV'; for a in "$@"; do printf '\\n%s' "$a"; done; printf '\\n'
  echo "CWD=$(pwd)"; echo "MODE=$(stat -f %Lp .)"; echo "CGENV=$(env | grep -c '^CG_')"
  echo "TMPDIR=$TMPDIR"; echo "SSH=${SSH_AUTH_SOCK:-none}"; printf 'STDIN='; cat; echo; } > "$out"
''')
    monkeypatch.setattr(agents, "detect", lambda refresh=False: {"codex": {"ready": True, "path": prog}})
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/tmp/agent.sock")
    text, meta = P.get("codex").call("the prompt text", "sonnet", 1.0, 30)
    assert meta["chars_in"] == 15 and "the prompt" not in json.dumps(meta)
    lines = text.splitlines()
    a = lines[1:lines.index(next(x for x in lines if x.startswith("CWD=")))]
    seen = dict(x.split("=", 1) for x in lines if "=" in x and x.split("=", 1)[0] in
                ("CWD", "MODE", "CGENV", "TMPDIR", "SSH", "STDIN"))
    assert a[0] == "exec" and a[-1] == "-"
    for flag in ("--ignore-user-config", "--ephemeral", "--ignore-rules", "--skip-git-repo-check"):
        assert flag in a
    assert a[a.index("--sandbox") + 1] == "read-only"
    assert "-m" not in a and "--json" not in a and "mcp_servers" not in " ".join(a)
    assert 'approval_policy="never"' in a and 'web_search="disabled"' in a
    assert seen["STDIN"] == "the prompt text" and seen["CGENV"] == "0" and seen["MODE"] == "700"
    assert seen["SSH"] == "none" and seen["TMPDIR"].rstrip("/") == os.path.realpath(seen["CWD"])
    assert not os.path.exists(seen["CWD"])                          # nothing left behind


def test_codex_has_no_shell_and_cannot_read_outside_its_folder(tmp_path, monkeypatch):
    """cg247: a read-only sandbox still lets Codex's model run commands that READ anywhere, and
    whatever they print goes to OpenAI. The shell and the other tool families are switched off, and
    the whole process tree runs under a macOS sandbox that denies the person's files."""
    secret = tmp_path / "elsewhere" / "secret.txt"
    secret.parent.mkdir()
    secret.write_text("CANARY-WORD-OTTER-8812")
    prog = _codex_stub(tmp_path, f'''
cat > /dev/null
{{ printf 'ARGV'; for a in "$@"; do printf ' %s' "$a"; done; echo
   echo "READ=$(cat {str(secret)!r} 2>&1)"; echo "LS=$(ls {str(tmp_path)!r} 2>&1)"
   touch {str(tmp_path / "written")!r} 2>/dev/null && echo WROTE=yes || echo WROTE=no; }} > "$out"
''')
    monkeypatch.setattr(agents, "detect", lambda refresh=False: {"codex": {"ready": True, "path": prog}})
    text, _ = P.get("codex").call("a document", "sonnet", 1.0, 30)
    for feature in ("shell_tool", "apps", "plugins", "multi_agent", "browser_use", "hooks"):
        assert f"--disable {feature}" in text
    assert "CANARY-WORD-OTTER-8812" not in text and "Operation not permitted" in text
    assert "elsewhere" not in text.split("LS=", 1)[1]                # cannot list other folders
    assert "WROTE=no" in text and not (tmp_path / "written").exists()


def test_codex_is_refused_when_it_cannot_be_confined(tmp_path, monkeypatch):
    from canongraph.tabular import model_map
    ran = tmp_path / "ran"
    prog = _codex_stub(tmp_path, f'touch {str(ran)!r}; echo "{{}}" > "$out"\n')
    monkeypatch.setattr(agents, "detect", lambda refresh=False: {"codex": {"ready": True, "path": prog}})
    monkeypatch.setattr(P, "SANDBOX_EXEC", str(tmp_path / "no-sandbox-exec"))
    with pytest.raises(model_map.ModelFailed):
        P.get("codex").call("a document", "sonnet", 1.0, 30)
    assert not ran.exists()


def test_codex_failure_is_a_failed_call(tmp_path, monkeypatch):
    from canongraph.tabular import model_map
    prog = _stub(tmp_path, "codex", "exit 3\n")
    monkeypatch.setattr(agents, "detect", lambda refresh=False: {"codex": {"ready": True, "path": prog}})
    with pytest.raises(model_map.ModelFailed):
        P.get("codex").call("x", "sonnet", 1.0, 30)
    monkeypatch.setattr(agents, "detect", lambda refresh=False: {"codex": {"ready": False}})
    with pytest.raises(model_map.ModelFailed):
        P.get("codex").call("x", "sonnet", 1.0, 30)


# ── local ────────────────────────────────────────────────────────────────────────────────────

def test_local_uses_the_loopback_model_and_a_smaller_limit(monkeypatch):
    from canongraph import llm
    from canongraph.tabular import model_map
    monkeypatch.setattr(llm, "configured", lambda: True)
    monkeypatch.setattr(llm, "chat", lambda msgs, **kw: {"content": '{"a": 1}', "usage": {"prompt_tokens": 5, "completion_tokens": 2}})
    text, meta = P.get("local").call("hi", "haiku", 0, 30)
    assert text == '{"a": 1}' and meta["input_tokens"] == 5 and meta["cost_usd"] == 0.0
    assert P.get("local").max_chars() < P.get("claude-code").max_chars() / 10
    with pytest.raises(model_map.ModelFailed):
        P.get("local").call("x" * (P.get("local").max_chars() + 1), "haiku", 0, 30)
    monkeypatch.setattr(llm, "chat", lambda *a, **k: None)
    with pytest.raises(model_map.ModelFailed):
        P.get("local").call("hi", "haiku", 0, 30)


# ── command ──────────────────────────────────────────────────────────────────────────────────

def test_command_runs_an_argv_with_prompt_on_stdin_and_no_shell(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_SUPPORT_DIR", str(tmp_path / "support"))
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    prog = _stub(tmp_path, "mymodel", 'echo "{\\"args\\": \\"$1|$#\\", \\"env\\": \\"${CG_AUTH_TOKEN:-none}\\"}"; cat > /dev/null\n')
    assert P.command_argv() is None
    P.set_command([prog, "a; touch /tmp/should-not-exist b"])
    text, _ = P.get("command").call("p", "sonnet", 0, 30)
    obj = json.loads(text)
    assert obj["args"] == "a; touch /tmp/should-not-exist b|1" and obj["env"] == "none"
    assert not os.path.exists("/tmp/should-not-exist")
    with pytest.raises(ValueError):
        P.set_command(["/no/such/program"])
    with pytest.raises(ValueError):
        P.set_command("echo hi")
    st = os.stat(P._command_path())
    assert stat.S_IMODE(st.st_mode) == 0o600
    P.set_command(None)
    assert P.command_argv() is None


# ── the tolerant extractor ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("reply,want", [
    ('{"a": 1}', {"a": 1}),
    ('```json\n{"a": {"b": "}"}}\n```', {"a": {"b": "}"}}),
    ('Sure! Here it is: {"a": [1, 2]} hope that helps', {"a": [1, 2]}),
    # cg247: two objects are ambiguous (the echoed example may be the larger): a failed call
    ('Example {"x": 1} then the answer {"answer": "long enough", "n": 2}', None),
    ('Format: {"facts": [{"value": "...", "quote": "..."}], "note": "example"} Answer: {"facts": []}', None),
    ('{"a": 1}\n{"a": 2}', None),
    ('```json\n{"a": 1}\n```\nNote: the set {x, y} is {"not": "json"} here', {"a": 1}),
    ('```json\n{"a": 1}\n```\n```json\n{"a": 2}\n```', None),
    ('Example {"x": 1} answer: {"facts": [{"value": "3.2", "quote": "rev', None),
    ('the set {x, y} and {"a": 1}', {"a": 1}),
    ('{"a": "' + 'x' * 1_000_001 + '"}', None),
    ('{"a": 1, "b": "cut sho', None),
    ('no json here', None), ('', None), (None, None), ('[1, 2]', None)])
def test_extract_json_object(reply, want):
    assert P.extract_json_object(reply) == want


def test_every_call_site_reads_replies_through_the_extractor():
    from canongraph.calls import summary
    from canongraph.tabular import model_map
    messy = 'Here you go:\n```json\n{"a": 1}\n```\nThanks'
    assert RD._json_of(messy) == {"a": 1} and summary._json_of(messy) == {"a": 1}
    assert model_map.extract_json(messy) == {"a": 1}


def test_an_unreadable_reply_is_a_failed_call_retried_once(S, monkeypatch):
    RD.save_settings(S, engine="claude")
    calls = []

    def caller(prompt, model, budget):
        calls.append(prompt)
        return "I cannot do that", {"cost_usd": 0.0}
    monkeypatch.setattr(RD, "CALLER", caller)
    sp = RD._Spend(5.0, provider="claude-code")
    assert sp.try_call("same prompt", "sonnet", 1.0) is None
    assert calls == ["same prompt", "same prompt"] and sp.failed == 2


# ── max_chars is honoured ────────────────────────────────────────────────────────────────────

def test_the_fact_sheet_and_reading_follow_the_providers_limit(monkeypatch):
    with P.using("claude-code"):
        assert F.piece_chars() == F.PIECE_CHARS
    from canongraph import llm
    monkeypatch.setattr(llm, "status", lambda probe=False: {"ctx_tokens": 8192})
    with P.using("local"):
        small = F.piece_chars()
        assert small < F.PIECE_CHARS / 5
        assert all(len(t) <= small for _, t in F.pieces("para one.\n\n" * 5000))
        RD._ACTIVE["pid"] = "local"
        try:
            assert RD._cap(RD.WHOLE_MAX_TOKENS) < RD.WHOLE_MAX_TOKENS / 5
        finally:
            RD._ACTIVE["pid"] = None
    RD._ACTIVE["pid"] = "claude-code"
    try:
        assert RD._cap(RD.WHOLE_MAX_TOKENS) == RD.WHOLE_MAX_TOKENS
    finally:
        RD._ACTIVE["pid"] = None


# ── consent on choosing ──────────────────────────────────────────────────────────────────────

def test_choosing_another_provider_needs_the_disclosure_and_records_who(S, monkeypatch):
    with pytest.raises(ValueError):
        RD.change_settings(S, engine="codex")                         # no agreement
    with pytest.raises(ValueError):
        RD.change_settings(S, engine="codex", agreed="reading-2")     # the OTHER provider's version
    assert RD.settings(S)["engine"] == "off" and _events(S, C.CONSENT) == []
    ver = C.disclosure_version("reading", "codex")
    RD.change_settings(S, engine="codex", agreed=ver)
    ev = _events(S, C.CONSENT)
    assert len(ev) == 1 and ev[0]["provider"] == "codex" and "OpenAI" in ev[0]["receiver"]
    assert ev[0]["disclosure_version"] == ver and RD.provider_of(S) == "codex"
    RD.change_settings(S, engine="codex", agreed=ver, auto=False)     # same provider: nothing new
    assert len(_events(S, C.CONSENT)) == 1
    RD.change_settings(S, engine="claude", agreed=C.disclosure_version("reading", "claude-code"))
    ev = _events(S, C.CONSENT)
    assert len(ev) == 2 and ev[1]["state"] == "on" and ev[1].get("provider") in (None, "claude-code")
    assert RD.provider_of(S) == "claude-code"
    with pytest.raises(ValueError):                                   # switching back needs it again
        RD.change_settings(S, engine="local")
    RD.change_settings(S, engine="off")
    assert _events(S, C.CONSENT)[-1]["state"] == "off"


def test_existing_claude_projects_keep_working_without_a_new_consent(S):
    RD.save_settings(S, engine="claude")
    assert RD.provider_of(S) == "claude-code" and RD.settings(S)["engine"] == "claude"
    RD.save_settings(S, engine="claude-code")
    assert RD.settings(S)["engine"] == "claude"                       # an older build still reads it


def test_a_settings_file_that_arrived_with_a_project_sends_nothing(S, tmp_path, monkeypatch):
    d = RD._dir(S)
    d.mkdir(parents=True, exist_ok=True)
    for eng in ("codex", "local", "command"):
        (d / "settings.json").write_text(json.dumps({"engine": eng}))
        assert RD.settings(S)["engine"] == eng and RD.provider_of(S) is None and not RD.engine_on(S)
        monkeypatch.setattr(RD, "CALLER", lambda *a: pytest.fail("sent"))
        assert RD.run(S)["ran"] is False


def test_the_egress_record_names_the_provider(S, monkeypatch):
    RD.change_settings(S, engine="codex", agreed=C.disclosure_version("reading", "codex"))
    caller, calls = fake([ANSWER, ANSWER])
    used = []

    def wrapped(prompt, model, budget):
        used.append(P.current_id())
        return caller(prompt, model, budget)
    monkeypatch.setattr(RD, "CALLER", wrapped)
    assert RD.run(S)["ran"]
    assert set(used) == {"codex"}
    sent = _events(S, C.SENT)
    assert len(sent) == 1 and sent[0]["provider"] == "codex"
    with pytest.raises(ValueError):
        C._validate_sent(None, None, None, dict(sent[0], provider="mystery"))
    st = RD.status(S)
    assert st["provider"] == "codex" and {p["id"] for p in st["providers"]} == set(P.IDS)
    assert "OpenAI" in st["disclosures"]["codex"]["text"] and st["consent"]["last_change"]["provider"] == "codex"


def test_a_claude_run_names_claude_code(S, monkeypatch):
    RD.change_settings(S, engine="claude")
    caller, _ = fake([ANSWER, ANSWER])
    monkeypatch.setattr(RD, "CALLER", caller)
    RD.run(S)
    assert _events(S, C.SENT)[0]["provider"] == "claude-code"


def test_daily_call_limit_counts_calls_whatever_the_provider(S, monkeypatch):
    RD.change_settings(S, engine="codex", agreed=C.disclosure_version("reading", "codex"), daily_calls=1)
    caller, calls = fake([ANSWER, ANSWER])
    monkeypatch.setattr(RD, "CALLER", caller)
    RD.run(S)
    assert len(calls) == 1


# ── call summaries ───────────────────────────────────────────────────────────────────────────

def test_call_summary_choice_is_app_wide_and_needs_agreement_once_per_provider(S):
    from canongraph.calls import summary
    with pytest.raises(ValueError):
        summary.set_writer("codex")
    ver = C.disclosure_version("call_summary_app", "codex")
    out = summary.set_writer("codex", agreed=ver)
    assert out["provider"] == "codex" and "codex" in summary.agreed_providers()
    ev = [p for p in C._mac_rows(C.CONSENT, "call_summary_app")]
    assert ev[-1]["provider"] == "codex" and ev[-1]["receiver"]
    summary.set_writer("local")                                       # the model on this Mac: nothing leaves
    assert summary.writer_state(S)["provider"] == "local" and len(C._mac_rows(C.CONSENT, "call_summary_app")) == 1
    assert "Codex" in summary.view_of("d", "t", {"created_at": 1, "engine": "codex", "provider_label": "Codex",
                                                 "summary": {}}, "codex", {}, [], [])["written_by"]


# ── who may set the command ──────────────────────────────────────────────────────────────────

def test_choosing_command_needs_the_command_the_person_configured(S, tmp_path):
    ver = C.disclosure_version("reading", "command")
    with pytest.raises(ValueError):
        RD.change_settings(S, engine="command", agreed=ver)
    prog = _stub(tmp_path, "mymodel", "cat\n")
    P.set_command([prog])
    RD.change_settings(S, engine="command", agreed=ver)
    assert RD.provider_of(S) == "command" and "cannot know" in C.disclosure_text_for("reading", "command")
    P.set_command(None)
    assert RD.provider_of(S) is None


def test_only_the_admin_route_sets_the_command(S, tmp_path, monkeypatch):
    from starlette.testclient import TestClient
    import canongraph.server as Srv
    from canongraph import authz
    prog = _stub(tmp_path, "mymodel", "cat\n")
    c = TestClient(Srv.build_rest_app())
    assert c.post("/v1/reading/command", json={"argv": [prog]}).status_code == 200
    assert P.command_argv() == [prog]
    tok = authz._REQUEST_ROLE.set("writer")
    try:
        assert c.post("/v1/reading/command", json={"argv": ["/bin/cat"]}).status_code == 403
    finally:
        authz._REQUEST_ROLE.reset(tok)
    assert P.command_argv() == [prog]
    # the settings route cannot carry it, nor choose it without the agreement
    r = c.post("/v1/reading/settings", json={"engine": "command", "argv": ["/bin/cat"]})
    assert r.status_code == 400 and P.command_argv() == [prog]
    # a read-only server refuses it too
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert c.post("/v1/reading/command", json={"argv": ["/bin/cat"]}).status_code == 403


def test_no_mcp_verb_and_no_import_path_reaches_the_command():
    import re
    root = os.path.join(os.path.dirname(__file__), "..", "canongraph")
    callers = []
    for dp, _d, fs in os.walk(root):
        for f in fs:
            if f.endswith(".py"):
                src = open(os.path.join(dp, f), encoding="utf-8").read()
                if re.search(r"\bset_command\(", src) and f != "providers.py":
                    callers.append(f)
    assert callers == ["reading.py"]                                  # the one admin-gated route
    rd = open(os.path.join(root, "reading.py"), encoding="utf-8").read()
    i = rd.index("set_command(")
    assert "_role_allows(\"admin\")" in rd[max(0, i - 700):i]
    from canongraph import portable
    assert "reader-command" not in open(portable.__file__, encoding="utf-8").read()
    srv = open(os.path.join(root, "server.py"), encoding="utf-8").read()
    assert "set_command" not in srv and "providers" not in srv


def test_setting_the_command_is_confirmed_natively_and_runs_exactly_what_was_shown(tmp_path, monkeypatch):
    """cg247: any page script can call an admin route through the shell's proxy, so the route that
    installs a program is marked `!` (a native dialog the page cannot answer), and the engine runs
    exactly the argv that dialog showed: no PATH lookup, nothing rewritten, nothing hidden."""
    routes = open(os.path.join(os.path.dirname(__file__), "..", "desktop", "src-tauri", "allowed_routes.txt"),
                  encoding="utf-8").read().splitlines()
    assert "POST /api/v1/reading/command !" in routes
    confirm = open(os.path.join(os.path.dirname(__file__), "..", "desktop", "src-tauri", "src", "confirm.rs"),
                   encoding="utf-8").read()
    assert 'route: "POST /api/v1/reading/command"' in confirm and 'Target::Argv("argv")' in confirm
    monkeypatch.setenv("CG_SUPPORT_DIR", str(tmp_path / "support"))
    prog = _stub(tmp_path, "mymodel", "cat\n")
    assert P.set_command([prog, "-m", "my model"]) == [prog, "-m", "my model"]     # unchanged
    for bad in (["mymodel"],                                   # a bare name: PATH could pick another
                [os.path.dirname(prog) + "/../bin/mymodel"],   # not normalised
                [prog, "a‮b"], [prog, "a​b"], [prog, "a\nb"], [prog, '"q'], [prog, " lead"],
                [prog, ""], [prog] + ["x"] * 16, [prog, "y" * 301]):
        with pytest.raises(ValueError):
            P.set_command(bad)
    assert P.command_argv() == [prog, "-m", "my model"]


def test_the_command_file_is_not_followed_through_a_symlink_nor_trusted_when_others_can_write(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_SUPPORT_DIR", str(tmp_path / "support"))
    prog = _stub(tmp_path, "mymodel", "cat\n")
    P.set_command([prog])
    path = P._command_path()
    assert P.command_argv() == [prog]
    os.chmod(path, 0o620)
    assert P.command_argv() is None                       # group-writable: someone else could set it
    os.chmod(path, 0o600)
    elsewhere = tmp_path / "project" / "reader-command.json"
    elsewhere.parent.mkdir()
    elsewhere.write_text(json.dumps({"argv": [prog]}))
    os.chmod(elsewhere, 0o600)
    os.unlink(path)
    os.symlink(elsewhere, path)
    assert P.command_argv() is None


def test_the_command_cannot_outlive_its_call_nor_flood_the_engine(tmp_path, monkeypatch):
    """cg247: a descendant that keeps the output open does not hold the call past its timeout, a
    background process it started is killed with its group when it answers, and its output is
    bounded."""
    import time
    from canongraph.tabular import model_map
    monkeypatch.setenv("CG_SUPPORT_DIR", str(tmp_path / "support"))
    alive = tmp_path / "alive"
    prog = _stub(tmp_path, "lingers", f'cat > /dev/null; echo "{{\\"a\\": 1}}"\n'
                                      f'( sleep 3; touch {str(alive)!r} ) &\n')
    P.set_command([prog])
    t0 = time.time()
    text, _ = P.get("command").call("p", "sonnet", 0, 20)
    assert json.loads(text) == {"a": 1} and time.time() - t0 < 2.5
    time.sleep(3.5)
    assert not alive.exists()                                  # the background child was killed
    flood = _stub(tmp_path, "flood", "cat > /dev/null; yes 0123456789abcdef\n")
    P.set_command([flood])
    t0 = time.time()
    with pytest.raises(model_map.ModelFailed):                 # stopped at the file-size cap
        P.get("command").call("p", "sonnet", 0, 20)
    assert time.time() - t0 < 15


# ── cg247: a change of provider during a run sends nothing more to the one before ──────────────

def test_a_reading_run_stops_when_the_project_changes_provider(S, monkeypatch):
    RD.change_settings(S, engine="codex", agreed=C.disclosure_version("reading", "codex"))
    seen = []

    def caller(prompt, model, budget):
        seen.append(P.current_id())
        if len(seen) == 1:              # the person moves the project to Claude Code mid-run
            RD.change_settings(S, engine="claude", agreed=C.disclosure_version("reading", "claude-code"))
        return json.dumps(ANSWER), {"cost_usd": 0.0}
    monkeypatch.setattr(RD, "CALLER", caller)
    RD.run(S)
    assert seen == ["codex"]


def test_the_overview_stops_when_the_project_changes_provider(S):
    RD.change_settings(S, engine="codex", agreed=C.disclosure_version("reading", "codex"))
    sp = F.Spend(S, None, "sonnet", 10)
    assert sp.provider == "codex" and sp._may_send() is None
    RD.change_settings(S, engine="claude", agreed=C.disclosure_version("reading", "claude-code"))
    assert sp._may_send() == "off"


def test_the_judge_stops_when_the_project_changes_provider(S, monkeypatch):
    from canongraph.briefing import judge as J
    RD.change_settings(S, engine="codex", agreed=C.disclosure_version("reading", "codex"))
    monkeypatch.setattr(J, "calls_on", lambda: True)
    got = {}

    def fake_run(S_, view, model, caller, on_batch):
        got["bound"] = P.current_id()
        RD.change_settings(S, engine="claude", agreed=C.disclosure_version("reading", "claude-code"))
        try:
            caller("p", model, 0.1)
        except Exception as e:  # noqa: BLE001
            got["err"] = type(e).__name__
        return {"ran": True}
    monkeypatch.setattr(J, "_run", fake_run)
    monkeypatch.setattr(J, "CALLER", lambda *a: ("{}", {}))
    J.run(S, {"state": "ready"}, background_ok=True)
    assert got == {"bound": "codex", "err": "ProviderChanged"}


def test_linking_goes_to_claude_code_whatever_the_thread_is_bound_to(monkeypatch):
    from canongraph import linking
    seen = []
    for pid in ("claude-code", "codex", "command", "local"):
        monkeypatch.setattr(P.get(pid), "call", lambda *a, _p=pid, **k: (seen.append(_p), ("{}", {}))[1])
    with P.using("codex"):
        linking.claude_caller("p", "sonnet")
    assert seen == ["claude-code"]


def test_a_summary_with_no_agreed_provider_is_never_sent_to_a_default(S, monkeypatch):
    from canongraph.calls import summary, recording
    sent = []
    monkeypatch.setattr(summary, "CALLER", lambda *a: sent.append(1) or ("{}", {}))
    note = summary._write_claude(S, "@job", "Speaker 1: hello", "t", "auto", "", None, None,
                                 recording.settings(), {}, None)
    assert sent == [] and "No provider" in note


def test_a_carried_summary_names_who_wrote_it():
    from canongraph.calls import summary
    assert "Codex" in summary.carried_note({"provider": "codex", "provider_label": "Codex"})
    assert "Claude" not in summary.carried_note({"provider": "codex", "provider_label": "Codex"})
    assert summary.carried_note({"engine": "claude"}) == "Written with Claude before this call was filed."


def test_the_overview_and_judge_egress_records_name_the_provider(S):
    from canongraph.briefing import judge as J
    RD.change_settings(S, engine="codex", agreed=C.disclosure_version("reading", "codex"))
    sp = F.Spend(S, None, "sonnet", 10)
    sp.calls, sp.chars = 1, 10
    F._record_run(S, F.store_of(S), sp, False)
    b = J._Batch()
    b.calls, b.chars = 1, 10
    with P.using("codex"):
        J._flush(S, b, "sonnet", "briefing-judge", "batch", S._store())
    sent = _events(S, C.SENT)
    assert len(sent) == 2 and [e.get("provider") for e in sent] == ["codex", "codex"]


# ── cg247: a prompt too large for the provider is refused before it is sent, and not counted ───

def test_reading_does_not_count_a_prompt_too_large_for_the_provider(S, monkeypatch):
    sent = []
    monkeypatch.setattr(RD, "CALLER", lambda *a: sent.append(1) or (json.dumps(ANSWER), {}))
    monkeypatch.setattr(P, "limit_chars", lambda pid=None: 10)
    sp = RD._Spend(5.0, provider="local")
    assert sp.try_call("x" * 11, "haiku", 1.0) is None
    assert sent == [] and sp.attempts == 0 and sp.failed == 0 and sp.too_large == 1
    rec = RD._run_fields(sp, "finished", None, 3, 0)
    assert rec["too_large"] == 1
    assert "too large for this model" in RD.progress_line({**rec, "outcome": "finished"})


def test_the_overview_does_not_count_a_prompt_too_large_for_the_provider(S, monkeypatch):
    RD.change_settings(S, engine="codex", agreed=C.disclosure_version("reading", "codex"))
    sp = F.Spend(S, None, "sonnet", 10)
    monkeypatch.setattr(F, "CALLER", lambda *a: (_ for _ in ()).throw(AssertionError("sent")))
    assert sp.ask("x" * (P.limit_chars("codex") + 1), ["d"], 1) == ""
    assert sp.calls == 0 and sp.too_large == 1


def test_a_call_too_large_for_the_provider_does_not_use_a_summary_from_the_days_allowance(S, monkeypatch):
    from canongraph.calls import summary, recording
    used = []
    monkeypatch.setattr(summary, "_spend_one", lambda: used.append(1) or True)
    monkeypatch.setattr(summary, "provider_available", lambda pid, display=False: {"ready": True, "why": None})
    monkeypatch.setattr(P.get("local"), "max_chars", lambda: 10)
    note = summary._write_claude(S, "d1", "Speaker 1: " + "word " * 50, "t", "auto", "", None, None,
                                 recording.settings(), {}, "local")
    assert used == [] and "too large" in note


def test_a_reading_finding_does_not_say_claude_read_it_whoever_did():
    """cg247: a conflict Reading found carries a reason that is stored with it; with Codex, the
    local model or a command reading, "read by Claude" would be false."""
    src = open(RD.__file__, encoding="utf-8").read()
    assert "read by Claude" not in src and "read by a model, both passages quoted" in src
