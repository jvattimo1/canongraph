"""P0 setup wizard: `canongraph config --client codex` — the first TOML client. Codex reads
`~/.codex/config.toml` `[mcp_servers.canongraph]`; until now wiring it was a fully manual
edit with zero repo support. Same non-destructive discipline as the JSON clients: backup,
idempotent in-place update, preserve unrelated content, refuse rather than clobber."""
import contextlib
import io
import json
import sys

import pytest


def _run(argv):
    import canongraph.cli as C
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = C.main(argv)
    return code, buf.getvalue()


@pytest.fixture()
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    return tmp_path


def test_codex_snippet_human_mode_prints_the_toml_table(home):
    code, out = _run(["config", "--client", "codex"])
    assert code == 0
    assert "[mcp_servers.canongraph]" in out
    assert 'args = ["serve", "--profile", "default"]' in out


def test_codex_json_mode_is_pure_json_wrapping_the_toml(home):
    code, out = _run(["config", "--client", "codex", "--json"])
    assert code == 0
    payload = json.loads(out)             # whole stdout parses — the --json contract
    assert payload["client"] == "codex"
    assert "[mcp_servers.canongraph]" in payload["toml"]
    assert payload["config_path"].endswith("config.toml")


def test_codex_write_creates_the_file(home, tmp_path):
    path = tmp_path / "codex" / "config.toml"
    code, out = _run(["config", "--client", "codex", "--write",
                      "--config-path", str(path)])
    assert code == 0
    text = path.read_text()
    assert text.count("[mcp_servers.canongraph]") == 1
    assert '"serve"' in text


def test_codex_write_is_idempotent(home, tmp_path):
    path = tmp_path / "config.toml"
    _run(["config", "--client", "codex", "--write", "--config-path", str(path)])
    first = path.read_text()
    _run(["config", "--client", "codex", "--write", "--config-path", str(path)])
    assert path.read_text() == first
    assert first.count("[mcp_servers.canongraph]") == 1


def test_codex_write_preserves_other_tables_and_updates_in_place(home, tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        'model = "o4-mini"\n'
        '\n'
        '[mcp_servers.other]\n'
        'command = "other-server"\n'
        '\n'
        '[mcp_servers.canongraph]\n'
        'command = "/old/path/canongraph"\n'
        'args = ["serve"]\n'
        '\n'
        '[history]\n'
        'persistence = "save-all"\n')
    code, _ = _run(["config", "--client", "codex", "--write", "--config-path", str(path)])
    assert code == 0
    text = path.read_text()
    assert 'model = "o4-mini"' in text
    assert "[mcp_servers.other]" in text
    assert "[history]" in text
    assert "/old/path/canongraph" not in text          # replaced, not duplicated
    assert text.count("[mcp_servers.canongraph]") == 1
    assert (tmp_path / "config.toml.bak").exists()


@pytest.mark.skipif(sys.version_info < (3, 11), reason="tomllib (validation) is 3.11+")
def test_codex_write_refuses_unparsable_toml(home, tmp_path, capsys):
    path = tmp_path / "config.toml"
    path.write_text('model = "unclosed\n')
    code, _ = _run(["config", "--client", "codex", "--write", "--config-path", str(path)])
    assert code == 2
    assert path.read_text() == 'model = "unclosed\n'   # untouched
    assert not (tmp_path / "config.toml.bak").exists()  # no backup of a refused write
    assert "refusing" in capsys.readouterr().err


@pytest.mark.skipif(sys.version_info < (3, 11), reason="tomllib is 3.11+")
def test_codex_write_result_always_parses(home, tmp_path):
    import tomllib
    path = tmp_path / "config.toml"
    path.write_text('[mcp_servers.canongraph]\ncommand = "old"\n\n[zz]\nk = 1\n')
    _run(["config", "--client", "codex", "--write", "--config-path", str(path)])
    data = tomllib.loads(path.read_text())
    entry = data["mcp_servers"]["canongraph"]
    assert entry["args"][0] == "serve"
    assert data["zz"]["k"] == 1


def test_codex_write_appends_to_a_config_without_our_table(home, tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('model = "o4-mini"\n')
    code, _ = _run(["config", "--client", "codex", "--write", "--config-path", str(path)])
    assert code == 0
    text = path.read_text()
    assert text.startswith('model = "o4-mini"')
    assert text.count("[mcp_servers.canongraph]") == 1


def test_codex_write_appends_cleanly_without_trailing_newline(home, tmp_path):
    """A hand-edited file often lacks the final newline; the appended header must still
    start on its OWN line or the merge silently comments/mangles the last key."""
    path = tmp_path / "config.toml"
    path.write_text('model = "o4-mini"')                        # no trailing newline
    code, _ = _run(["config", "--client", "codex", "--write", "--config-path", str(path)])
    assert code == 0
    text = path.read_text()
    assert 'model = "o4-mini"\n' in text
    assert "\n[mcp_servers.canongraph]" in text
    if sys.version_info >= (3, 11):
        import tomllib
        assert tomllib.loads(text)["model"] == "o4-mini"


def test_codex_json_with_write_writes_the_file(home, tmp_path):
    """--write wins over --json (same precedence as the JSON clients: --write is a file
    operation, not a snippet emission)."""
    path = tmp_path / "config.toml"
    code, out = _run(["config", "--client", "codex", "--json", "--write",
                      "--config-path", str(path)])
    assert code == 0
    assert path.exists()
    with pytest.raises(json.JSONDecodeError):
        json.loads(out)                       # --write's output is commentary, not the envelope


def test_codex_write_updates_a_commented_header_in_place(home, tmp_path):
    """`[mcp_servers.canongraph] # note` is valid TOML — the writer must UPDATE that table,
    not append a duplicate declaration (which would refuse on 3.11+ and corrupt on 3.10)."""
    path = tmp_path / "config.toml"
    path.write_text('[mcp_servers.canongraph] # my memory server\ncommand = "/old/path"\n')
    code, _ = _run(["config", "--client", "codex", "--write", "--config-path", str(path)])
    assert code == 0
    text = path.read_text()
    assert text.count("[mcp_servers.canongraph]") == 1
    assert "/old/path" not in text


@pytest.mark.parametrize("existing", [
    'mcp_servers.canongraph.command = "canongraph"\n',
    '[mcp_servers]\ncanongraph = { command = "canongraph" }\n',
])
def test_codex_write_refuses_forms_it_cannot_edit(home, tmp_path, capsys, existing):
    """Dotted-key and inline-table wirings are valid to Codex but not to our table splice —
    appending next to them would redeclare the key. Refuse, leave the working config (and
    no .bak) untouched."""
    path = tmp_path / "config.toml"
    path.write_text(existing)
    code, _ = _run(["config", "--client", "codex", "--write", "--config-path", str(path)])
    assert code == 2
    assert path.read_text() == existing
    assert not (tmp_path / "config.toml.bak").exists()
    assert "refusing" in capsys.readouterr().err


def test_codex_write_preserves_comments_trailing_our_table(home, tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[mcp_servers.canongraph]\ncommand = "old"\n\n'
                    '# the history section below is precious\n'
                    '[history]\npersistence = "save-all"\n')
    _run(["config", "--client", "codex", "--write", "--config-path", str(path)])
    text = path.read_text()
    assert "# the history section below is precious" in text
    assert "old" not in text.split("[history]")[0].replace("save-all", "")
