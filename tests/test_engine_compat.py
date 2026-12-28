"""canongraph/engine_compat.py is read as TEXT by the desktop shell (desktop/src-tauri/build.rs and
src/plugin_check.rs) to tell another installed engine apart from the app's own. These pin the
shape that parser relies on, and the repo plugin's MCP entry that no longer pins a memory."""
import json
import os
import re

from canongraph import engine_compat

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_compat_level_is_a_positive_int_literal_on_its_own_line():
    assert isinstance(engine_compat.COMPAT_LEVEL, int) and engine_compat.COMPAT_LEVEL >= 1
    text = open(engine_compat.__file__, encoding="utf-8").read()
    # the Rust parser: a line STARTING with `COMPAT_LEVEL`, `=`, digits
    found = re.findall(r"(?m)^COMPAT_LEVEL\s*=\s*(\d+)", text)
    assert found == [str(engine_compat.COMPAT_LEVEL)]


def test_schema_version_is_the_last_four_space_indented_migration():
    from canongraph.backends.log_base import SCHEMA_VERSION
    import canongraph.backends.log_base as lb
    text = open(lb.__file__, encoding="utf-8").read()
    body = text[text.index("\n_MIGRATIONS = ["):text.index("\nSCHEMA_VERSION")]
    versions = [int(v) for v in re.findall(r"(?m)^    \((\d+),", body)]
    assert max(versions) == SCHEMA_VERSION


def test_the_plugin_follows_the_open_memory_instead_of_pinning_default():
    # The repo's .mcp.json is gone (the app's integration registers the server; a second
    # registration started two servers) -- it must not come back.
    assert not os.path.exists(os.path.join(ROOT, ".mcp.json"))
    for rel in (os.path.join(".claude-plugin", "plugin.json"),):
        entry = json.load(open(os.path.join(ROOT, rel), encoding="utf-8"))["mcpServers"]["canongraph"]
        assert entry["command"] == "canongraph"
        assert "--profile" not in entry["args"] and "-p" not in entry["args"], rel
