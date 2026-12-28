"""P0b Item 8: a plugin-first user with no `canongraph` binary must be told to install it.

The plugin registers the MCP server config, but the `canongraph` binary has to be installed
for it to actually run. The context-init skill must verify availability FIRST and the README
must not overclaim zero-setup.
"""
import pathlib

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_context_init_skill_verifies_the_memory_tools_first():
    """The NEW truth (2.3): the integration comes from the app. The skill checks the memory tools
    FIRST (memory_status) and, when they're missing, sends the user to the app — never to PyPI;
    no sign-in is ever asked for; everything else goes to Settings → Advanced."""
    from canongraph.cli import INSTALL_COMMAND
    text = pathlib.Path(REPO_ROOT, "skills", "context-init", "SKILL.md").read_text()
    low = text.lower()
    assert "memory_status" in text
    assert text.index("memory_status") < text.index("## 2. Interview")
    assert INSTALL_COMMAND in text
    assert "sign in" not in low
    assert "Settings → Advanced" in text
    for bad in ("uv tool install", "pip install canongraph", "pipx install", "canongraph doctor"):
        assert bad not in low, f"context-init still assumes a PyPI/CLI install: {bad!r}"


def test_readme_does_not_overclaim_zero_setup():
    """The NEW truth (2.3): the Claude Code integration is installed by the app and runs the app's
    engine through its launcher, with no account needed. PyPI is discontinued."""
    # the README front page is short; its technical half lives in docs/TECHNICAL.md
    text = (pathlib.Path(REPO_ROOT, "README.md").read_text() + "\n"
            + pathlib.Path(REPO_ROOT, "docs", "TECHNICAL.md").read_text())
    low = text.lower()
    # The old overclaim ("wires up the memory server automatically") must stay gone...
    assert "wires up the memory server automatically" not in text
    # ...the README must not tell anyone to install from PyPI...
    for bad in ("uv tool install canongraph", "pip install canongraph", "pipx install canongraph",
                "uv tool install --python 3.12 canongraph"):
        assert bad not in low, f"README instructs a PyPI install: {bad!r}"
    # ...must not claim the plugin/integration works without the app...
    for bad in ("works without the app", "no app required", "does not need the app", "doesn't need the app"):
        assert bad not in low, f"README claims the integration works without the app: {bad!r}"
    assert "does not work without it" in low
    # ...and must say the integration comes from the app, through its launcher.
    assert "canongraph-mcp" in text
    assert ">=3.12,<3.14" in text
    assert "Python 3.14" in text
